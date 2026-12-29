import ipaddress
import logging
import json
import os
import re
import secrets
import subprocess
import threading
import time
import unicodedata
from contextlib import ExitStack
from functools import wraps
from pathlib import Path
from queue import Empty, Queue
from urllib.parse import quote, urlsplit

import settings
from messages import preview_avatar, ticket
from native import Rejected, Unknown, key
from settings import is_guest_enabled, language, tr
from team import (BASE, allowed, ensure, group_fields, group_origin,
                  group_peer, group_record, group_uid, request_slot, sender_name)


def permitted_sender(binding, sender):
    app = binding.get("app") if isinstance(binding, dict) else None
    info = app.get("user_info") if isinstance(app, dict) else None
    scanner = info.get("open_id") if isinstance(info, dict) else None
    if not isinstance(scanner, str) or not re.fullmatch(r"ou_[a-zA-Z0-9_-]+", scanner):
        return False
    return bool(
        isinstance(sender, str)
        and re.fullmatch(r"ou_[a-zA-Z0-9_-]+", sender)
        and (sender == scanner or is_guest_enabled())
    )


def public_avatar_host(host):
    # Exclude machine-local hosts and literal private addresses. This is an
    # operator-configured CDN, not a relay or an automatic image upload.
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return bool(
            host
            and "." in host
            and not host.endswith((".localhost", ".local", ".internal", ".lan"))
            and re.search(r"\.[a-z]{2,63}$", host)
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
        )
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def app_preset(member, avatar):
    # Feishu fetches images remotely. Only preset public artwork is mapped.
    # Never upload local files or send local paths to an image host.
    preset = dict(name=member["name"], desc=member["role"])
    base = os.environ.get("BANZI_FEISHU_AVATAR_BASE_URL", "").strip()
    number = avatar.get("no")
    if number:
        ensure(isinstance(number, str) and re.fullmatch(r"[0-9]{2}", number))
        # Existing desktop teams store the original portrait number. Files and
        # public links use the unified artwork order in both installations.
        if settings.desktop():
            number = settings.avatar_number(number)
        ensure(number and avatar.get("file") == f"avatars/{number}.png")
    if not base:
        if not number:
            return preset
        links = json.loads((BASE / "feishu-avatars.json").read_text("utf8"))
        link = links.get(number)
        ensure(
            isinstance(link, str)
            and re.fullmatch(
                r"https://images\.weserv\.nl/\?url=https://imgdb\.io/i/[a-zA-Z0-9_-]+\.png",
                link,
            ),
            "Invalid built-in avatar URL",
        )
        return dict(preset, avatar=link)
    try:
        url = urlsplit(base)
        port = url.port
    except ValueError:
        raise Rejected("Invalid BANZI_FEISHU_AVATAR_BASE_URL") from None
    ensure(
        url.scheme == "https"
        and public_avatar_host(url.hostname)
        and (port is None or 0 < port <= 65535)
        and url.username is None
        and url.password is None
        and not url.query
        and not url.fragment
        and not re.search(r"[\s\\\x00-\x1f\x7f]", base)
        and ".." not in url.path.split("/"),
        "Invalid BANZI_FEISHU_AVATAR_BASE_URL",
    )
    name = Path(avatar["file"]).name
    ensure(name.lower().endswith(".png"))
    return dict(preset, avatar=base.rstrip("/") + "/" + quote(name))


class _BindWait:
    """Only the pair worker owns this pipe. Never extend Feishu's scan window."""

    def __init__(self, active):
        self.active = active
        self.end = time.monotonic() + 45  # Node startup, SDK begin (20s) and rendering
        self.expires = None
        self.verifying = False

    def event(self, x):
        if x.get("type") == "verifying" and not self.verifying:
            # Credentials arrived in time. Owner proof has 35.5s of backoff plus I/O.
            self.verifying = True
            self.end = time.monotonic() + 120
            return dict(state="已扫码，正在核验所有者", verifying=True)
        if x.get("type") != "qr" or self.verifying or self.expires is not None:
            return None
        seconds = x.get("seconds")
        if type(seconds) is not int or not 0 < seconds <= 2147483:
            return None  # SDK uses a signed 32-bit timer in milliseconds.
        now = int(time.time() * 1000)
        expires = x.get("expiresAt", now + seconds * 1000)
        if type(expires) is not int:
            return None
        self.expires = min(expires, now + seconds * 1000)
        # Count rendering time against the SDK expiry. Allow the final IPC event.
        self.end = time.monotonic() + max(0, self.expires - now) / 1000 + 10
        return dict(
            state="请扫码",
            qr=x["image"],
            qrExpiresAt=self.expires,
            avatarPreset=x.get("avatarPreset") is True,
        )

    def receive(self, q):
        while self.active():
            remaining = self.end - time.monotonic()
            if remaining <= 0:
                break
            try:
                return q.get(timeout=min(1, remaining))
            except Empty:
                pass  # Recheck the live ticket and any deadline received on stdout.
        raise Empty

    def failure(self, exc):
        if self.verifying:
            return "飞书已创建应用，所有者核验未通过，请先核对已有应用"
        if str(exc) == "QR_EXPIRED" or (
            self.expires is not None and self.expires <= time.time() * 1000
        ):
            return "二维码已过期，请重新绑定"
        return "扫码或所有者核验未通过"


class Pipe:
    def __init__(self, events):
        self.events = events
        self.pending = {}
        self.lock = threading.Lock()
        # Require a project-local installation. A checkout inside another Node
        # project must not silently reuse the parent project's Feishu SDK.
        for module in ("@larksuite/channel", "@larksuiteoapi/node-sdk", "qrcode"):
            allowed(BASE, Path("node_modules") / module / "package.json")
        env = dict(
            os.environ,
            BANZI_LANG=language(),
            BANZI_ALLOW_GUESTS="1" if is_guest_enabled() else "0",
            BANZI_DESKTOP="1" if settings.desktop() else "0",
        )
        self.p = subprocess.Popen(
            ["node", str(BASE / "feishu.cjs")],
            cwd=BASE,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            for line in self.p.stdout:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if "id" in x:
                    q = self.pending.get(x["id"])
                    if q:
                        q.put(x)
                elif "type" in x:
                    self.events(x)
        finally:
            for q in list(self.pending.values()):
                q.put({})
            self.events(dict(type="offline"))

    def call(self, cmd, timeout=60, *, bind_wait=None, **kw):
        j = ticket()
        q = Queue()
        self.pending[j] = q
        try:
            with self.lock:
                self.p.stdin.write(
                    (json.dumps(dict(cmd=cmd, id=j, **kw)) + "\n").encode()
                )
                self.p.stdin.flush()
            r = (
                bind_wait.receive(q)
                if cmd == "bind" and bind_wait
                else q.get(timeout=timeout)
            )
            if cmd == "bind" and r.get("reason") == "QR_EXPIRED":
                raise Rejected("QR_EXPIRED")
            ensure("value" in r, "飞书未能核验当前状态")
            return r["value"]
        except (Empty, OSError):
            raise Unknown("飞书状态未知")
        finally:
            self.pending.pop(j, None)

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(4)
        except subprocess.TimeoutExpired:
            self.p.terminate()


def principal(a):
    return key("union", a)


def identify(app, event):
    if event["from"] == app["app"]["user_info"]["open_id"]:
        ensure(not event.get("union") or event["union"] == app["principal"])
        return principal(app["principal"])
    if re.fullmatch("on_[a-zA-Z0-9_-]+", event.get("union", "")):
        return principal(event["union"])
    return key("open", app["app"]["client_id"], event["from"])


def additional_owner(t, binding, pid):
    # A desktop team can already have several explicitly confirmed Feishu
    # accounts. Its other scanner IDs are valid across that team's apps.
    # The scanner of this app must always match its exact open_id.
    return (
        settings.desktop()
        and pid in t["owners"]
        and pid != principal(binding["principal"])
    )


# Original document names are display metadata, never staging paths.
DOCUMENT_SUFFIX = re.compile(
    r"\.(?:xlsx?|xlsm|xlsb|docx?|docm|pptx?|pptm|ppsx?|pdf|csv|tsv|txt|md|rtf|odt|ods|odp|wps|et|dps|json|xml|html?|srt|vtt|zip|7z|rar|tar|gz)",
    re.I | re.ASCII,
)
DEVICE_NAME = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I
)


