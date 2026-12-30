"""One opaque desktop, one temporary connection per verified owner conversation."""

from contextlib import contextmanager
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import uuid

import psutil
from websockets.sync.client import connect
from websockets.sync.server import serve
from websockets.protocol import State

LOCAL = "127.0.0.1"
QUIET = logging.Logger("owner-gateway.private", logging.CRITICAL + 1)
QUIET.addHandler(logging.NullHandler())
QUIET.propagate = False


def require(ok):
    if not ok:
        raise PermissionError("local connection outside reviewed scope")


def same_path(a, b):
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def pid_for_flow(local, remote):
    """Resolve the owner of the established reverse TCP tuple, not the listening port."""
    require(local[0] == remote[0] == LOCAL)
    rows = [
        r.pid
        for r in psutil.net_connections(kind="tcp4")
        if r.status == psutil.CONN_ESTABLISHED
        and tuple(r.laddr) == tuple(local)
        and tuple(r.raddr) == tuple(remote)
    ]
    require(len(rows) == 1 and rows[0] and rows[0] > 0)
    return rows[0]


class Identities:
    def __init__(self, desktop, server, worker_argv):
        self.main, self.cli, self.argv = Path(desktop), Path(server), list(map(str, worker_argv))
        require(
            len(self.argv) == 6
            and self.argv[1:5] == ["-I", "-B", "-X", "utf8"]
            and Path(self.argv[0]).is_absolute()
            and Path(self.argv[0]).name.lower() == "python.exe"
            and Path(self.argv[-1]).is_absolute()
            and Path(self.argv[-1]).name.lower() == "transport.py"
        )
        self.user = psutil.Process().username()
        self.desktop = self.backend = None
        self.started = threading.Event()

    def server(self, pid):
        p = self.backend
        return bool(p and p.pid == pid and p.poll() is None and same_path(psutil.Process(pid).exe(), self.cli))

    def original_desktop(self, pid):
        if not self.started.wait(3):
            return False
        root = self.desktop
        if not root or root.poll() is not None:
            return False
        p = psutil.Process(pid)
        for _ in range(20):
            if not p.is_running() or not same_path(p.exe(), self.main):
                return False
            if p.pid == root.pid:
                return root.poll() is None
            parent = p.parent()
            if not parent or parent.create_time() > p.create_time():
                return False
            p = parent
        return False

    def worker(self, pid):
        """The verified executable and command line, not a client frame, select the thread."""
        p = psutil.Process(pid)
        if not same_path(p.exe(), self.argv[0]) or p.username() != self.user:
            return None
        cmd = p.cmdline()
        if (
            len(cmd) == len(self.argv) + 2
            and same_path(cmd[0], self.argv[0])
            and cmd[1:5] == self.argv[1:5]
            and same_path(cmd[5], self.argv[5])
            and cmd[6] == "--thread"
            and _uuid(cmd[7])
            and p.is_running()
        ):
            return cmd[7]
        return None


class Access:
    """Two distinct ports. A desktop path is consumed by exactly one trusted handshake."""

    def __init__(self, verify, *, once):
        self.path = "/" + secrets.token_hex(32)
        self.verify = verify
        self.once = once
        self.lock = threading.Lock()
        self.used = False

    def check(self, conn, req):
        try:
            require("Origin" not in req.headers and hmac.compare_digest(req.path, self.path))
            local, remote = conn.local_address, conn.remote_address
            require(local[0] == LOCAL and remote[0] == LOCAL and req.headers["Host"] == f"{LOCAL}:{local[1]}")
            pid = pid_for_flow(remote, local)
            identity = self.verify(pid)
            require(identity)
            require(pid == pid_for_flow(remote, local))
            with self.lock:
                require(not (self.once and self.used))
                self.used = True
                conn.verified_identity = identity
        except Exception:
            return conn.respond(403, "Forbidden")
        return None


def _json(data):
    require(isinstance(data, str))

    def unique(items):
        d = dict(items)
        require(len(d) == len(items))
        return d

    obj = json.loads(data, object_pairs_hook=unique)
    require(type(obj) is dict)
    return obj


def _uuid(v):
    try:
        return isinstance(v, str) and str(uuid.UUID(v)) == v
    except ValueError:
        return False


def _native_path(value):
    require(isinstance(value, str))
    path = Path(value.removeprefix("\\\\?\\"))
    require(path.is_absolute() and ".." not in path.parts)
    return path


def _visualization(path, tid, home=None):
    # Desktop may add its own per-thread visualization folder on resume.
    # Allow relocation of the root only. Never follow a redirect inside it.
    root = (home or Path.home() / ".codex") / "visualizations"
    target = root.resolve(strict=True)
    require(path.is_relative_to(root) or path.is_relative_to(target))
    rel = path.relative_to(root if path.is_relative_to(root) else target)
    require(
        len(rel.parts) == 4
        and rel.name == tid
        and re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", rel.parent.as_posix())
        and path.is_dir()
        and path.resolve(strict=True) == target / rel
    )
    return {root / rel, target / rel}


class Worker:
    """Only this bound thread. No global requests, approvals or unverified writes."""

    READ = {
        "thread/read": {"threadId", "includeTurns"},
        "thread/turns/list": {"threadId", "limit", "cursor", "sortDirection", "itemsView"},
        "thread/queue/list": {"threadId", "limit", "cursor"},
    }
    CHANNELS = ("【飞书】", "【web】", "【协作】", "【自主推进】")
    FOLLOWUPS = ("【Codex补充】", "【协作补充】")

    def __init__(self, scope, *, home=None, provider="openai"):
        self.s = dict(scope)
        self.home = home
        self.standalone = self.s.get("standalone", False)
        require(type(self.standalone) is bool)
        # Set by the verified launcher. Never derive routing from a client frame
        # or from a field in a persisted chat record.
        require(provider == "openai" or (self.standalone and provider == "banzi_api"))
        self.provider = provider
        self.project = None if self.standalone else self.s["project"]
        self.local_policy_checked = not self.standalone
        self.local_policy_requested = False
        self.pending = {}
        self.seen = set()
        self.ready = self.open = self.checked = self.resumed = False
        self.starting = False
        self.active = None
        self.lock = threading.RLock()

    def _input(self, method, items):
        # Native builds attachments as text references after checking each
        # file. Never open a second local-file / URL / image loading route.
        require(type(items) is list and items)
        for row in items:
            require(
                type(row) is dict
                and set(row) == {"type", "text", "text_elements"}
                and row["type"] == "text"
                and row["text_elements"] == []
                and isinstance(row["text"], str)
            )
            text = row["text"]
            if self.s.get("kind") == "help":
                require(text.startswith(("【协作】", "【协作补充】")))
            if text.startswith(self.FOLLOWUPS):
                require(method == "turn/steer" and len(items) == 1 and text.partition("】")[2].strip())
            else:
                require(text.startswith(self.CHANNELS))

    def _verified_resume(self, r):
        cwd = _native_path(self.s["cwd"])
        roots = r.get("runtimeWorkspaceRoots")
        require(type(roots) is list and len(roots) in (1, 2) and _native_path(roots[0]) == cwd)
        allowed = {cwd}
        if len(roots) == 2:
            # Native also checks the persisted policy and session before any turn.
            allowed.update(_visualization(_native_path(roots[1]), self.s["thread"], self.home))
        policy = r.get("sandbox") or {}
        require(
            (r.get("activePermissionProfile") or {}).get("id") == ":workspace"
            and r.get("approvalPolicy") == "on-request"
            and r.get("approvalsReviewer") == "auto_review"
            and _native_path(r.get("cwd")) == cwd
            and policy.get("type") == "workspaceWrite"
            and policy.get("networkAccess") is False
            and type(policy.get("writableRoots", [])) is list
            and all(_native_path(root) in allowed for root in policy.get("writableRoots", []))
        )

    def client(self, raw):
        with self.lock:
            obj = _json(raw)
            method = obj.get("method")
            p = obj.get("params", {})
            require(
                set(obj) <= {"jsonrpc", "id", "method", "params"}
                and type(p) is dict
                and obj.get("jsonrpc", "2.0") == "2.0"
            )
            # No worker may answer a server request or authorize desktop work.
            require(isinstance(method, str))
            if method == "initialized":
                require(self.ready and not self.open and not p and "id" not in obj)
                self.open = True
                return raw
            rid = obj.get("id")
            require(
                isinstance(rid, str)
                and re.fullmatch(r"[a-f0-9]{32}", rid)
                and rid not in self.pending
                and len(self.pending) < 128
            )
            if method == "initialize":
                require(not self.ready and not self.pending and set(p) == {"clientInfo", "capabilities"})
                ci = p["clientInfo"]
                caps = p["capabilities"]
                expected = "banzi_community" if self.standalone else "banzi"
                require(
                    set(ci) == {"name", "version"}
                    and ci["name"] == expected
                    and re.fullmatch(r"0\.2\.0-alpha\.[0-9]+", ci["version"])
                )
                # Only the desktop owns server-initiated requests.
                require(
                    type(caps) is dict and set(caps) == {"experimentalApi"} and caps["experimentalApi"] is True
                )
            elif method == "config/read":
                # Standalone's existing sign-in policy requires a hook check
                # even before the first metadata read. No layers or user paths.
                require(
                    self.standalone
                    and self.open
                    and not self.local_policy_requested
                    and not self.pending
                    and set(p) == {"includeLayers"}
                    and p["includeLayers"] is False
                )
                self.local_policy_requested = True
            else:
                require(self.open and self.local_policy_checked and p.get("threadId") == self.s["thread"])
                if method in self.READ:
                    require(set(p) <= self.READ[method])
                    if method == "thread/read":
                        require(type(p.get("includeTurns", False)) is bool)
                    else:
                        require(
                            self.checked
                            and type(p.get("limit")) is int
                            and p["limit"] > 0
                            and (p.get("cursor") is None or isinstance(p["cursor"], str))
                            and p.get("itemsView", "full") in ("full", "notLoaded")
                            and p.get("sortDirection", "desc") in ("asc", "desc")
                        )
                elif method == "thread/resume":
                    require(self.checked and not self.resumed and not self.pending)
                    require(
                        set(p)
                        <= {
                            "threadId",
                            "excludeTurns",
                            "cwd",
                            "model",
                            "config",
                            "approvalPolicy",
                            "approvalsReviewer",
                            "permissions",
                            "runtimeWorkspaceRoots",
                        }
                    )
                    cfg = p.get("config")
                    require(type(cfg) is dict)
                    allowed = {"model_reasoning_effort"}
                    if self.standalone:
                        # The provider is chosen before the connection opens.
                        # No client-provided URLs, keys or provider definitions.
                        require(
                            cfg.get("features.hooks") is False
                            and cfg.get("notify") == []
                            and cfg.get("model_provider") == self.provider
                        )
                        allowed.update(("features.hooks", "notify", "model_provider"))
                    require(
                        p["excludeTurns"] is True
                        and p["cwd"] == self.s["cwd"]
                        and p["runtimeWorkspaceRoots"] == [self.s["cwd"]]
                        and p["approvalPolicy"] == "on-request"
                        and p["approvalsReviewer"] == "auto_review"
                        and p["permissions"] == ":workspace"
                        and isinstance(p.get("model"), str)
                        and set(cfg) <= allowed
                        and isinstance(cfg.get("model_reasoning_effort", ""), str)
                    )
                elif method in ("turn/start", "turn/steer"):
                    require(self.resumed and not self.starting and _uuid(p.get("clientUserMessageId")))
                    mid = p["clientUserMessageId"]
                    require(mid not in self.seen)
                    self._input(method, p.get("input"))
                    keys = {"threadId", "input", "clientUserMessageId"}
                    if method == "turn/start":
                        require(
                            not self.active
                            and set(p) <= keys | {"model", "effort"}
                            and all(isinstance(p.get(k, ""), str) for k in ("model", "effort"))
                        )
                        self.starting = True
                    else:
                        require(
                            self.active
                            and set(p) == keys | {"expectedTurnId"}
                            and p["expectedTurnId"] == self.active
                        )
                    self.seen.add(mid)
                else:
                    raise PermissionError("out of scope")
            self.pending[rid] = (method, p.get("clientUserMessageId"), p.get("expectedTurnId"))
            return raw

    def server(self, raw):
        with self.lock:
            obj = _json(raw)
            if "method" in obj:
                # The desktop owns all server requests. A worker is never allowed
                # to consume an approval, question, MCP request or a competing reply.
                if "id" in obj:
                    return None
                p = obj.get("params")
                if not self.checked or type(p) is not dict or p.get("threadId") != self.s["thread"]:
                    return None
                name = obj["method"]
                if name not in (
                    "turn/started",
                    "turn/completed",
                    "item/started",
                    "item/completed",
                    "item/agentMessage/delta",
                    "item/reasoning/summaryTextDelta",
                    "item/commandExecution/outputDelta",
                    "error",
                    "thread/status/changed",
                    "item/autoApprovalReview/completed",
                ):
                    return None
                if name in ("turn/started", "turn/completed"):
                    tid = p["turn"]["id"]
                    if name == "turn/started":
                        self.active = tid
                    elif self.active == tid:
                        self.active = None
                return raw
            pending = self.pending.pop(obj.get("id"), None)
            require(pending)
            method, mid, expected = pending
            if method == "turn/start":
                self.starting = False
            if "error" in obj:
                # Keep code and classification. Don't pass server paths/other IDs through.
                err = obj["error"]
                code = err.get("code")
                require(type(code) is int)
                msg = str(err.get("message", "")).lower()
                reason = next(
                    (
                        s
                        for s in (
                            "already has an active writer",
                            "active writer",
                            "turn is active",
                            "turn in progress",
                            "already active",
                            "no active turn",
                            "expected turn",
                            "turn id mismatch",
                            "turn has already completed",
                            "not steerable",
                            "not currently running",
                            "busy",
                        )
                        if s in msg
                    ),
                    "request rejected",
                )
                return json.dumps({"id": obj["id"], "error": {"code": code, "message": reason}})
            r = obj["result"]
            require(isinstance(r, dict) and r.get("threadId", self.s["thread"]) == self.s["thread"])
            if method == "initialize":
                self.ready = True
                return json.dumps({"id": obj["id"], "result": {}})
            if method == "config/read":
                # Return only these booleans, never the server configuration.
                cfg = r.get("config")
                require(type(cfg) is dict)
                if cfg.get("model_provider") is not None:
                    require(cfg["model_provider"] == self.provider)
                features = cfg.get("features")
                require(features is None or type(features) is dict)
                hooks = bool((features or {}).get("hooks"))
                notify = bool(cfg.get("notify"))
                self.local_policy_checked = not (hooks or notify)
                view = {"features": {"hooks": hooks}, "notify": notify}
                return json.dumps({"id": obj["id"], "result": {"config": view}})
            if method in ("thread/read", "thread/resume"):
                t = r["thread"]
                require(
                    t["id"] == self.s["thread"]
                    and _native_path(t.get("cwd")) == _native_path(self.s["cwd"])
                    and t.get("forkedFromId") in (None, self.s.get("forkedFromId"))
                    and not t.get("parentThreadId")
                    and not t.get("attachedToThreadId")
                    and not t.get("archived")
                    and not t.get("ephemeral")
                    and t.get("canAcceptDirectInput") is not False
                )
                project = t.get("projectId")
                if self.standalone and not self.checked:
                    # Banzi's local grouping hash is not a Codex project.
                    # Pin the server value (including no project) on the first
                    # verified read, before allowing resume or any turn.
                    require(
                        method == "thread/read"
                        and (
                            project is None
                            or (isinstance(project, str) and project.strip() and project != self.s["project"])
                        )
                    )
                    self.project = project
                require(project == self.project)
                self.checked = True
                if method == "thread/resume":
                    self._verified_resume(r)
                    self.resumed = True
                if t.get("turns"):
                    latest = t["turns"][-1]
                    if latest.get("status") == "inProgress":
                        self.active = latest["id"]
                    elif (t.get("status") or {}).get("type") != "active":
                        self.active = None
            if method in ("turn/start", "turn/steer"):
                require(r.get("clientUserMessageId", mid) == mid)
            if method == "turn/steer":
                require(r.get("turnId") == expected)
            if method == "turn/start":
                turn = r["turn"]
                require(
                    turn.get("threadId", self.s["thread"]) == self.s["thread"]
                    and turn.get("clientUserMessageId", mid) == mid
                    and isinstance(turn.get("id"), str)
                    and turn["id"].strip()
                )
                self.active = turn["id"]
            return raw