def attachment_name(staged, names):
    name = names.get(staged) if isinstance(names, dict) else None
    ext = Path(staged).suffix
    if (
        not DOCUMENT_SUFFIX.fullmatch(ext)
        or not isinstance(name, str)
        or not 0 < len(name) <= 180
        or name != name.strip()
        or name.startswith(".")
        or re.search(r'[<>:"/\\|?*]', name)
        or any(
            unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in name
        )
        or DEVICE_NAME.fullmatch(name.partition(".")[0].rstrip())
        or Path(name).suffix.lower() != ext.lower()
        or len(name.encode("utf-16-le")) > 360
    ):
        return staged
    return name


def receive_files(c, stage, files, names):
    if not files:
        return []
    home = Path(c["cwd"]) / "附件"
    ensure(home.resolve(strict=True) == home and stage.resolve(strict=True) == stage)
    sources = {}
    for f in files:
        ensure(
            isinstance(f, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9]{1,12}", f)
            and not DEVICE_NAME.fullmatch(f.partition(".")[0])
            and f.lower() not in sources
        )
        sources[f.lower()] = allowed(stage, f)
    paths = []
    for source in sources.values():
        folder = home / ticket()
        folder.mkdir()
        target = folder / attachment_name(source.name, names)
        ensure(target.parent == folder and folder.resolve(strict=True) == folder)
        # Both locations are in the same workspace. Never overwrite a racing file.
        if os.name == "nt":
            source.rename(target)
        else:
            os.link(source, target)
            source.unlink()
        paths.append(target.relative_to(home).as_posix())
    return paths


def discard_duplicates(stage, files):
    """A live event and a history replay may stage two copies of one resource."""
    if not files or stage.resolve() != stage:
        return
    for f in files:
        if isinstance(f, str) and re.fullmatch(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.[a-z0-9]{1,12}", f
        ):
            try:
                allowed(stage, f).unlink()
            except (OSError, Rejected):
                pass


MEDIA_ISSUES = {"deleted", "changed", "unverified"}


def media_check_fields(source):
    """The proof is produced by the receiving pipe. Never reconstruct it from a filename."""
    origin = source.get("origin") or source
    if origin.get("group") is True:
        keys = ("group", "groupProof", "botMention", "senderApp")
        return {k: origin[k] for k in keys if k in origin}
    if not source.get("files"):
        return {}
    fields = {"hasMedia": True}
    if "mediaProof" in origin:
        fields["mediaProof"] = origin["mediaProof"]
    return fields


COMM_PROTOCOL = 1


def comm_unit(bridge, module):
    """Bind verified code without opening a pipe or registering another listener."""
    implementation = getattr(module, "Bridge", None)
    if (getattr(module, "COMM_PROTOCOL", None) != COMM_PROTOCOL
            or not isinstance(implementation, type)
            or any(not callable(getattr(implementation, name, None))
                   for name in ("_dispatch", "receive", "_receive_group", "send", "ack", "access"))):
        raise ValueError("Incompatible communication protocol")
    # Construction must have no side effects. Share the dictionary itself so
    # replaced state (e.g. a pause token) is visible even to an older handler.
    view = object.__new__(implementation)
    view.__dict__ = bridge.__dict__
    return view


def _comm_entry(method):
    """Select one implementation per operation, including all nested calls."""
    @wraps(method)
    def call(self, *args, **kwargs):
        units = self.units
        if self is self._transport and units is not None:
            view = units.current.comm
            if view is self or view.__dict__ is not self.__dict__:
                raise RuntimeError("Wrong communication transport")
            return getattr(view, method.__name__)(*args, **kwargs)
        return method(self, *args, **kwargs)

    return call