def relay(front, back, worker=None, *, check=None, on_loss=None):
    # Exactly one upstream connection per downstream. Desktop frames remain opaque.
    def pump(reader, writer, transform):
        try:
            for frame in reader:
                output = frame if transform is None else transform(frame)
                if output is not None:
                    if check and reader is front:
                        check()
                    writer.send(output)
        except Exception:
            pass
        finally:
            if on_loss:
                on_loss()
            try:
                reader.close()
            finally:
                writer.close()

    other = threading.Thread(target=pump, args=(back, front, worker.server if worker else None), daemon=True)
    other.start()
    pump(front, back, worker.client if worker else None)
    other.join()


class WorkerGate:
    """Exclusive within one thread, concurrent across threads. Draining is terminal."""

    def __init__(self):
        self.condition = threading.Condition()
        self.active = set()
        self.draining = False

    def available(self, tid):
        with self.condition:
            return not self.draining and tid not in self.active

    @contextmanager
    def hold(self, tid):
        with self.condition:
            require(not self.draining and tid not in self.active)
            self.active.add(tid)
        try:
            yield
        finally:
            with self.condition:
                self.active.remove(tid)
                self.condition.notify_all()

    def __enter__(self):
        with self.condition:
            self.draining = True
            self.condition.wait_for(lambda: not self.active)
            return self

    def __exit__(self, *exc):
        pass