class Bridge:
    UPDATE_TIMEOUT = 2.0

    def __init__(self, team, d, pipe=Pipe):
        self._transport = self
        self.units = None
        self.team = team
        self.d = d
        self.s = d.s
        self.pipe = pipe
        self.pipes = {}
        self.status = {}
        self.inbox = Queue()
        self._media_due = {}
        self.tickets = {}
        self.name_queue = Queue()
        self.name_due = {}
        self.list_due = {}
        self.d.sender = self.send
        self.d.report_bridge = self
        self.d.check = self.access
        self.d.ack = self.ack
        self._paused = None
        self._resuming = []
        self._update_dirty = threading.Event()
        self.stopping = threading.Event()

    def busy_for_update(self):
        # Never wait on a current change of binding, thread or profile.
        if settings.desktop() or not self.s.lock.acquire(blocking=False):
            return True
        try:
            t = self.team.get()
            pipes = self.pipes.copy()
            # unfinished_tasks includes the interval from get() through the
            # directory lookup and durable insertion of either msg: or hold:.
            return bool(
                self.inbox.unfinished_tasks or self.name_queue.unfinished_tasks or self._media_due
                or self.tickets or t["pending"] or set(t["apps"]) != set(pipes)
                or any(th.is_alive() for th in self._resuming)
                or (self._paused and (
                    self._update_dirty.is_set() or self._paused[0] != pipes
                ))
                or any(
                    p.pending or p.p.poll() is not None
                    or self.status.get(mid, {}).get("state") != "已连接"
                    for mid, p in pipes.items()
                )
            )
        except Exception:
            return True
        finally:
            self.s.lock.release()

    def _pause_pipe(self, mid, pipe, ready, release):
        # Use the same worker to cancel a pause whose acknowledgement was
        # lost or delayed. A resume must never overtake its own pause.
        try:
            held = pipe.call("pauseInbound", timeout=self.UPDATE_TIMEOUT)
            ready.put(held.get("paused") is True)
        except Exception:
            ready.put(False)
        release.wait()
        if self.stopping.is_set() or self.pipes.get(mid) is not pipe:
            return
        try:
            ensure(pipe.call("resumeInbound", timeout=20).get("resumed") is True)
        except Exception:
            # The existing connection runner will re-open this exact binding
            # and recover with fresh cursors if the SDK failed to reconnect.
            if self.pipes.get(mid) is pipe:
                self.status[mid] = dict(state="连接中断，离线消息可能不全")
                pipe.close()

    def pause_for_update(self):
        """Called by the standalone updater after it has gated new web writes."""
        if self._paused or self.busy_for_update():
            return False
        pipes = self.pipes.copy()
        ready, release, workers = Queue(), threading.Event(), []
        self._update_dirty.clear()
        self._paused = (pipes, release, workers)
        deadline = time.monotonic() + self.UPDATE_TIMEOUT
        ok = False
        try:
            for mid, pipe in pipes.items():
                th = threading.Thread(
                    target=self._pause_pipe, args=(mid, pipe, ready, release), daemon=True
                )
                th.start()
                workers.append(th)
            for _ in workers:
                if not ready.get(timeout=max(0, deadline - time.monotonic())):
                    return False
            if pipes:
                # Each pipe's stdout reader queued all preceding events before
                # resolving pauseInbound. Wait for the consumer, not empty().
                barrier = threading.Event()
                self.inbox.put(barrier)
                if not barrier.wait(max(0, deadline - time.monotonic())):
                    return False
            ok = not release.is_set() and not self.busy_for_update()
            return ok
        except (Empty, RuntimeError):
            return False
        finally:
            if not ok:
                self.resume_after_update()

    def resume_after_update(self):
        if self._paused:
            _, release, self._resuming = self._paused
            self._paused = None
            release.set()

    @_comm_entry
    def request_names(self, mid, a):
        # Coalesce owner page polls. Only this worker does directory I/O.
        if not a or mid not in self.pipes:
            return
        with self.s.lock:
            now = time.monotonic()
            if self.list_due.get(a["version"], 0) > now:
                return
            self.list_due[a["version"]] = now + 120
            self.name_queue.put((mid, a["version"], None))

    def name_worker(self):
        while True:
            item = self.name_queue.get()
            try:
                if item is None:
                    return
                mid, version, d = item
                if d is None:
                    for k in self.s.keys("dialog:" + version + ":"):
                        record = self.s.get(k)
                        if record:
                            self.name_queue.put((mid, version, record))
                    self.sync_owner_name(mid, version)
                else:
                    self.sync_name(mid, version, d)
            except Exception:
                # Optional metadata must never block a reply or clear a saved name.
                continue
            finally:
                self.name_queue.task_done()

    @_comm_entry
    def sync_owner_name(self, mid, version):
        t = self.team.get()
        a = t["apps"].get(mid)
        p = self.pipes.get(mid)
        if (
            not p
            or not a
            or a["version"] != version
            or t["members"][mid].get("retired")
        ):
            return
        pid = principal(a["principal"])
        token = ("owner", pid)
        if pid not in t["owners"] or self.name_due.get(token, 0) > time.monotonic():
            return
        result = p.call("ownerName", timeout=12)
        name = sender_name(result.get("name"))
        if not name or result.get("from") != a["app"]["user_info"]["open_id"]:
            return
        with self.s.lock:
            live = self.team.get()
            if (
                self.pipes.get(mid) != p
                or live["apps"].get(mid) != a
                or pid not in live["owners"]
                or live["members"][mid].get("retired")
            ):
                return
            cache = "owner-name:" + pid
            if self.s.get(cache) != name:
                self.s.put(cache, name)
            self.name_due[token] = time.monotonic() + 3600

    @_comm_entry
    def sync_name(self, mid, version, d):
        if not is_guest_enabled():
            return
        sender = d["from"]
        cid = d["cid"]
        token = (mid, version, sender)
        if cid == "owner:" + mid or self.name_due.get(token, 0) > time.monotonic():
            return
        p = self.pipes.get(mid)
        if not p:
            return

        def target(t):
            a = t["apps"].get(mid)
            c = t["chats"].get(cid)
            if (
                not a
                or a["version"] != version
                or self.pipes.get(mid) != p
                or not c
                or not c.get("thread")
                or cid in t["revoked"]
                or c["member"] != mid
                or t["members"][mid].get("retired")
            ):
                return
            uid = identify(a, d)
            if uid in t["owners"] or c["uid"] != uid or cid != uid + ":" + mid:
                return
            person = t["people"].get(uid)
            if person and person.get(mid) == sender:
                return person

        before = target(self.team.get())
        if before is None:
            return
        self.name_due[token] = time.monotonic() + 120
        # Directory visibility alone does not identify personal accounts.
        # The original direct message may prove access just for this lookup.
        evidence = {"from": sender}
        message = d.get("message") or d.get("nameMessage")
        if message:
            evidence.update(message=message, chat=d["chat"], at=d["at"])
        result = p.call("displayName", timeout=15, **evidence)
        name = sender_name(result.get("name"))
        if not name or result.get("from") != sender:
            return
        # Unbinding, revocation, or newer metadata may have arrived during the lookup.
        with self.s.lock:
            t = self.team.get()
            person = target(t)
            if person is None or person.get("name") != before.get("name"):
                return
            if person.get("name") != name:
                person["name"] = name
                self.team.save(t)
                if getattr(self.team, "local_sidebar", None):
                    self.team.local_sidebar.wake.set()
        # Existing desktop projects can still carry an old placeholder, even
        # when the web label already matches. Keep desktop I/O outside the lock.
        if settings.desktop() and not self.team.mockapi:
            from sidebar import verified

            def still_bound(latest):
                return (target(latest) or {}).get("name") == name and all(
                    latest["chats"][cid].get(k) == t["chats"][cid].get(k)
                    for k in ("thread", "project", "cwd")
                )

            verified(self.team, [cid], name_guard=still_bound)
        self.name_due[token] = time.monotonic() + 3600

    def start_pair(self, mid):
        with self.s.lock:
            t = self.team.get()
            m = self.team.member(t, mid)
            ensure(
                mid not in t["apps"]
                and mid not in t["pending"]
                and mid not in self.tickets,
                "请先核对已有绑定",
            )
            version = ticket()
            self.tickets[mid] = version
            self.status[mid] = {"state": "正在申请二维码"}

        def pair():
            wait = _BindWait(lambda: self.tickets.get(mid) == version)

            def event(x):
                with self.s.lock:
                    if wait.active() and (state := wait.event(x)):
                        self.status[mid] = state

            p = None
            try:
                p = self.pipe(event)
                a = next(x for x in self.team.avatars if x["no"] == m["avatar"])
                preset = app_preset(m, a)
                r = p.call("bind", bind_wait=wait, preset=preset)
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.offer(mid, r, version)
            except Exception as exc:
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.status[mid] = {"state": wait.failure(exc)}
            finally:
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.tickets.pop(mid, None)
                if p:
                    p.close()

        threading.Thread(target=pair, daemon=True).start()

    def offer(self, mid, r, version):
        t = self.team.get()
        self.team.member(t, mid)
        ensure(
            mid not in t["apps"]
            and all(
                a["app"]["client_id"] != r["app"]["client_id"]
                for a in t["apps"].values()
            )
        )
        ensure(re.fullmatch("on_[a-zA-Z0-9_-]+", r["principal"]))
        r = dict(r, version=version, expires=time.time() + 300)
        if t["owners"] and principal(r["principal"]) not in t["owners"]:
            t["pending"][mid] = r
            self.team.save(t)
            self.status[mid] = {"state": "请班长确认新增身份"}
            return
        self.activate(t, mid, r)

    def activate(self, t, mid, r):
        pid = principal(r["principal"])
        ensure(
            mid not in t["apps"]
            and all(
                a["app"]["client_id"] != r["app"]["client_id"]
                for a in t["apps"].values()
            )
        )
        if pid not in t["owners"]:
            for cid, c in list(t["chats"].items()):
                if c["uid"] == pid:
                    self.revoke(t, cid)
                    import dialogs
                    for chat in dialogs.all_chats(self.team, c):
                        self.team.client(c).call("thread/archive", threadId=chat["thread"])
                    t["archived"].append(t["chats"].pop(cid))
            t["owners"].append(pid)
        t["apps"][mid] = r
        t["pending"].pop(mid, None)
        self.team.save(t)
        self.connect(mid, r)

    def confirm(self, mid, token, role):
        with self.s.lock:
            t = self.team.get()
            r = t["pending"].get(mid)
            ensure(
                role == "owner"
                and r
                and secrets.compare_digest(r["version"], token)
                and t["owners"]
            )
            if r["expires"] <= time.time():
                self.cancel(mid)
                raise Rejected("确认已过期")
            p = self.pipe(lambda x: None)
            try:
                ensure(
                    r["principal"] == p.call("verify", app=r["app"])["principal"]
                    and r["expires"] > time.time()
                )
            finally:
                p.close()
            self.activate(t, mid, r)

    def cancel(self, mid):
        with self.s.lock:
            self.tickets.pop(mid, None)
            t = self.team.get()
            t["pending"].pop(mid, None)
            self.team.save(t)
            self.status.pop(mid, None)

    def unbind(self, mid):
        with self.s.lock:
            t = self.team.get()
            ensure(mid in t["apps"])
            t["apps"].pop(mid)
            self.team.save(t)
            if not settings.desktop():
                from extensions import sync_local_guest
                for chat in t["chats"].values():
                    if chat["member"] == mid and chat["uid"] != "owner":
                        sync_local_guest(self.team, chat)
            p = self.pipes.pop(mid, None)
            self.status.pop(mid, None)
        if p:
            p.close()

    def revoke(self, t, cid):
        if cid not in t["revoked"]:
            t["revoked"].append(cid)
        self.s.put("direct:" + cid, None)
        if t["chats"].get(cid, {}).get("group"):
            self.s.put("group-turn:" + cid, None)
        self.team.save(t)
        self.d.stop(cid)
        c = t["chats"].get(cid)
        if c and c["uid"] != "owner" and not settings.desktop():
            from extensions import sync_local_guest
            sync_local_guest(self.team, c)
        if c and c.get("thread"):
            if c.get("verifiedProfile"):
                for prefix in ("readgrant:", "webgrant:", "webtab:"):
                    self.s.put(prefix + c["verifiedProfile"], None)
                if settings.desktop():
                    self.s.put("desktop-proof:" + cid, None)
            api = self.team.client(c)
            import dialogs
            for chat in dialogs.all_chats(self.team, c):
                for turn in api.read(chat)["turns"]:
                    if turn["status"] == "inProgress":
                        api.call("turn/interrupt", threadId=chat["thread"], turnId=turn["id"])

    @_comm_entry
    def info(self, mid):
        with self.s.lock:
            t = self.team.get()
            r = t["pending"].get(mid)
            if r and r["expires"] <= time.time():
                self.cancel(mid)
                r = None
            info = dict(
                self.status.get(mid, {"state": "未绑定"}),
                bound=mid in t["apps"],
                pending=r["version"] if r else None,
                waiting=mid in self.tickets,
            )
            # Stop showing an expired image. Keep the valid binding attempt
            # alive for a scan that arrived just before its polling deadline.
            if info.get("qr") and info["qrExpiresAt"] <= time.time() * 1000:
                info.pop("qr")
                info.update(qrExpired=True, state="二维码已过期，正在核验扫码结果")
            return info

    @_comm_entry
    def dialogues(self, mid, a):
        t = self.team.get()
        results = []
        for k in self.s.keys("dialog:" + a["version"] + ":"):
            d = self.s.get(k)
            if (
                permitted_sender(a, d["from"])
                and d["cid"] not in t["revoked"]
                and d["cid"] in t["chats"]
                and t["chats"][d["cid"]]["member"] == mid
                and d["at"] > 0
            ):
                d["seen"] = [
                    b["origin"]["message"]
                    for b in self.d.batch(d["cid"])
                    if b["origin"]
                    and b["origin"]["version"] == a["version"]
                    and b["origin"]["chat"] == d["chat"]
                    and b["origin"]["from"] == d["from"]
                ]
                results.append(d)
        return results

    @_comm_entry
    def reconnected(self, mid, a, p):
        # Run on the inbox thread. The pipe reader must remain free to resolve
        # pending calls and must never wait for a database lock.
        if self.pipes.get(mid) != p or self.team.get()["apps"].get(mid) != a:
            return
        self.status[mid] = dict(state="已连接")
        try:
            p.call("recover", timeout=10, dialogues=self.dialogues(mid, a))
            self.request_names(mid, a)
        except (Rejected, Unknown, OSError, KeyError):
            if self.pipes.get(mid) == p:
                self.status[mid] = dict(state="已连接，历史消息补收不完整")

    def connect(self, mid, a):
        # A new binding must not keep a version's request handlers alive
        # for the lifetime of the Feishu connection.
        if self is not self._transport:
            return self._transport.connect(mid, a)
        self.status[mid] = dict(state="连接中")

        def runner():
            while not self.stopping.is_set() and self.team.get()["apps"].get(mid) == a:
                p = None

                def event(x):
                    if self.pipes.get(mid) != p:
                        return
                    if self._paused:
                        self._update_dirty.set()
                    if x["type"] == "updateActivity":
                        return
                    if x["type"] == "in":
                        self.inbox.put((mid, a, x))
                    elif x["type"] == "reconnected":
                        self.inbox.put((mid, a, {"type": "reconnected", "pipe": p}))
                    elif x["type"] == "failure" and x.get("reason") in (
                        "mediaDenied",
                        "mediaTooLarge",
                    ):
                        self.status[mid] = dict(
                            state="缺少消息附件读取权限"
                            if x["reason"] == "mediaDenied"
                            else "接收的附件超过 100 MB"
                        )
                    else:
                        self.status[mid] = dict(
                            state={
                                "online": "已连接",
                                "offline": "连接中断，离线消息可能不全",
                                "incomplete": "已连接，历史消息补收不完整",
                                "failure": "收到未能核验的消息或附件",
                            }.get(x["type"], "连接中")
                        )

                try:
                    path = self.s.root / "接收" / a["version"]
                    path.mkdir(parents=True, exist_ok=True)
                    p = self.pipe(event)
                    self.pipes[mid] = p
                    p.call(
                        "connect",
                        stage=str(path),
                        principal=a["principal"],
                        app=a["app"],
                        dialogues=self.dialogues(mid, a),
                    )
                    if self.pipes.get(mid) == p:
                        self.status[mid] = dict(state="已连接")
                        self.request_names(mid, a)
                    p.p.wait()
                except Exception:
                    if p:
                        p.close()
                if self.pipes.get(mid) == p:
                    self.status[mid] = dict(state="连接失败，离线消息可能不全")
                self.stopping.wait(12)

        threading.Thread(target=runner, daemon=True).start()

    def stop(self):
        self.stopping.set()
        if self._paused:
            self._paused[1].set()
        self.name_queue.put(None)
        self.inbox.put(threading.Event())

    def listener(self):
        names = threading.Thread(target=self.name_worker, daemon=True)
        names.start()
        # A quoted video may take seconds to arrive. Keep DMs and other
        # rooms moving, but never overtake another event from the same room.
        lanes = [Queue() for _ in range(4)]
        workers = [threading.Thread(target=self._room_worker, args=(q,), daemon=True)
                   for q in lanes]
        for worker in workers:
            worker.start()
        for mid, a in self.team.get()["apps"].items():
            self.connect(mid, a)
        for k in self.s.keys("media-pending:"):
            item = self.s.get(k)
            if item:
                self._media_due[k] = item["due"]
        while not self.stopping.is_set():
            try:
                self._retry_media()
            except Exception:
                logging.getLogger(__name__).warning("Feishu media check interrupted")
                self.stopping.wait(1)
            try:
                self._consume(lanes)
            except Exception:
                # One broken event must not disconnect all private chats.
                logging.getLogger(__name__).warning("Feishu inbox interrupted")
                self.stopping.wait(1)
        for lane in lanes:
            lane.put(None)
        for worker in workers:
            worker.join()
        names.join()

    def _room_worker(self, lane):
        while (item := lane.get()) is not None:
            try:
                self._dispatch(*item)
            except Exception:
                logging.getLogger(__name__).warning("Feishu room event interrupted")
            finally:
                # Keep the updater fenced until acceptance or a durable retry.
                self.inbox.task_done()

    @_comm_entry
    def _retry_media(self):
        # The initial access check precedes chat creation. Persist transient
        # failures until the original pipe can verify them, without keeping
        # other members waiting in the inbox or granting an unverified DM.
        now = time.time()
        for k, due in list(self._media_due.items()):
            if due > now:
                continue
            with self.s.lock:
                row = self.s.get(k)
                if not row:
                    self._media_due.pop(k, None)
                    continue
                mid, version, event = row["mid"], row["version"], row["event"]
                app = self.team.get()["apps"].get(mid)
                if not app or app["version"] != version:
                    discard_duplicates(self.s.root / "接收" / version, event["files"])
                elif mid not in self.pipes and now < row["expires"]:
                    self._media_due[k] = now + 2
                    continue
                elif now >= row["expires"]:
                    self._reject_media(mid, version, event, "unavailable")
                else:
                    self._media_due.pop(k, None)
                    self.inbox.put((mid, app, event))
                    continue
                self._media_due.pop(k, None)
                self.s.put(k, None)

    @_comm_entry
    def _reject_media(self, mid, version, event, reason):
        k = "media-rejected:" + key(mid, version, event["message"])
        self.s.put(k, dict(reason=reason, created=time.time()))
        self.status.setdefault(mid, dict(state="已连接"))["mediaWarning"] = tr(
            "有群消息未通过核验，未提交。", "A group message failed verification and was not submitted."
        ) if event.get("group") else tr(
            "有附件未通过核验，未提交。", "An attachment could not be verified and was not submitted."
        )
        discard_duplicates(self.s.root / "接收" / version, event["files"])

    def _consume(self, lanes=None):
        try:
            item = self.inbox.get(timeout=1 if lanes or self._media_due else None)
        except Empty:
            return
        assigned = False
        try:
            if isinstance(item, threading.Event):
                return
            if self._paused:
                self._update_dirty.set()
            mid, a, x = item
            if x["type"] == "reconnected":
                self.reconnected(mid, a, x["pipe"])
                return
            if lanes and x.get("group") is True:
                index = int(key(mid, a["version"], x.get("chat"))[:8], 16) % len(lanes)
                lanes[index].put(item)
                assigned = True
            else:
                self._dispatch(mid, a, x)
        finally:
            if not assigned:
                self.inbox.task_done()
            if isinstance(item, threading.Event):
                item.set()

    @_comm_entry
    def _dispatch(self, mid, a, x):
        try:
            self.receive(mid, a, x)
        except Exception as exc:
            logging.getLogger(__name__).warning("Feishu event held (%s)", type(exc).__name__)
            self.s.put(
                "hold:" + key(mid, x["message"]),
                dict(mid=mid, event=x, version=a["version"]),
            )
            self.status[mid] = dict(state="消息待核验，请检查飞书连接")
        if x.get("files") or x.get("group"):
            k = "media-pending:" + key(mid, a["version"], x["message"])
            with self.s.lock:
                if k not in self._media_due and (self.s.get(k) or {}).get("event") == x:
                    self.s.put(k, None)

    @_comm_entry
    def recover_direct(self, mid, handle):
        # Management can select a stored event, never supply a new recipient or body.
        with self.s.lock:
            ensure(
                isinstance(handle, str) and re.fullmatch("hold:[0-9a-f]{64}", handle)
            )
            held = self.s.get(handle)
            t = self.team.get()
            a = t["apps"].get(mid)
            ensure(
                a and held and held["mid"] == mid and held["version"] == a["version"]
            )
            x = held["event"]
            ensure(not x.get("group") and "groupProof" not in x)
            ensure(x["type"] == "in" and handle == "hold:" + key(mid, x["message"]))
            uid = identify(a, x)
            cid = uid + ":" + mid
            ensure(uid not in t["owners"] and cid not in t["revoked"])
            rid = "msg:" + key(cid, "飞书", x["message"])
            existing = self.s.get(rid)
            if not existing:
                ensure(
                    not any(
                        b["status"]
                        in ("排队", "提交中", "交付中", "插话", "已提交", "核实中")
                        for b in self.d.batch(cid)
                    ),
                    "此人的上一条消息还在处理中",
                )
                self.receive(mid, a, x)
                existing = self.s.get(rid)
            ensure(
                existing
                and existing["cid"] == cid
                and existing["origin"]["version"] == a["version"]
                and all(
                    existing["origin"][k] == x[k] for k in ("chat", "from", "message")
                )
            )
            self.s.put(handle, None)
            if self.status.get(mid, {}).get("state", "").startswith(
                "消息待核验"
            ) and not any(
                h and h.get("mid") == mid and h.get("version") == a["version"]
                for h in (self.s.get(k) for k in self.s.keys("hold:"))
            ):
                self.status[mid] = dict(state="已连接")
            return dict(status=existing["status"])

    @_comm_entry
    def _receive_group(self, mid, a, x):
        # A group is a separate guest workspace, even when the sender scanned
        # the pairing code. Never derive a DM, an owner or a contact from it.
        version, room = a["version"], x["chat"]
        stage = self.s.root / "接收" / version
        ensure(x.get("group") is True and isinstance(room, str)
               and re.fullmatch(r"oc_[\w-]{1,128}", room))
        ensure("senderApp" not in x and ("botMention" not in x or x["botMention"] is True))
        uid = group_uid(mid, version, room)
        cid = uid + ":" + mid
        origin = dict(group_fields(x), version=version, person=uid)
        rid = "msg:" + key(cid, "飞书", x["message"])
        token = key(mid, version, x["message"])
        slot = "media-pending:" + token
        retry = self.s.get(slot)
        if retry and retry["event"] != x:
            discard_duplicates(stage, [f for f in x["files"] if f not in retry["event"]["files"]])
            return

        def blocked(t):
            return (not is_guest_enabled() or not permitted_sender(a, x["from"])
                    or uid in t["owners"] or cid in t["revoked"]
                    or t["apps"].get(mid) != a or self.s.get(rid)
                    or self.s.get("media-rejected:" + token))

        if blocked(self.team.get()):
            discard_duplicates(stage, x["files"])
            return
        pipe = self.pipes.get(mid)
        fields = group_fields(origin)
        if x.get("groupQuote"):
            fields["groupQuote"] = x["groupQuote"]
        try:
            result = (pipe.call("access", timeout=45, includeName=True, **fields)
                      if pipe else {})
        except (Unknown, Rejected, OSError):
            result = {}
        # Only trust the receiving transport's response to this exact mention.
        # Do not persist supplemental staging paths in the replayable event.
        extras = result.get("groupFiles") or []
        ensure(isinstance(extras, list) and len(set(extras)) == len(extras) and all(
            isinstance(f, str) and re.fullmatch(
                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.[a-z0-9]{1,12}", f
            ) and f not in x["files"] for f in extras))
        with ExitStack() as cleanup, self.s.lock:
            # Files accepted by receive_files have already left staging.
            cleanup.callback(discard_duplicates, stage, extras)
            t = self.team.get()
            if blocked(t):
                discard_duplicates(stage, x["files"])
                return
            if pipe is not self.pipes.get(mid) or result.get("ok") is None:
                now = time.time()
                retry = retry or dict(mid=mid, version=version, event=x, attempts=0, expires=now + 180)
                if retry["attempts"] < 3 and now < retry["expires"]:
                    retry["attempts"] += 1
                    retry["due"] = now + 4 ** retry["attempts"]
                    self.s.put(slot, retry)
                    self._media_due[slot] = retry["due"]
                    return
                self._reject_media(mid, version, x, "unavailable")
                return
            if result.get("ok") is not True or result.get("group") is not True:
                self._reject_media(mid, version, x, "unverified")
                return
            peer = None
            if x.get("botMention"):
                peer = group_peer(t, mid, result.get("senderApp"))
                pinned = result.get("groupProof")
                if not peer or not isinstance(pinned, str) or not re.fullmatch("[0-9a-f]{64}", pinned):
                    discard_duplicates(stage, x["files"])
                    return
                origin.update(senderApp=result["senderApp"], groupProof=pinned)
            elif "senderApp" in result:
                discard_duplicates(stage, x["files"])
                return
            m = self.team.member(t, mid)
            room_info = t["people"].setdefault(uid, dict(
                group=True, name="", member=mid, binding=version, room=room))
            ensure(group_record(t, uid) and group_origin(t, dict(
                uid=uid, member=mid, group=True), origin))
            title = sender_name(x.get("groupName"))
            if title and title != room_info["name"]:
                room_info["name"] = title
                if cid in t["chats"] and settings.desktop():
                    self.s.put("sidebar:pending", True)
                if getattr(self.team, "local_sidebar", None):
                    self.team.local_sidebar.wake.set()
            if peer:
                origin["speaker"] = tr("机器人 · ", "Bot · ") + sender_name(peer["name"])
            else:
                speakers = room_info.setdefault("speakers", {})
                number = speakers.setdefault(key(x["from"]), len(speakers) + 1)
                name = sender_name(result.get("name")) if result.get("from") == x["from"] else ""
                origin["speaker"] = name or tr(f"班友 {number:02d}", f"Teammate {number:02d}")
            self.team.save(t)
            c = self.team.chat(t, m, uid)
            ensure(group_origin(t, c, origin))
            if c.get("verifiedProfile"):
                from extensions import sync_access
                sync_access(self.team, c)
            source = result.get("groupFileSource")
            ensure(not extras or (not x["files"] and source in ("quoted", "recent")))
            if extras:
                paths = receive_files(c, stage, extras, result.get("groupFileNames"))
            else:
                paths = receive_files(c, stage, x["files"], x.get("fileNames"))
            # Only the reply from this verified pipe can supply background.
            # Do not take it from the event, a direct chat or a later send.
            text = x["text"]
            if x.get("mentionOnly") is True and not x.get("parent_id"):
                if not paths:
                    origin["mentionOnly"] = True
                elif extras and source == "recent" and not peer:
                    text = tr("[单独 @，附本人发送的附件]", "[Mention with the sender's attachments]")
            self.d.accept(c, x["message"], text, paths, "飞书", origin,
                          group_context=result.get("groupContext"),
                          group_quote=result.get("groupQuoteIssue") or result.get("groupQuoteText"),
                          group_source=source if extras else None,
                          group_issue=result.get("groupFileIssue"))

    @_comm_entry
    def receive(self, mid, a, x):
        # Directory requests and direct-message verification can block. Do not
        # hold the store lock across them. Revalidate the app, identity and
        # conversation after returning from the network.
        t = self.team.get()
        ensure(t["apps"].get(mid) == a)
        if any(k in x for k in ("group", "groupProof", "groupName", "botMention", "senderApp")):
            return self._receive_group(mid, a, x)
        if not permitted_sender(a, x["from"]):
            return
        pid = identify(a, x)
        scanner = x["from"] == a["app"]["user_info"]["open_id"]
        owner = scanner or additional_owner(t, a, pid)
        uid = "owner" if owner else pid
        cid = uid + ":" + mid
        stage = self.s.root / "接收" / a["version"]
        rid = "msg:" + key(cid, "飞书", x["message"])
        rejected = "media-rejected:" + key(mid, a["version"], x["message"])
        waiting = "media-pending:" + key(mid, a["version"], x["message"])
        retry = self.s.get(waiting) if x["files"] else None
        if retry and retry["event"] != x:
            discard_duplicates(stage, [f for f in x["files"] if f not in retry["event"]["files"]])
            return
        if cid in t["revoked"] or self.s.get(rid) or self.s.get(rejected):
            discard_duplicates(stage, x["files"])
            return
        if (scanner and pid in t["owners"] and x.get("type") == "in"
                and x["files"] == [] and "mediaProof" not in x):
            # Only the verified scanner's DM can answer a pending approval.
            # Catch-up can omit parent_id. The control handler consumes stale
            # choices too, so they never become prompts for the current task.
            import plan_reports
            if plan_reports.receive(self, mid, a, x):
                return
        if not owner:
            ensure(pid not in t["owners"])
            first = cid not in t["chats"] and not sender_name(
                t["people"].get(uid, {}).get("name")
            )
            p = self.pipes[mid]
            for attempt in range(2):
                try:
                    access = p.call(
                        "access",
                        timeout=12,
                        includeName=first,
                        **media_check_fields(x),
                        **{k: x.get(k) for k in ("from", "chat", "message", "at")},
                    )
                    if x["files"] and access.get("mediaIssue") in MEDIA_ISSUES:
                        break
                    ensure(type(access.get("ok")) is bool, "分享状态待核验")
                    break
                except (Rejected, Unknown, OSError):
                    if self.pipes.get(mid) is not p or (attempt and not x["files"]):
                        raise
                    if attempt:
                        access = dict(ok=None, mediaIssue="unavailable")
        with self.s.lock:
            t = self.team.get()
            ensure(t["apps"].get(mid) == a)
            if (
                not permitted_sender(a, x["from"])
                or cid in t["revoked"]
                or self.s.get(rid) or self.s.get(rejected)
            ):
                discard_duplicates(stage, x["files"])
                return
            if owner:
                ensure(pid in t["owners"] and (scanner or additional_owner(t, a, pid)))
            else:
                ensure(pid not in t["owners"] and self.pipes.get(mid) is p)
                if x["files"] and access.get("mediaIssue"):
                    # An unverified first contact must never open a chat, revoke
                    # another DM, trigger a reply, or block the entire inbox.
                    issue = access["mediaIssue"]
                    if issue == "unavailable":
                        now = time.time()
                        retry = retry or dict(mid=mid, version=a["version"], event=x,
                                              attempts=0, expires=now + 180)
                        if retry["attempts"] < 3 and now < retry["expires"]:
                            retry["attempts"] += 1
                            retry["due"] = now + 4 ** retry["attempts"]
                            self.s.put(waiting, retry)
                            self._media_due[waiting] = retry["due"]
                            return
                    self._reject_media(mid, a["version"], x, issue)
                    return
                if access["ok"] is False:
                    discard_duplicates(stage, x["files"])
                    self.revoke(t, cid)
                    return
                person = t["people"].setdefault(uid, dict(name=""))
                name = (
                    sender_name(access.get("name"))
                    if first and access.get("from") == x["from"]
                    else ""
                )
                name = name or sender_name(x.get("name"))
                if name and person.get("name") != name:
                    person["name"] = name
                    if getattr(self.team, "local_sidebar", None):
                        self.team.local_sidebar.wake.set()
                person[mid] = x["from"]
                self.team.save(t)
            m = self.team.member(t, mid)
            c = self.team.chat(t, m, uid)
            if not owner and c.get("verifiedProfile"):
                from extensions import sync_access
                sync_access(self.team, c)
            origin = {
                "version": a["version"],
                "person": uid,
                **{k: x[k] for k in ("from", "chat", "message")},
            }
            external = not owner and access.get("direct") is True
            if external or (owner and not scanner) or x["files"]:
                origin["at"] = x["at"]
            if x["files"] and "mediaProof" in x:
                origin["mediaProof"] = x["mediaProof"]
            for field in ("parent_id", "root_id"):
                if isinstance(x.get(field), str) and re.fullmatch(r"om_[\w-]{1,128}", x[field]):
                    origin[field] = x[field]
            paths = receive_files(c, stage, x["files"], x.get("fileNames"))
            self.d.accept(c, x["message"], x["text"], paths, "飞书", origin)
            if external:
                slot = "direct:" + c["cid"]
                last = self.s.get(slot) or {}
                if (
                    last.get("version") != a["version"]
                    or last.get("thread") != c["thread"]
                    or last.get("at", 0) <= x["at"]
                ):
                    self.s.put(slot, dict(origin, thread=c["thread"]))
            k = "dialog:" + a["version"] + ":" + key(x["chat"], x["from"])
            dialog = dict(
                cid=c["cid"],
                **{k: x.get(k, "") for k in ("from", "chat", "union", "at")},
            )
            if external or (owner and not scanner):
                dialog["message"] = x["message"]
            elif not owner:
                # Keep a verified lookup reference without granting DM-based recovery.
                dialog["nameMessage"] = x["message"]
            if (x.get("at") or 0) > self.s.get(k, {}).get("at", 0):
                self.s.put(k, dialog)
            if uid != "owner":
                self.name_queue.put((mid, a["version"], dialog))

    @_comm_entry
    def destination(self, b):
        """Pin a reply to its original binding, sender, session and transport."""
        with self.s.lock:
            t = self.team.get()
            c = t["chats"].get(b.get("cid"))
            if not c or not b.get("origin"):
                return
            mid = c["member"]
            p = self.pipes.get(mid)
            sender = b["origin"].get("from")
            a = t["apps"].get(mid)
            if not p or not permitted_sender(a, sender) or not a.get("version"):
                return
            if not self.d.valid(t, b):
                return
            if c.get("group"):
                if group_origin(t, c, b["origin"]):
                    return mid, p
                return
            expected = (
                a["app"]["user_info"]["open_id"]
                if c["uid"] == "owner"
                else t["people"].get(c["uid"], {}).get(mid)
            )
            if sender == expected:
                if (
                    c["uid"] == "owner"
                    and principal(a.get("principal")) not in t["owners"]
                ):
                    return
                return mid, p
            if c["uid"] == "owner" and settings.desktop():
                # Reread the receiver's binding-specific DM, never infer
                # cross-app owner status from the job's person field alone.
                chat = b["origin"]["chat"]
                d = self.s.get("dialog:" + a["version"] + ":" + key(chat, sender))
                if (
                    d
                    and d.get("cid") == c["cid"]
                    and d.get("from") == sender
                    and d.get("chat") == chat
                    and additional_owner(t, a, identify(a, d))
                ):
                    return mid, p

    @_comm_entry
    def bound_dm(self, b):
        origin = b["origin"]
        if not origin.get("at") or origin.get("person") == "owner":
            return False
        original = self.s.get("direct:" + b["cid"]) or {}
        return bool(original.get("thread") and original["thread"] == b.get("baseThread", b.get("thread")) and all(
            original.get(k) and original[k] == origin.get(k)
            for k in ("version", "person", "chat", "from")
        ))

    @_comm_entry
    def access(self, b):
        target = self.destination(b)
        if not target:
            return False
        mid, p = target
        if b["origin"].get("group"):
            # Revoking or editing one post must not revoke the entire group.
            try:
                result = p.call("access", timeout=12, **group_fields(b["origin"]))
            except (Unknown, Rejected, OSError):
                return False
            with self.s.lock:
                if self.pipes.get(mid) is not p or not self.destination(b):
                    return False
                if result.get("ok") is False and self.s.get(b["id"]) == b:
                    self.d.change(b, "已停止", ack="已停止" if b.get("ack") == "待发送" else b.get("ack"))
                return result.get("ok") is True and result.get("group") is True
        pending_text = (
            b.get("status") == "排队" and b.get("via") == "飞书"
            and b["origin"].get("person") != "owner" and b["origin"].get("at")
            and not any(b.get(k) for k in ("files", "turn", "queue_id", "plan", "receipts"))
        )
        try:
            result = p.call(
                "access",
                **media_check_fields(b),
                **({"readRevision": True} if pending_text else {}),
                **({"boundDirect": self.bound_dm(b)} if pending_text or b.get("editedDM") else {}),
                **({"confirmedRevision": b["text"]} if b.get("editedDM") else {}),
                **{
                    k: v
                    for k, v in b["origin"].items()
                    if k in ("from", "chat", "message", "at")
                },
            )
            ok = result["ok"]
        except (Unknown, Rejected, OSError):
            return False
        with self.s.lock:
            if self.pipes.get(mid) is not p or not self.destination(b):
                return False
            if b.get("files") and result.get("mediaIssue") in MEDIA_ISSUES:
                self.d.fail_check(b, result["mediaIssue"])
                return False
            if "revision" in result:
                text = result["revision"]
                if (ok is not True or not pending_text or result.get("direct") is not True
                        or not isinstance(text, str) or not text.strip()
                        or self.s.get(b["id"]) != b):
                    return False
                if b.get("text") != text or not b.get("editedDM"):
                    b.update(text=text, editedDM=True)
                    self.s.put(b["id"], b)
            if ok is False and b["origin"]["person"] != "owner":
                self.revoke(self.team.get(), b["cid"])
            return ok is True

    @_comm_entry
    def ack(self, b):
        # Independent idempotency key. A receipt for this reply is not a delivery.
        target = self.destination(b)
        if not target:
            return dict(state="已停止")
        o = b["origin"]
        _, p = target
        receipt = tr("已读", "Read")
        return p.call(
            "send",
            timeout=10,
            to=o["from"],
            chat=o["chat"],
            message=o["message"],
            token=key(b["id"], "ack")[:32],
            text=receipt,
            **media_check_fields(b),
            **({"confirmedRevision": b["text"], "boundDirect": self.bound_dm(b)} if b.get("editedDM") else {}),
            **({"at": o["at"]} if "at" in o else {}),
        )

    def _peer_binding(self, mid, room, name):
        t = self.team.get()
        matches = [(k, m) for k, m in t["members"].items()
                   if m.get("name") == name and not m.get("retired")]
        if len(matches) != 1:
            return
        peer, member = matches[0]
        binding = t["apps"].get(peer) or {}
        app_id = binding.get("app", {}).get("client_id")
        version = binding.get("version")
        pipe = self.pipes.get(peer)
        if (not member.get("ready") or not version or not pipe
                or group_peer(t, mid, app_id) != member):
            return
        uid = group_uid(peer, version, room)
        cid = uid + ":" + peer
        if cid in t["revoked"]:
            return
        # Reuse the existing room pointer across upgrades. Only pass the
        # message ID, never the target's conversation, credentials or text.
        anchor = None
        chat = t["chats"].get(cid)
        if chat and chat.get("group") and chat["uid"] == uid and chat["member"] == peer:
            rid = self.s.get(request_slot(chat))
            job = self.s.get(rid) if rid else None
            if (job and job.get("cid") == cid and job.get("via") == "飞书"
                    and group_origin(t, chat, job.get("origin"))
                    and rid == job.get("id") == "msg:" + key(cid, "飞书", job["origin"]["message"])):
                anchor = job["origin"]["message"]
        return peer, version, app_id, pipe, anchor

    def _mention(self, b, mid, part):
        # This protocol belongs only to a final reply to a human mention.
        # Neither literal @names, raw IDs, nor strings embedded in a quote
        # can select another room, a direct recipient or a second send.
        origin = b["origin"]
        if not origin.get("group"):
            return part
        header, newline, body = part["text"].partition("\n")
        match = re.fullmatch(r"(?:【群内点名】|\[Mention teammate\])[ \t]*([^\r\n]{1,128})\r?", header)
        if not match or not newline or not body.strip():
            return part
        name = match[1].strip()
        if (origin.get("botMention") or b.get("returnBatch") or b.get("privacyNotice")
                or b.get("control") or b.get("via") != "飞书" or not b.get("turn")):
            return dict(text=body)
        fallback = dict(text=tr("未能核实同群牛马，未发出 @ 通知。", "Could not verify the teammate in this group. No mention sent.")
                        + "\n\n" + body)
        with self.s.lock:
            binding = self._peer_binding(mid, origin["chat"], name)
        if not binding:
            return fallback
        peer, version, app_id, other, anchor = binding
        try:
            info = other.call("peerIdentity", timeout=10, chat=origin["chat"], appId=app_id)
        except (Unknown, Rejected, OSError):
            return fallback
        if (not isinstance(info, dict) or info.get("appId") != app_id or info.get("chat") != origin["chat"]
                or not isinstance(info.get("openId"), str)
                or not re.fullmatch(r"ou_[\w-]{1,128}", info["openId"])):
            return fallback
        with self.s.lock:
            live = self._peer_binding(mid, origin["chat"], name)
            if not live or live[:3] != (peer, version, app_id) or live[3] is not other:
                return fallback
        target = dict(name=name, appId=app_id, openId=info["openId"])
        if anchor:
            target["anchor"] = anchor
        return dict(text=body, peerTarget=target)

    @_comm_entry
    def send(self, b, text, paths):
        origin = b["origin"]
        results = []
        part_text = dict(text=text)
        if (text and not paths and not b.get("privacyNotice") and b.get("turn")
                and b.get("cid") == "owner:deputy" and origin.get("person") == "owner"
                and (b.get("plan") or {}).get("referral") in ("export-preview", "export-edit")):
            import deputy

            receipt = self.s.get(deputy.receipt_id(b, dict(id=b["turn"])))
            avatar = preview_avatar(receipt)
            if avatar and receipt.get("text") and text.endswith(receipt["text"]):
                part_text["referralAvatar"] = avatar
        for i, part in enumerate(
            ([part_text] if text else []) + [dict(file=str(f)) for f in paths]
        ):
            if not self.access(b):
                return "已停止", results
            target = self.destination(b)
            if not target:
                return "已停止", results
            mid, p = target
            if "text" in part and origin.get("group"):
                part = self._mention(b, mid, part)
                if self.destination(b) != (mid, p):
                    return "已停止", results
            try:
                r = p.call(
                    "send",
                    timeout=600,
                    to=origin["from"],
                    chat=origin["chat"],
                    message=origin["message"],
                    token=key(b["id"], "dialog-control", i)[:32] if b.get("control") else key(b["id"], i)[:32],
                    **media_check_fields(b),
                    **({"confirmedRevision": b["text"], "boundDirect": self.bound_dm(b)} if b.get("editedDM") else {}),
                    **({"at": origin["at"]} if "at" in origin else {}),
                    **part,
                )
            except Unknown:
                return "回执不明", results
            if r["state"] != "飞书已接受":
                reason = {
                    "mediaTooLarge": "发送的附件超过 30 MB",
                    "mediaDenied": "缺少附件上传权限",
                    "uploadFailed": "附件上传失败，请核对文件格式",
                }.get(r.get("reason"))
                if reason:
                    self.status.setdefault(mid, dict(state="已连接"))["mediaWarning"] = reason
                return r["state"], results
            if "file" in part:
                self.status.get(mid, {}).pop("mediaWarning", None)
            results.append(r["receipt"])
            self.s.put("receipt:" + key(b["id"], i), r)
        return "飞书已接受", results