class Gateway:
    def __init__(self, port, ids, token, scope, sandbox_ok):
        self.port = port
        self.ids = ids
        self.token = token
        self.scope = scope
        self.provider = getattr(scope, "provider", "openai")
        require(self.provider == "openai" or (self.provider == "banzi_api" and scope.standalone is True))
        self.sandbox_ok = sandbox_ok
        self.desktop_up = threading.Event()
        self.bound = threading.Event()
        self.retiring = threading.Event()
        self.worker_gate = WorkerGate()
        self.desktop_peers = ()
        self.urls = {}
        self.stops = []

    def _desktop_lost(self):
        self.retiring.set()
        self.desktop_up.clear()

    def _online(self):
        peers = self.desktop_peers
        require(
            self.desktop_up.is_set()
            and self.ids.desktop is not None
            and self.ids.desktop.poll() is None
            and len(peers) == 2
            and all(peer.state is State.OPEN for peer in peers)
            and not self.retiring.is_set()
        )

    def _binding(self, tid):
        # The launcher resolves only the current owner bindings. Never accept
        # a workspace, project or member supplied by the connecting client.
        require(_uuid(tid))
        self._online()
        s = dict(self.scope(tid))
        require(
            s.get("thread") == tid
            and all(isinstance(s.get(k), str) and s[k].strip() for k in ("cwd", "member", "project"))
            and Path(s["cwd"]).name == s["member"]
            and s.get("uid", "owner") == "owner"
            and s.get("cid", "owner:" + s["member"]) == "owner:" + s["member"]
            and not s.get("group")
            and (s.get("forkedFromId") is None or (_uuid(s["forkedFromId"]) and s["forkedFromId"] != tid))
        )
        require(self.sandbox_ok())
        self._online()
        return s

    def _worker_peer(self, pid):
        tid = self.ids.worker(pid)
        require(_uuid(tid) and self.worker_gate.available(tid))
        return self._binding(tid)

    def upstream(self):
        with socket.create_connection((LOCAL, self.port), timeout=3) as s:
            require(self.ids.server(pid_for_flow(s.getpeername(), s.getsockname())))
            # websockets 15 leaves a supplied socket's timeout intact. A duplicate
            # inherits it, so the receiver used to fail after 3 s of normal silence.
            # Keep bounded connect/handshake and WebSocket ping/pong deadlines.
            s.settimeout(None)
            return connect(
                f"ws://{LOCAL}:{self.port}",
                sock=s.dup(),
                proxy=None,
                compression=None,
                additional_headers={"Authorization": "Bearer " + self.token},
                open_timeout=3,
                close_timeout=1,
                max_size=None,
                logger=QUIET,
            )

    def link(self, sock, desktop):
        try:
            if desktop:
                require(not self.retiring.is_set() and self.sandbox_ok())
                with self.upstream() as peer:
                    self.desktop_peers = (sock, peer)
                    self.desktop_up.set()
                    self.bound.set()
                    relay(sock, peer, on_loss=self._desktop_lost)
            else:
                pinned = sock.verified_identity
                tid = pinned["thread"]

                def check():
                    require(self._binding(tid) == pinned)

                with self.worker_gate.hold(tid):
                    check()
                    with self.upstream() as peer:
                        worker = Worker(pinned, home=getattr(self.scope, "home", None), provider=self.provider)
                        relay(sock, peer, worker, check=check)
        except Exception:
            pass
        finally:
            if desktop:
                self._desktop_lost()
                self.desktop_peers = ()

    def start(self, desktop):
        require(desktop not in self.urls and not self.retiring.is_set())
        access = Access(self.ids.original_desktop if desktop else self._worker_peer, once=desktop)
        server = serve(
            lambda s: self.link(s, desktop),
            LOCAL,
            0,
            process_request=access.check,
            compression=None,
            max_size=None if desktop else 2 * 1024 * 1024,
            close_timeout=1,
            logger=QUIET,
        )
        self.stops.append(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.urls[desktop] = f"ws://{LOCAL}:{server.socket.getsockname()[1]}{access.path}"
        return self.urls[desktop]

    def stop_listening(self):
        self.retiring.set()
        for stop in reversed(self.stops):
            stop()
