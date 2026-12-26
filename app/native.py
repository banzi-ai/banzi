"""Codex app-server. Shared reads, one short-lived writer per active thread."""

import hashlib
import json
import os
import re
import subprocess
import threading
import tomllib
import uuid
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from queue import Empty, Queue

import codex_runtime
import settings
from settings import VERSION, tr


class Rejected(Exception):
    pass


class Unknown(Exception):
    pass


class Busy(Rejected):
    pass


class OtherWriter(Busy):
    pass


class GuidePending(Rejected):
    # The helper's stdout may contain an unexpected error or input data.
    # Persist only known, non-sensitive diagnostic codes.
    reasons = frozenset(
        "invalid no-document no-button control-mismatch preview-mismatch sibling-mismatch order-mismatch disabled ambiguous row-changed automation-error".split()
    )

    def __init__(self, code):
        super().__init__(code if code in self.reasons else "desktop-error")


def preview_conflict(text, other):
    # The accessibility label may contain just 79 text elements plus an
    # ellipsis. A code-point prefix is conservative for emoji clusters.
    def folded(v):
        return " ".join(v.split())

    a, b = folded(text), folded(other)
    return (
        a == b
        or (len(text) > 80 and b.startswith(folded(text[:79])))
        or (len(other) > 80 and a.startswith(folded(other[:79])))
    )


def guest_diagnostic(message):
    """Translate known setup failures without forwarding raw logs or paths."""
    text = str(message).lower()
    if any(s in text for s in ("mxc launcher", "createprocesssecurityenvironment")):
        return tr(
            "Windows 无法启动 Codex 隔离环境。请在支持 Codex 沙箱的系统中重新验证班友会话。",
            "Windows could not start the Codex sandbox. Retry teammate verification on a supported host.",
        )
    if "default_permissions" in text or "saved permission profile" in text:
        return tr(
            "班友权限配置未加载。请重启社区版重新核验，保留原会话。",
            "The teammate permission profile did not load. Restart Banzi Community to recheck the same chat.",
        )


def codex_executable():
    """Choose a complete runtime each time a process starts."""
    try:
        return codex_runtime.resolve_codex()
    except codex_runtime.RuntimeUnavailable as exc:
        raise Rejected(
            tr(
                "Codex 或其工具组件不可用。请等待更新完成或检查本机安装。",
                "Codex or its tools are missing. Wait for the update to finish or check the installation.",
            )
        ) from exc


def session_member(m):
    """A custom endpoint can pin one model without rewriting existing profiles."""
    if not settings.desktop():
        from provider_config import active

        provider = active()
        if provider and provider.model and provider.custom:
            return dict(m, model=provider.model, effort=provider.effort)
    return m


def _model_args(m):
    m = session_member(m)
    args = {"model": m["model"]}
    if m["effort"]:
        args["effort"] = m["effort"]
    return args


def thread_permissions(c, guest):
    # Automatic review is not an instruction to approve. Shared workspaces
    # must not be able to elevate out of the verified per-user sandbox.
    policy = "on-request"
    if guest:
        policy = {
            "granular": dict(
                sandbox_approval=False,
                rules=True,
                skill_approval=False,
                request_permissions=False,
                mcp_elicitations=False,
            )
        }
    return dict(
        approvalPolicy=policy,
        approvalsReviewer="auto_review",
        permissions=c["verifiedProfile"] if guest else ":workspace",
        runtimeWorkspaceRoots=[c["cwd"]],
    )


def key(*v):
    return hashlib.sha256(json.dumps(v, ensure_ascii=False).encode()).hexdigest()


def stable_permission(profile):
    # Each Windows Codex process injects its own read-only executable shim.
    # Compare its exact parent and access, ignoring just the random suffix.
    entries = profile.get("file_system", {}).get("entries", [])
    for entry in entries:
        p = entry.get("path", {})
        if entry.get("access") != "read" or p.get("type") != "path":
            continue
        path = Path(p["path"].removeprefix("\\\\?\\"))
        if path.parent == Path.home() / ".codex/tmp/arg0-windows" and re.fullmatch(
            r"codex-arg0[a-zA-Z0-9_-]{6}", path.name
        ):
            p["path"] = str(path.with_name("codex-arg0-<per-process>"))
    return profile


def _codex_child(path, directory):
    """Allow a relocated Codex directory, never a redirect inside it."""
    root = Path.home() / ".codex" / directory
    target = root.resolve(strict=True)
    if not path.is_absolute() or not target.is_dir():
        raise ValueError("Invalid Codex directory")
    rel = path.relative_to(root if path.is_relative_to(root) else target)
    if not rel.parts or ".." in rel.parts or path.resolve() != target / rel:
        raise ValueError("Invalid Codex path")
    return target / rel, rel


def matches_guest_policy(c, meta, expected):
    """Check an older thread against its managed isolation profile, not its title."""
    try:
        cwd = Path(c["cwd"])
        profile = c["verifiedProfile"]
        permission = meta["permission_profile"]
        fs = permission["file_system"]
        if (
            expected["name"] != profile
            or expected["cwd"] != str(cwd)
            or profile != "banzi_" + key(str(cwd))[:16]
            or permission["network"] != "restricted"
            or fs["type"] != "restricted"
        ):
            return False
        roots = [Path(p.removeprefix("\\\\?\\")) for p in meta["runtime_workspace_roots"]]
        if len(roots) not in (1, 2) or roots.count(cwd) != 1:
            return False
        for path in roots:
            if path == cwd:
                if not path.is_absolute() or path.resolve() != path:
                    return False
                continue
            _, rel = _codex_child(path, "visualizations")
            if (len(rel.parts) != 4 or rel.name != c["thread"]
                    or not re.fullmatch(r"\d{4}/\d{2}/\d{2}", rel.parent.as_posix())):
                return False
        compiled = tomllib.loads(expected["args"][3])["permissions"][profile]["filesystem"]
        wanted = {k: "deny" if v == "none" else v for k, v in compiled.items()}
        if (wanted.get(str(cwd)) != "write" or wanted.get(str(cwd/".codex")) != "deny"
                or wanted.get(str(cwd/".agents")) != "read"
                or wanted.get(str(cwd/"AGENTS.md")) != "read" or wanted.get(":minimal") != "read"
                or [k for k,v in wanted.items() if v == "write"] != [str(cwd)]):
            return False
        actual = {}
        shim = False
        for row in fs["entries"]:
            ref, access = row["path"], row["access"]
            if ref == {"type":"special", "value":{"kind":"minimal"}}:
                name = ":minimal"
            elif ref.get("type") == "path":
                path = Path(ref["path"].removeprefix("\\\\?\\"))
                if not path.is_absolute() or path.resolve() != path:
                    return False
                if (access == "read" and path.parent == Path.home()/".codex/tmp/arg0-windows"
                        and re.fullmatch(r"codex-arg0[a-zA-Z0-9_-]{6}", path.name)):
                    if shim:
                        return False
                    shim = True
                    continue
                name = str(path)
            else:
                return False
            if name in actual:
                return False
            actual[name] = access
        return actual == wanted
    except (KeyError, TypeError, ValueError, IndexError, OSError, AttributeError, RuntimeError):
        return False


def latest_desktop_settings(path):
    """Find the last policy event, skipping large inline images in the rollout."""
    marker = b'"thread_settings_applied"'
    with path.open("rb") as f:
        end = f.seek(0, 2)
        while end:
            start = max(0, end - 512 * 1024)
            f.seek(start)
            # Look ahead far enough for a marker split across two blocks.
            block = f.read(end - start + len(marker) - 1)
            pos = block.rfind(marker)
            while pos >= 0:
                offset = start + pos
                # Only a record header can identify a settings event. Never
                # parse a window starting in the middle of a JSONL record.
                left = max(0, offset - 210)
                f.seek(left)
                sep = f.read(offset - left).rfind(b"\n")
                if sep >= 0 or left == 0:
                    f.seek(left + sep + 1)
                    item = json.loads(f.readline())
                    candidate = item.get("payload")
                    if (item.get("type") == "event_msg" and isinstance(candidate, dict)
                            and candidate.get("type") == "thread_settings_applied"):
                        return candidate["thread_settings"]
                pos = block.rfind(marker, 0, pos)
            end = start
    return None


def desktop_owner_policy(c, thread, m):
    """Only the original owner's saved workspace may take a desktop handoff."""
    try:
        if (not settings.desktop() or c["uid"] != "owner"
                or c["cid"] != "owner:" + m["id"] or m["id"] != c["member"]
                or thread["id"] != c["thread"] or thread["projectId"] != c["project"]
                or not same(thread["cwd"], c["cwd"]) or thread.get("canAcceptDirectInput") is False):
            return False
        path, _ = _codex_child(Path(thread["path"].removeprefix("\\\\?\\")), "sessions")
        if not path.name.endswith(c["thread"] + ".jsonl") or not path.is_file():
            return False
        saved = latest_desktop_settings(path)
        expected = thread_permissions(c, False)
        policy = saved["permission_profile"]
        fs = policy["file_system"]
        if (saved["active_permission_profile"]["id"] != expected["permissions"]
                or saved["approval_policy"] != expected["approvalPolicy"]
                or saved["approvals_reviewer"] != expected["approvalsReviewer"]
                or not same(saved["cwd"], c["cwd"]) or saved["model"] != m["model"]
                or (m.get("effort") and saved["reasoning_effort"] != m["effort"])
                or policy["network"] != "restricted" or fs["type"] != "restricted"):
            return False
        cwd = Path(c["cwd"])
        roots = [Path(p.removeprefix("\\\\?\\")) for p in saved["runtime_workspace_roots"]]
        if roots.count(cwd) != 1 or len(roots) not in (1, 2):
            return False
        for root in roots:
            if root != cwd:
                _, rel = _codex_child(root, "visualizations")
                if (len(rel.parts) != 4 or rel.name != c["thread"]
                        or not re.fullmatch(r"\d{4}/\d{2}/\d{2}", rel.parent.as_posix())):
                    return False
        writable = set()
        for row in fs["entries"]:
            if row["access"] in ("read", "deny"):
                continue
            ref = row["path"]
            if row["access"] != "write":
                return False
            if ref["type"] == "path":
                writable.add(Path(ref["path"].removeprefix("\\\\?\\")))
            elif ref not in ({"type":"special","value":{"kind":"slash_tmp"}},
                             {"type":"special","value":{"kind":"tmpdir"}}):
                return False
        return writable == set(roots)
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RuntimeError):
        return False


def desktop_proof(c, t, expected=None):
    if not settings.desktop():
        return None
    # An independent reader cannot ask the desktop writer for its live policy.
    # Pin the verified saved settings, never infer permissions from a chat name.
    try:
        if (
            t["id"] != c["thread"]
            or c["uid"] == "owner"
            or c["cid"] != c["uid"] + ":" + c["member"]
            or not same(t["cwd"], c["cwd"])
            or t.get("projectId") != c["project"]
        ):
            return
        path, _ = _codex_child(Path(t["path"].removeprefix("\\\\?\\")), "sessions")
        if not path.is_file() or not path.name.endswith(c["thread"] + ".jsonl"):
            return
        meta = latest_desktop_settings(path)
        if not meta:
            return
        permission = meta["permission_profile"]
        if (
            meta["active_permission_profile"]["id"] != c["verifiedProfile"]
            or meta["approval_policy"] != thread_permissions(c, True)["approvalPolicy"]
            or meta["approvals_reviewer"] != "auto_review"
            or not same(meta["cwd"], c["cwd"])
            or permission["network"] != "restricted"
            or (expected is not None and not matches_guest_policy(c, meta, expected))
        ):
            return
        return key(
            c["cid"],
            c["thread"],
            c["verifiedProfile"],
            stable_permission(permission),
            meta["runtime_workspace_roots"],
        )
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RuntimeError):
        return


def same(a, b):
    return Path(str(a).removeprefix("\\\\?\\")).resolve() == Path(b).resolve()


def in_progress(turn):
    # A reader in another process projects a running Desktop turn as an
    # interruption with no completion timestamp until its writer commits.
    return turn["status"] == "inProgress" or (
        turn["status"] == "interrupted"
        and "completedAt" in turn
        and turn["completedAt"] is None
        and not turn.get("error")
    )


def find_turn(turns, b):
    if b.get("turn"):
        return next((q for q in turns if q["id"] == b["turn"]), None)
    client = b.get("client")
    if not client:
        return None
    return next(
        (
            q
            for q in reversed(turns)
            if any(
                i["type"] == "userMessage"
                and (i.get("clientId") or i.get("id")) == client
                for i in q["items"]
            )
        ),
        None,
    )


class _Connection:
    def __init__(self, root, guest=False, profile=None):
        self.root = Path(root)
        self.guest = guest
        self.profile = profile
        self.lock = threading.RLock()
        self.start_lock = threading.RLock()
        self.shared_reader = False
        self._history = threading.local()
        self.executable = None
        self.wait = {}
        self._watch_waiter = None
        self.proc = None
        self.closing = None
        self.resumed = None
        self.wake = threading.Event()
        self.turn = None
        self.pending_client = None
        self.started = None
        self.completed = None
        self.collaboration = None
        self.steer_clients = set()

    def _home(self):
        # Never let a missing launcher configuration fall back to ~/.codex.
        base = (
            self.root.parents[2]
            if self.guest and len(self.root.parents) >= 3
            else self.root
        )
        home = base / ".codex-community"
        configured = os.environ.get("CODEX_HOME")
        if (
            not configured
            or Path(configured) != home
            or home.resolve() != home
            or home.is_symlink()
            or not home.is_dir()
            or home == Path.home() / ".codex"
        ):
            raise Rejected(
                tr(
                    "请先启动社区版独立 Codex 环境。",
                    "Start Banzi with its dedicated CODEX_HOME.",
                )
            )
        return home

    def _notice(self, p, o):
        method = o.get("method")
        if method == "thread/status/changed":
            # Idle is a reason to check, never proof that our turn ended.
            params = o.get("params")
            if isinstance(params, dict) and isinstance(params.get("status"), dict):
                with self.lock:
                    if (self.proc is p and self.resumed
                            and self.resumed == params.get("threadId")
                            and params["status"].get("type") in ("idle", "systemError", "notLoaded")):
                        self.wake.set()
            return
        if method not in ("turn/started", "turn/completed"):
            return
        params = o.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("turn"), dict):
            return
        item = params["turn"]
        if (method == "turn/completed" and "status" in item
                and (item["status"] not in ("completed", "failed", "interrupted")
                     or in_progress(item))):
            return
        turn = item.get("id")
        with self.lock:
            if not (
                self.proc is p
                and self.resumed
                and self.resumed == params.get("threadId")
                and isinstance(turn, str)
                and turn
            ):
                return
            if method == "turn/started":
                self.started, self.completed = turn, None
            elif self.started in (None, turn):
                self.completed = turn
                # A read holding the per-thread gate can delay desktop handoff.
                # Wake only that read, never a submission, steer or send receipt.
                if self._watch_waiter is not None and self.confirmed(self.resumed):
                    self._watch_waiter.put(None)
                self.wake.set()

    def confirmed(self, tid):
        # The per-thread gate serializes local sends. An older turn's notice
        # must never retire the writer for a later (possibly unacknowledged) send.
        with self.lock:
            turn = self.turn or (self.started if self.pending_client else None)
            return bool(
                turn
                and self.resumed == tid
                and self.started in (None, turn)
                and self.completed == turn
            )

    def _read(self, p):
        try:
            for line in p.stdout:
                o = json.loads(line)
                if "id" not in o:
                    self._notice(p, o)
                    continue
                if "method" in o:
                    # Never grant a tool approval from a web session.
                    self._write(
                        p,
                        dict(
                            id=o["id"],
                            error=dict(
                                code=-32601,
                                message="Requires interactive Codex approval",
                            ),
                        ),
                    )
                    continue
                q = self.wait.get(o["id"])
                if q:
                    q.put(o)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, Unknown):
            # Do not log malformed protocol lines. They may contain user data.
            pass
        finally:
            try:
                p.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                p.stdout.close()
            except (OSError, ValueError):
                pass
            finished = False
            with self.lock:
                if self.proc is p:
                    finished = (
                        self.closing is not p
                        and self.resumed
                        and self.confirmed(self.resumed)
                    )
                    self.proc = None
                    self.resumed = None
                    self.wake.set()
                    for q in list(self.wait.values()):
                        q.put(None)
            # EOF can arrive before the OS releases the writer. Reap this
            # exact child, never a replacement or an unconfirmed running turn.
            if p.poll() is None:
                if finished:
                    self._wait_closed(p)
                else:
                    p.wait()

    def _write(self, p, o):
        with self.lock:
            try:
                p.stdin.write((json.dumps(o, ensure_ascii=False) + "\n").encode())
                p.stdin.flush()
            except (OSError, ValueError, AttributeError):
                raise Unknown(tr("Codex 连接中断", "Codex connection interrupted."))

    def start(self):
        # Reader EOF must be able to wake initialize if the CLI fails to start.
        with self.start_lock:
            running = self.proc and self.proc.poll() is None
            if running and (
                not self.shared_reader
                or self.wait
                or self.resumed
                or self.turn
                or not self.executable
                or not codex_runtime.is_outdated(self.executable)
            ):
                return
            desktop = settings.desktop()
            home = None if desktop else self._home()
            exe = codex_executable()
            if running:
                self.close()
            self.resumed = None
            self.started = None
            self.completed = None
            args = [exe, "app-server", "--listen", "stdio://"]
            local = None
            if not desktop:
                from provider_config import active, local_home, scoped_servers

                local = local_home(home)
            if self.guest:
                from isolation import inline, runtime

                if not self.profile:
                    raise Rejected(tr("工作环境尚未核验", "Unverified workspace."))
                # A desktop profile is already installed and verified in the
                # guest's project. In standalone mode supply the whole table.
                if desktop:
                    overrides = self.profile["args"]
                    tools = self.profile.get("desktopTools", {})
                else:
                    from extensions import combined_servers

                    overrides, tools = runtime(self.profile, self.root)
                    tools = scoped_servers(combined_servers(tools, self.profile.get("desktopTools", {})))
                args = [
                    exe,
                    *overrides,
                    "app-server",
                    "--listen",
                    "stdio://",
                    "-c",
                    "mcp_servers=" + inline(tools),
                    "-c",
                    'web_search="disabled"',
                    "-c",
                    "features.memories=false",
                    "-c",
                    "features.apps=false",
                    "-c",
                    "features.multi_agent=false" if desktop else "agents.enabled=false",
                    *([] if desktop else ["-c", "features.multi_agent_v2=false"]),
                    "-c",
                    "features.plugins=false",
                ]
            if desktop:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().startswith(("STUDIO_", "BANZI_", "CODEX_THREAD"))
                }
            else:
                # Only the Codex child uses the selected session. Keep the
                # installation, conversation roots and permission checks intact.
                if local is None:
                    args.extend(["-c", 'cli_auth_credentials_store="file"'])
                else:
                    args.extend(["-c", 'model_provider="openai"', "-c", "features.hooks=false",
                                 "-c", "notify=[]"])
                    if self.guest:
                        args.extend(["-c", "features.skip_host_skill_discovery=true"])
                    else:
                        from isolation import inline

                        tools = scoped_servers({})
                        args.extend(["-c", "mcp_servers=" + inline(tools)])
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().startswith(("BANZI_", "CODEX_", "OPENAI_"))
                }
                if self.guest:
                    keep = {
                        "ALLUSERSPROFILE",
                        "APPDATA",
                        "COMSPEC",
                        "HOMEDRIVE",
                        "HOMEPATH",
                        "LANG",
                        "LC_ALL",
                        "LOCALAPPDATA",
                        "PATH",
                        "PATHEXT",
                        "PROGRAMDATA",
                        "PROGRAMFILES",
                        "PROGRAMFILES(X86)",
                        "PROGRAMW6432",
                        "SYSTEMDRIVE",
                        "SYSTEMROOT",
                        "TEMP",
                        "TMP",
                        "TMPDIR",
                        "USER",
                        "USERNAME",
                        "USERPROFILE",
                        "HOME",
                        "WINDIR",
                        "XDG_RUNTIME_DIR",
                    }
                    env = {k: v for k, v in env.items() if k.upper() in keep}
                env["CODEX_HOME"] = str(local or home)
                if provider := active():
                    provider.apply(args, env)

            # An update can finish between discovery and CreateProcess. Only
            # retry a missing binary before a process or RPC has been created.
            def spawn():
                return subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=self.root,
                    env=codex_runtime.child_environment(exe, env),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

            try:
                p = spawn()
            except FileNotFoundError:
                updated = codex_executable()
                if updated == exe:
                    raise
                args[0] = exe = updated
                p = spawn()
            self.proc = p
            self.executable = exe
            threading.Thread(target=self._read, args=(p,), daemon=True).start()
            try:
                self.call(
                    "initialize",
                    clientInfo=dict(
                        name="banzi" if desktop else "banzi_community", version=VERSION
                    ),
                    capabilities=dict(experimentalApi=True),
                )
                self._write(p, dict(method="initialized", params={}))
                if local:
                    # Reject extra active tools from layered configuration before
                    # creating or resuming any conversation.
                    cfg = self.call("config/read", includeLayers=False)["config"]
                    enabled = {
                        name for name, spec in (cfg.get("mcp_servers") or {}).items()
                        if spec.get("enabled", True)
                    }
                    allowed = {name for name, spec in tools.items() if spec.get("enabled", True)}
                    if enabled != allowed or (cfg.get("features") or {}).get("hooks") or cfg.get("notify"):
                        raise Rejected(tr(
                            "无法隔离本机 Codex 工具配置。", "Could not isolate local Codex tools."
                        ))
            except Exception:
                self.close()
                raise

    @staticmethod
    def _wait_closed(p):
        try:
            p.wait(4)
        except subprocess.TimeoutExpired:
            if p.poll() is None:
                p.terminate()
            p.wait(4)

    def close(self):
        with self.lock:
            p = self.proc
            self.closing = p
        if p and p.poll() is None:
            try:
                p.stdin.close()
            except (OSError, ValueError):
                pass
            self._wait_closed(p)
        self.wake.set()

    @contextmanager
    def history_process(self, process=None, *, watching=False):
        # Pin only this caller. The general reader can also serve unrelated
        # requests while delivery polls use a short page.
        self._history.process = process
        self._history.watching = watching
        try:
            yield
        finally:
            del self._history.watching
            del self._history.process

    def call(self, method, **params):
        # Reserve the connection before another caller can rotate it.
        # Never hold either lock while waiting for a protocol response.
        with self.start_lock:
            expected = getattr(self._history, "process", None)
            if method != "initialize" and expected is None:
                self.start()
            with self.lock:
                proc = self.proc
                if proc is None or (expected is not None and proc is not expected):
                    # The write has not happened. Only an explicitly pinned
                    # follow-up can safely switch to the original inbox here.
                    if method == "turn/steer" and expected is not None:
                        raise Busy(method)
                    raise Unknown(tr("Codex 连接中断", "Codex connection interrupted."))
                if method == "thread/read" and hasattr(self._history, "process"):
                    self._history.process = proc
                uid = uuid.uuid4().hex
                q = Queue()
                if (getattr(self._history, "watching", False)
                        and method in ("thread/read", "thread/turns/list")):
                    if self.confirmed(params.get("threadId")):
                        raise Unknown("Writer finished")
                    self._watch_waiter = q
                self.wait[uid] = q
        try:
            self._write(proc, dict(id=uid, method=method, params=params))
            try:
                o = q.get(timeout=40)
            except Empty:
                raise Unknown(method + tr(" 回执超时", " response timed out."))
            if not o:
                raise Unknown(method + tr(" 回执未知", " response unknown."))
            if "error" in o:
                s = o["error"].get("message", "").lower()
                if self.guest and (hint := guest_diagnostic(s)):
                    raise Rejected(method + " " + hint)
                if (
                    method == "thread/resume"
                    and o["error"].get("code") == -32600
                    and "already has an active writer" in s
                ):
                    raise OtherWriter(method)
                if any(
                    x in s
                    for x in (
                        "active writer",
                        "turn is active",
                        "turn in progress",
                        "already active",
                        "busy",
                        "no active turn",
                        "expected turn",
                        "turn id mismatch",
                        "turn has already completed",
                        "not steerable",
                        "not currently running",
                    )
                ):
                    raise Busy(method)
                raise Rejected(method + tr(" 被 Codex 拒绝", " rejected by Codex."))
            return o["result"]
        finally:
            with self.lock:
                if self._watch_waiter is q:
                    self._watch_waiter = None
                self.wait.pop(uid, None)

    def rows(self, method, **args):
        cursor = None
        while True:
            page = self.call(method, limit=100, cursor=cursor, **args)
            yield from page["data"]
            cursor = page.get("nextCursor")
            if not cursor:
                return

    def models(self):
        # Pick only visible, selectable offerings. Expose the upstream defaults
        # first so first-run setup does not depend on a specific subscription.
        result = {}
        desktop = settings.desktop()
        provider = None
        if not desktop:
            from provider_config import active

            provider = active()
            if provider and provider.model and provider.custom:
                # A proxy's configured model need not occur in Codex's built-in catalog.
                return {provider.model: [provider.effort]}
        rows = self.rows("model/list", includeHidden=desktop)
        for model in sorted(rows, key=lambda m: not m.get("isDefault")):
            name = model.get("model") or model.get("id")
            if not name or (model.get("hidden") and not desktop):
                continue
            choices = list(
                dict.fromkeys(
                    item["reasoningEffort"]
                    for item in (model.get("supportedReasoningEfforts") or [])
                    if item.get("reasoningEffort")
                )
            )
            default = model.get("defaultReasoningEffort")
            if default in choices:
                choices.sort(key=lambda effort: effort != default)
            if choices:
                result.setdefault(name, choices)
            elif not desktop:
                result.setdefault(name, [""])
        if provider and provider.model:
            result.setdefault(provider.model, [provider.effort])
        if not result:
            raise Rejected(
                tr(
                    "没有可用的模型和推理强度。",
                    "No supported model and effort pair is available.",
                )
            )
        return result

    def project(self, cwd, name, create=True):
        if settings.desktop():
            found = [
                x
                for x in self.rows("project/list")
                if any(same(r["path"], cwd) for r in x["roots"])
            ]
            if len(found) == 1:
                return found[0]["id"]
            if found or not create:
                raise Rejected("项目归属待核")
            return self.call(
                "project/create",
                name=name,
                idempotencyKey="banzi-" + key(str(cwd))[:32],
                roots=[dict(path=str(cwd))],
            )["project"]["id"]

        # Grouping belongs to Banzi. No Codex project or sidebar is modified.
        p = Path(cwd)
        if (
            not p.is_absolute()
            or p.resolve() != p
            or not p.is_dir()
            or (self.guest and p != self.root.parent)
            or (not self.guest and p.parent != self.root / "项目")
        ):
            raise Rejected(tr("无效的工作区。", "Invalid project directory."))
        return "local-" + key(str(p))

    def _scope(self, c):
        if settings.desktop():
            # Project membership is checked by thread/read. A desktop
            # read-only connection may also inspect a verified guest history.
            return
        uid = c["uid"]
        cwd = Path(c["cwd"])
        valid_user = (uid == "owner" and cwd.parent.name == "班长") or (
            re.fullmatch("[0-9a-f]{64}", uid) and cwd.parent.name == uid
        )
        if (
            not valid_user
            or self.guest == (uid == "owner")
            or c["cid"] != uid + ":" + c["member"]
            or cwd.name != c["member"]
            or not cwd.is_dir()
            or cwd.resolve() != cwd
            or (self.guest and self.root != cwd)
            or c["project"] != self.project(cwd.parent, "", False)
        ):
            raise Rejected(tr("工作范围不匹配。", "Conversation workspace mismatch."))

    def config(self, m, c):
        self._scope(c)
        m = session_member(m)
        cfg = {"model_reasoning_effort": m["effort"]} if m["effort"] else {}
        if self.guest:
            from browser_tool import servers
            from extensions import combined_servers
            from provider_config import scoped_servers

            if c.get("uid") in (None, "owner") or not c.get("verifiedProfile"):
                raise Rejected(
                    tr(
                        "班友工作环境尚未通过隐私核验",
                        "Unverified teammate permissions.",
                    )
                )
            tools = (self.profile or {}).get("desktopTools", {})
            if not settings.desktop():
                tools = scoped_servers(combined_servers(
                    servers((self.profile or {}).get("browser")), tools
                ))
            cfg.update(
                {
                    "memories.use_memories": False,
                    "memories.generate_memories": False,
                    "shell_environment_policy.inherit": "core",
                    "mcp_servers": tools,
                }
            )
        params = dict(cwd=c["cwd"], model=m["model"], config=cfg)
        if self.guest:
            if (
                not self.profile
                or self.profile["name"] != c["verifiedProfile"]
                or not same(c["cwd"], self.root)
            ):
                raise Rejected(tr("工作环境不匹配", "Mismatched workspace."))
        elif c.get("uid") != "owner":
            raise Rejected(
                tr(
                    "班友对话须使用独立工作环境",
                    "Teammates require an isolated workspace.",
                )
            )
        params.update(thread_permissions(c, self.guest))
        return params

    def create(self, m, c):
        args = self.config(m, c)
        if settings.desktop():
            args["projectId"] = c["project"]
        response = self.call(
            "thread/start", ephemeral=False, allowProviderModelFallback=False, **args
        )
        self.verify(response, c)
        t = response["thread"]
        if not same(t["cwd"], c["cwd"]):
            raise Rejected(tr("工作目录不匹配", "Working directory mismatch."))
        tid = t["id"]
        if settings.desktop():
            if not t.get("projectId"):
                self.call(
                    "thread/metadata/update", threadId=tid, projectId=c["project"]
                )
            elif t["projectId"] != c["project"]:
                raise Rejected(tr("项目归属待核", "Project ownership mismatch."))
        self.call("thread/name/set", threadId=tid, name=m["name"])
        self.call(
            "thread/settings/update", threadId=tid, **_model_args(m)
        )
        return tid

    def verify(self, r, c):
        want = thread_permissions(c, self.guest)
        sandbox = r.get("sandbox") or {}
        roots = r.get("runtimeWorkspaceRoots") or []
        if (
            (r.get("activePermissionProfile") or {}).get("id") != want["permissions"]
            or r.get("approvalPolicy") != want["approvalPolicy"]
            or r.get("approvalsReviewer") != want["approvalsReviewer"]
            or sandbox.get("type") != "workspaceWrite"
            or sandbox.get("networkAccess") is not False
            or len(roots) != 1
            or not same(roots[0], c["cwd"])
            or not same(r.get("cwd"), c["cwd"])
            or any(not same(p, c["cwd"]) for p in sandbox.get("writableRoots", []))
            or (
                self.guest
                and not (
                    sandbox.get("excludeTmpdirEnvVar")
                    and sandbox.get("excludeSlashTmp")
                )
            )
        ):
            raise Rejected(tr("权限配置未加载", "Codex permission policy not applied."))

    def read(self, c, full=True):
        self._scope(c)
        t = self.call("thread/read", threadId=c["thread"], includeTurns=full)["thread"]
        if (
            t["id"] != c["thread"]
            or not same(t["cwd"], c["cwd"])
            or (settings.desktop() and t.get("projectId") != c["project"])
        ):
            raise Rejected(tr("原对话归属不符", "Conversation ownership mismatch."))
        return t

    def update(self, m, c):
        self.resume(m, c)
        self.call(
            "thread/settings/update",
            threadId=c["thread"],
            **_model_args(m),
        )
        self.call("thread/name/set", threadId=c["thread"], name=m["name"])

    def resume(self, m, c, *, only_idle=False):
        tid = c["thread"]
        args = self.config(m, c)
        meta = self.read(c, False)
        if only_idle:
            self._require_idle(c, meta)
        if self.resumed != tid:
            r = self.call("thread/resume", threadId=tid, excludeTurns=True, **args)
            self.verify(r, c)
            if r["thread"]["id"] != tid or not same(r["thread"].get("cwd"), c["cwd"]):
                raise Rejected(
                    tr("未接续到原对话", "Unable to resume the same conversation.")
                )
            self.resumed = tid

    def _require_idle(self, c, thread):
        if (thread.get("status") or {}).get("type") not in ("idle", "notLoaded"):
            raise Busy()
        # An empty first page with a cursor does not prove the queue is empty.
        page = self.call("thread/queue/list", threadId=c["thread"], limit=1, cursor=None)
        if (not isinstance(page, dict) or page.get("data") != []
                or page.get("nextCursor") not in (None, "")):
            raise Busy()

    def send_collaboration(self, m, c, payload, client_id):
        # Check before acquiring the writer and again on that exact process.
        # A disconnected process must never start a turn on a fresh connection.
        with self.history_process():
            try:
                self.resume(m, c, only_idle=True)
                thread = self.read(c)
                self._require_idle(c, thread)
            except (Unknown, OSError) as error:
                # Read checks may be retried. No turn/start has been issued yet.
                raise Busy() from error
            turns = thread["turns"]
            if (any(t["status"] not in ("completed", "failed", "interrupted") for t in turns)
                    or (turns and in_progress(turns[-1]))):
                raise Busy()
            if find_turn(turns, dict(client=client_id)):
                raise Unknown(tr("请核对原协作轮次", "Reconcile the original collaboration."))
            opts = dict(input=payload, threadId=c["thread"], clientUserMessageId=client_id)
            return self._start_turn(m, opts, prior={t["id"] for t in turns})

    def steer_collaboration(self, c, payload, client_id, turn_id):
        # Never resume a thread or let call() start a replacement process. A
        # completed writer or a different desktop writer cannot take this note.
        if not self.collaboration:
            raise Busy()
        proc, original, bound_turn = self.collaboration
        if client_id == original or client_id in self.steer_clients:
            raise Unknown(tr("协作补充回执待核实", "Unconfirmed follow-up receipt."))

        def current():
            with self.lock:
                return (proc is not None and self.proc is proc and proc.poll() is None
                        and self.resumed == c["thread"] and self.completed != turn_id
                        and self.started in (None, turn_id) and self.turn in (None, turn_id))

        if bound_turn not in (None, turn_id) or not current():
            raise Busy()
        with self.history_process(proc):
            try:
                # A normal writer already has the turn/start receipt. For a
                # lost receipt, prove the original client on this exact turn.
                thread = self.read(c, full=bound_turn is None)
                if thread["status"]["type"] != "active":
                    raise Busy()
                if bound_turn is None:
                    turns = thread["turns"]
                    if (self.pending_client != original or not turns
                            or turns[-1]["id"] != turn_id or turns[-1]["status"] != "inProgress"
                            or turns[-1].get("completedAt") is not None or turns[-1].get("error")
                            or find_turn(turns, dict(client=original)) is not turns[-1]
                            or find_turn(turns[:-1], dict(client=original))):
                        raise Busy()
            except (Unknown, OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
                raise Busy() from exc
            if not current():
                raise Busy()
            self.steer_clients.add(client_id)
            try:
                result = self.call("turn/steer", threadId=c["thread"],
                                   expectedTurnId=turn_id, input=payload,
                                   clientUserMessageId=client_id)
            except Rejected:
                # Only an explicit rejection proves no input was accepted.
                self.steer_clients.discard(client_id)
                raise
            except Exception as exc:
                raise Unknown("Unconfirmed collaboration follow-up") from exc
            if (not isinstance(result, dict) or result.get("turnId") != turn_id
                    or result.get("threadId", c["thread"]) != c["thread"]
                    or result.get("clientUserMessageId", client_id) != client_id):
                raise Unknown("Unconfirmed collaboration follow-up")
            return turn_id, "插话"

    def send(self, m, c, payload, client_id):
        self.resume(m, c)
        opts = dict(input=payload, threadId=c["thread"], clientUserMessageId=client_id)
        previous = None
        # During the first ticks of a turn, thread/read can advertise "active"
        # before including that turn in its history. The owning writer already has
        # a receipt. Use the exact ID and never guess a target on another writer.
        for _ in range(2):
            t = self.read(c)
            active = next(
                (a["id"] for a in reversed(t["turns"]) if a["status"] == "inProgress"),
                None,
            )
            if not active and t["status"].get("type") == "active":
                if (
                    not self.turn
                    or self.completed == self.turn
                    or any(x["id"] == self.turn for x in t["turns"])
                ):
                    raise Busy()
                active = self.turn
            if not active:
                break
            if active == previous:
                raise Busy()
            self.turn = active
            try:
                o = self.call("turn/steer", expectedTurnId=active, **opts)
            except Busy:
                # Only retry a definitive negative reply. A lost acknowledgement
                # is reconciled by the dispatcher and must never trigger a replay.
                previous = active
                continue
            if o.get("turnId") != active:
                raise Unknown(tr("插话状态不明", "Message insertion not confirmed."))
            return active, "插话"
        else:
            raise Busy()
        return self._start_turn(m, opts)

    def _start_turn(self, m, opts, *, prior=None):
        # A lost receipt can still mean the turn started. Reconcile before closing.
        with self.lock:
            if prior is not None and self.started:
                raise Busy()
            self.turn = self.started = self.completed = None
            self.pending_client = opts["clientUserMessageId"]
            self.collaboration = (self.proc, self.pending_client, None) if prior is not None else None
            self.steer_clients = set()
        try:
            o = self.call("turn/start", **_model_args(m), **opts)
        except Rejected:
            self.pending_client = None
            raise
        if prior is not None:
            turn = o.get("turn") if isinstance(o, dict) else None
            turn_id = turn.get("id") if isinstance(turn, dict) else None
            if (not isinstance(turn_id, str) or not turn_id.strip() or turn_id in prior
                    or self.started not in (None, turn_id)
                    or any(k in row and row[k] != opts[k] for row in (o, turn)
                           for k in ("threadId", "clientUserMessageId"))):
                raise Unknown(tr("协作回执待核实", "Unconfirmed collaboration receipt."))
            # Normal messages can advance self.turn. Never use that as proof
            # of the original collaboration's identity.
            self.collaboration = (*self.collaboration[:2], turn_id)
        self.turn = o["turn"]["id"]
        self.pending_client = None
        return self.turn, "已提交"


# A submission may still belong to an older running turn after an update.
# Bind new submissions. An unfinished turn retains its original app-server
# and pending client ID even when a later generation handles the submission.
WRITER_PROTOCOL = 1
_task_connection = ContextVar("task_connection", default=None)


@contextmanager
def task_writer(connection):
    marker = _task_connection.set(connection)
    try:
        yield
    finally:
        _task_connection.reset(marker)


_HostConnection = _Connection


class _ReadAfterRelease(Unknown):
    """A terminal notification interrupted a read on the previous writer."""


def _retry_history(method):
    # Only idempotent reads with replayable arguments. Repeat the whole
    # lookup, including thread, cwd and project checks, never a partial page.
    @wraps(method)
    def read(*args, **kw):
        try:
            return method(*args, **kw)
        except _ReadAfterRelease:
            return method(*args, **kw)
    return read


class Native:
    """Only a writer may resume a thread. Unsubscribe alone can leave its OS lock held."""

    def __init__(self, root, guest=False, profile=None):
        self.root = Path(root)
        self.guest = guest
        self.profile = profile
        self.reader = self._connect()
        self.reader.shared_reader = True
        self.writers = {}
        self.gates = {}
        self.lock = threading.Lock()
        self._history_gate = threading.Condition()
        self._history_free = []
        self._history_active = 0
        self._history_closed = False

    def _connect(self):
        return _Connection(self.root, self.guest, self.profile)

    def _gate(self, tid):
        with self.lock:
            return self.gates.setdefault(tid, threading.RLock())

    def rows(self, method, **args):
        return self.reader.rows(method, **args)

    def models(self):
        return self.reader.models()

    def project(self, *args, **kw):
        return self.reader.project(*args, **kw)

    def call(self, method, **params):
        tid = params.get("threadId")
        if not tid:
            return self.reader.call(method, **params)
        with self._gate(tid):
            if tid in self.writers:
                return self.writers[tid].call(method, **params)
            if method == "thread/read":
                return self.reader.call(method, **params)
            with closing(self._connect()) as api:
                return api.call(method, **params)

    def create(self, m, c):
        with closing(self._connect()) as api:
            return api.create(m, c)

    def rename(self, m, c):
        """Check the original thread without resuming or changing its model."""
        tid = c["thread"]
        with self._gate(tid):
            self.read(c, False)
            self.call("thread/name/set", threadId=tid, name=m["name"])

    def update(self, m, c):
        tid = c["thread"]
        with self._gate(tid):
            if tid in self.writers:
                return self.writers[tid].update(m, c)
            with closing(self._connect()) as api:
                return api.update(m, c)

    def _release(self, tid, api):
        if self.writers.get(tid) is api:
            # Keep the desktop shortcut disabled until our child drops its lock.
            try:
                api.close()
            finally:
                del self.writers[tid]

    def _live_writer(self, tid):
        # All callers hold the thread gate. A new request can beat the
        # watcher to it, even though the matching completion already arrived.
        api = self.writers.get(tid)
        if isinstance(api, _HostConnection) and api.confirmed(tid) is True:
            self._release(tid, api)
            return None
        return api

    @contextmanager
    def _writer_read(self, tid, api):
        if not isinstance(api, _HostConnection):
            yield
            return
        try:
            with api.history_process(api.proc, watching=True):
                yield
        except Unknown as exc:
            if self.writers.get(tid) is api and api.confirmed(tid) is True:
                self._release(tid, api)
                raise _ReadAfterRelease() from exc
            raise

    def _finished(self, api, t):
        if t["status"]["type"] not in ("idle", "systemError", "notLoaded"):
            return False
        turns = t["turns"]
        if any(x["status"] == "inProgress" for x in turns) or (
            turns and in_progress(turns[-1])
        ):
            return False
        started = api.started
        if (
            isinstance(started, str)
            and started
            and started != api.turn
            and not any(
                x["id"] == started
                and x["status"] in ("completed", "failed", "interrupted")
                and not in_progress(x)
                for x in turns
            )
        ):
            return False
        if not api.turn and not api.pending_client:
            return True
        found = find_turn(turns, dict(turn=api.turn, client=api.pending_client))
        return bool(
            found
            and found["status"] in ("completed", "failed", "interrupted")
            and not in_progress(found)
        )

    @_retry_history
    def read(self, c, full=True):
        tid = c["thread"]
        with self._gate(tid):
            api = self._live_writer(tid)
            if not api:
                return self.reader.read(c, full)
            with self._writer_read(tid, api):
                t = api.read(c, full)
            if full and self._finished(api, t):
                self._release(tid, api)
            return t

    @property
    def history_busy(self):
        with self._history_gate:
            return bool(self._history_active)

    @contextmanager
    def _history_slot(self):
        # A large thread/read on the general reader can hold up unrelated
        # pages. Reuse a hot reader, with one extra slot for overlapping reads.
        # An injected transport owns its own connection lifecycle.
        if not isinstance(self.reader, _HostConnection):
            yield self.reader
            return
        with self._history_gate:
            self._history_gate.wait_for(
                lambda: self._history_closed or self._history_active < 2
            )
            if self._history_closed:
                raise Unknown(tr("Codex 连接中断", "Codex connection interrupted."))
            api = self._history_free.pop() if self._history_free else self._connect()
            api.shared_reader = True
            self._history_active += 1
        try:
            yield api
        finally:
            with self._history_gate:
                self._history_free.append(api)
                self._history_active -= 1
                self._history_gate.notify_all()

    @contextmanager
    def _history_scope(self, c, *, delivery=False):
        tid = c["thread"]
        # A second request for the same thread must not occupy a free
        # reader while waiting for the first. Writers never need a slot.
        with self._gate(tid):
            writer = self._live_writer(tid)
            if writer:
                with self._writer_read(tid, writer):
                    yield writer, writer.read(c, False)
                return
            slot = nullcontext(self.reader) if delivery else self._history_slot()
            with slot as api:
                # turns/list lacks cwd/project. Always verify the same thread
                # and app-server process, including for unchanged responses.
                scope = api.history_process() if isinstance(api, _HostConnection) else nullcontext()
                with scope:
                    yield api, api.read(c, False)

    @staticmethod
    def _history_status(meta):
        status = meta.get("status")
        return status.get("type") if isinstance(status, dict) else None

    def _history_stamp(self, api, tid, meta):
        """Only a verified, idle thread with a persisted items revision is reusable."""
        if tid in self.writers or self._history_status(meta) not in ("idle", "notLoaded"):
            return None, None
        try:
            page = api.call(
                "thread/turns/list", threadId=tid, limit=1,
                sortDirection="desc", itemsView="notLoaded",
            )
        except Busy:
            raise
        except Rejected:
            return None, None
        if not isinstance(page, dict) or not page.get("itemsRevision"):
            return None, None
        head = page.get("data")
        if not isinstance(head, list) or len(head) > 1:
            return None, None
        if head and (not isinstance(head[0], dict) or not head[0].get("id")
                     or head[0].get("status") != "completed"):
            return None, None
        return key(page["itemsRevision"], meta.get("updatedAt"), head), head

    @_retry_history
    def history_revision(self, c):
        with self._history_scope(c) as (api, meta):
            return self._history_stamp(api, c["thread"], meta)[0]

    def history_contains(self, c, turn_ids):
        """Prove older job references without requesting any turn items."""
        if not turn_ids or isinstance(turn_ids, str):
            return False
        missing = set()
        for tid in turn_ids:
            if not isinstance(tid, str) or not tid.strip():
                return False
            missing.add(tid)
            if len(missing) > 500:
                return False
        if not missing:
            return False
        return self._contains_turns(c, missing)

    @_retry_history
    def _contains_turns(self, c, ids):
        missing = ids.copy()
        with self._history_scope(c) as (api, _):
            cursor, seen = None, set()
            for _ in range(5):
                try:
                    page = api.call(
                        "thread/turns/list", threadId=c["thread"], cursor=cursor,
                        limit=100, sortDirection="desc", itemsView="notLoaded",
                    )
                except Rejected:
                    return False
                rows = page.get("data") if isinstance(page, dict) else None
                if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
                    return False
                for row in rows:
                    if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                            or not row["id"] or row.get("itemsView", "notLoaded") != "notLoaded"
                            or row.get("items")):
                        return False
                    missing.discard(row["id"])
                if not missing:
                    return True
                cursor = page.get("nextCursor")
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    return False
                seen.add(cursor)
        return False

    @staticmethod
    def _history_page(api, tid, cursor, limit):
        try:
            page = api.call(
                "thread/turns/list", threadId=tid, cursor=cursor, limit=limit,
                sortDirection="desc", itemsView="full",
            )
        except Busy:
            raise
        except Rejected:
            # Older app servers need a full read, with its own scope checks.
            return None
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            return None
        if any(
            not isinstance(t, dict) or t.get("itemsView", "full") != "full"
            or not isinstance(t.get("items"), list) for t in page["data"]
        ):
            return None
        return page

    @_retry_history
    def history_head(self, c, *, limit=21):
        """Get a first page and the same stamp used by history_revision."""
        tid = c["thread"]
        with self._history_scope(c) as (api, meta):
            revision, head = self._history_stamp(api, tid, meta)
            page = self._history_page(api, tid, None, limit)
            if page is None:
                return None
            # itemsRevision differs between full and notLoaded. Never cache
            # a page if the newest turn changed between the two calls.
            def identity(rows):
                return [(t.get("id"), t.get("status"), t.get("completedAt")) for t in rows[:1]]

            if head is not None and identity(page["data"]) != identity(head):
                revision = None
            return dict(page, revision=revision)

    @_retry_history
    def history_turns(self, c, *, cursor=None, limit=21):
        """Read-only, newest first. Never resume or release a writer on a partial page."""
        with self._history_scope(c) as (api, _):
            return self._history_page(api, c["thread"], cursor, limit)

    def delivery_turns(self, c, jobs):
        """Use a short page only when it proves every pending turn by ID."""
        tid = c["thread"]
        jobs = list(jobs)
        if not jobs or any(
            not isinstance(j.get("turn"), str) or not j["turn"]
            or j.get("thread", c.get("continuedFrom", tid)) != c.get("continuedFrom", tid)
            or j.get("executionThread", j.get("thread", tid)) != tid for j in jobs
        ):
            return self.read(c)["turns"]
        ids = {j["turn"] for j in jobs}
        if len(ids) > 5:
            return self.read(c)["turns"]
        return self._delivery_page(c, ids)

    @_retry_history
    def _delivery_page(self, c, ids):
        tid = c["thread"]
        with self._gate(tid):
            with self._history_scope(c, delivery=True) as (api, meta):
                state = self._history_status(meta)
                writer = tid in self.writers
                # Only a full read may prove the writer can be released.
                if state == "active" or (not writer and state in ("idle", "notLoaded")):
                    page = self._history_page(api, tid, None, min(5, len(ids) + 1))
                    if page and self._delivery_matches(page["data"], ids, state):
                        if not writer or not api.turn or api.turn == page["data"][0]["id"]:
                            return list(reversed(page["data"]))
            return self.read(c)["turns"]

    @staticmethod
    def _delivery_matches(turns, ids, state):
        if not turns or len(turns) > 5 or any(
            not isinstance(t.get("id"), str) or not t["id"]
            or t.get("status") not in ("completed", "failed", "interrupted", "inProgress")
            for t in turns
        ):
            return False
        found = {t["id"] for t in turns}
        if len(found) != len(turns) or not ids.issubset(found):
            return False
        # A desktop writer may look interrupted on another process while
        # the thread itself is notLoaded. Only the newest turn can be live.
        if any(in_progress(t) for t in turns[1:]):
            return False
        return state == "notLoaded" or (state == "active") == in_progress(turns[0])

    def _writer_finished(self, c, api):
        """Check the pinned writer, even when reading all items would time out."""
        meta = api.read(c, False)
        state = meta["status"]["type"]
        if state == "active":
            return False
        if (state == "idle" and type(meta.get("updatedAt")) is int and api.turn
                and api.resumed == c["thread"] and not api.pending_client
                and api.started in (None, api.turn)):
            headers = self._writer_headers(api, c["thread"])
            if (headers and headers[0]["id"] == api.turn
                    and type(headers[0].get("completedAt")) is int and headers[0]["completedAt"] > 0):
                # A partial history or a page for an earlier turn cannot
                # release a writer. Recheck scope and idle status after paging.
                latest = api.read(c, False)
                return (latest["status"]["type"] == "idle"
                        and latest.get("updatedAt") == meta["updatedAt"]
                        and api.started in (None, api.turn)
                        and self._finished(api, dict(latest, turns=headers[::-1])))
        # Older servers, long pagination and lost start receipts still need a
        # full read (including the original client ID for uncertain sends).
        return self._finished(api, api.read(c))

    @staticmethod
    def _writer_headers(api, tid):
        """Return all turn headers, newest first, at one persisted revision."""
        cursor = revision = None
        rows, seen, cursors = [], set(), set()
        for _ in range(5):
            try:
                page = api.call("thread/turns/list", threadId=tid, cursor=cursor,
                                limit=100, sortDirection="desc", itemsView="notLoaded")
            except Busy:
                raise
            except Rejected:
                return None
            data = page.get("data") if isinstance(page, dict) else None
            if (not isinstance(data, list) or not 1 <= len(data) <= 100
                    or "nextCursor" not in page or not isinstance(page.get("itemsRevision"), str)
                    or not page["itemsRevision"]):
                return None
            if revision and page["itemsRevision"] != revision:
                raise Busy()
            revision = page["itemsRevision"]
            for row in data:
                if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                        or not row["id"] or row["id"] in seen
                        or row.get("itemsView") != "notLoaded" or row.get("items") != []):
                    return None
                if row.get("status") not in ("completed", "failed", "interrupted"):
                    raise Busy()
                seen.add(row["id"])
                rows.append(row)
            cursor = page["nextCursor"]
            if cursor is None:
                return rows
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                return None
            cursors.add(cursor)
        return None

    def _watch(self, c, api):
        # Delivery, revocation and the message queue may stop polling independently.
        tid = c["thread"]
        while True:
            api.wake.wait(5)
            api.wake.clear()
            with self._gate(tid):
                if self.writers.get(tid) is not api:
                    return
                proc = api.proc
                # A matching completion from our writer is definitive. Do not
                # hold the desktop lock for another (possibly failing) RPC.
                if not proc or proc.poll() is not None or api.confirmed(tid):
                    self._release(tid, api)
                    return
                try:
                    with api.history_process(proc, watching=True):
                        done = self._writer_finished(c, api)
                    if done and api.proc is proc:
                        self._release(tid, api)
                        return
                except (
                    Unknown,
                    Rejected,
                    OSError,
                    KeyError,
                    ValueError,
                    TypeError,
                    AttributeError,
                ):
                    continue

    def _owner_queue(self, c):
        if (
            self.guest
            or c.get("uid") != "owner"
            or c.get("cid") != "owner:" + c["member"]
        ):
            raise Busy(tr("会话使用中", "Conversation busy."))
        self.reader.read(
            c, False
        )  # Check thread id, project and working directory again.

    def _queue_target(self, c):
        if not settings.desktop() or not self.guest:
            return self._owner_queue(c)
        p = self.profile or {}
        if p.get("name") != c.get("verifiedProfile") or not same(self.root, c["cwd"]):
            raise Busy("等待原工作环境可用")
        thread = self.reader.read(c, False)
        # The base proof includes its exact thread id. A separately registered
        # thread must pass the entire current guest profile check on every use.
        saved = None if c.get("dialog") else p.get("desktopProof")
        if saved:
            if saved != desktop_proof(c, thread):
                raise Busy("等待原工作环境可用")
        elif not desktop_proof(c, thread, expected=p):
            # Re-isolation clears the old pin. Never accept a missing pin on
            # identity alone: require full equality to the verified policy.
            raise Busy("等待原工作环境可用")

    def queued(self, c, client_id):
        self._queue_target(c)
        matches = [q.get("id") for q in self.reader.rows("thread/queue/list", threadId=c["thread"])
                   if client_id and q.get("clientUserMessageId") == client_id]
        if len(matches) == 1 and isinstance(matches[0], str) and matches[0].strip():
            return matches[0]
        return None

    def resume_queued(self, m, c, queue_id, client, expected):
        """Let Codex drain its own pending item when the desktop releases it.

        Never re-add, delete, or submit the payload. A successful resume can
        start the item immediately, before the reply arrives on this pipe.
        """
        tid = self._collaboration_target(m, c, client)
        if self.guest or not queue_id or not expected:
            raise Rejected()
        with self._gate(tid):
            if self._live_writer(tid):
                return
            self._owner_queue(c)
            queue = list(self.reader.rows("thread/queue/list", threadId=tid))
            if (len(queue) != 1 or queue[0].get("id") != queue_id
                    or queue[0].get("clientUserMessageId") != client
                    or queue[0].get("input") != expected):
                return
            thread = self.reader.read(c)
            if ((thread["status"] or {}).get("type") not in ("idle", "notLoaded")
                    or any(in_progress(row) for row in thread["turns"])
                    or find_turn(thread["turns"], dict(client=client))):
                return
            api = self._connect()
            keep = False
            try:
                api.resume(m, c)
                api.pending_client = client
                keep = True
            finally:
                if keep:
                    self.writers[tid] = api
                    threading.Thread(target=self._watch, args=(dict(c), api), daemon=True).start()
                else:
                    api.close()

    def desktop_steer(self, c, title, queue_id, client_id, turn_id, expected):
        # An independent app-server cannot turn/steer a desktop-owned turn.
        # Use the desktop's own Steer action, scoped to this exact queue entry.
        # Never resume a second writer, activate a window or delete a queue item.
        if os.name != "nt" or not title or not expected:
            return False
        # Standalone projects are local bindings. A title and a thread id
        # without the original workspace cannot identify a steer target.
        try:
            self.reader._scope(c)
        except (Rejected, KeyError, TypeError, ValueError, OSError):
            return False
        self._owner_queue(c)
        t = self.reader.read(c)
        if t.get("name") != title or not t["turns"]:
            return False
        last = t["turns"][-1]
        if (
            last["id"] != turn_id
            or last.get("completedAt") is not None
            or last.get("error")
        ):
            return False
        if not in_progress(last):
            return False
        queue = list(self.reader.rows("thread/queue/list", threadId=c["thread"]))
        matches = [
            (i, q)
            for i, q in enumerate(queue, 1)
            if q.get("id") == queue_id and q.get("clientUserMessageId") == client_id
        ]
        if len(matches) != 1 or any(
            (q.get("id") == queue_id) != (q.get("clientUserMessageId") == client_id)
            for q in queue
        ):
            return False
        index, q = matches[0]
        items = q.get("input", [])
        if not isinstance(items, list) or not items or any(
            not isinstance(x, dict) or x.get("type") != "text"
            or not isinstance(x.get("text"), str)
            or not x["text"].startswith(("【飞书】", "【web】")) for x in items
        ):
            return False
        if [x["text"] for x in items] != expected:
            return False
        text = "\n".join(x["text"] for x in items)
        for row in queue:
            if row is q:
                continue
            other = "\n".join(x.get("text", "") for x in row.get("input", []))
            if preview_conflict(text, other):
                return False
        args = dict(title=title, text=text, index=index, count=len(queue), invoke=True)
        result = subprocess.run(
            [
                "pwsh.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("desktop_steer.ps1")),
            ],
            input=json.dumps(args).encode() + b"\n",
            capture_output=True,
            timeout=7,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        code = result.stdout.strip().decode("ascii", "replace")
        if result.returncode == 0 and code == "invoked":
            return True
        raise GuidePending(code)

    def _desktop_turn(self, c):
        # The desktop, not this reader, owns the writer. Only the newest
        # persisted header can be live. Never infer a turn from the title.
        try:
            page = self.reader.call("thread/turns/list", threadId=c["thread"],
                                    cursor=None, limit=1, sortDirection="desc", itemsView="notLoaded")
            row, = page["data"]
            if (isinstance(row.get("id"), str) and in_progress(row)
                    and row.get("completedAt") is None and not row.get("error")):
                return row["id"]
        except (Rejected, Unknown, OSError, KeyError, TypeError, AttributeError, ValueError):
            pass
        return None

    def _enqueue(self, c, payload, client_id, *, pin_target=None):
        self._queue_target(c)
        if not isinstance(client_id, str) or not client_id.strip():
            raise Rejected(tr("消息标识无效", "Invalid message id."))
        if self.guest and (
            not payload
            or any(
                x.get("type") != "text" or not x.get("text", "").startswith("【飞书】")
                for x in payload
            )
        ):
            raise Busy("等待原工作环境可用")
        if pin_target is not None and not self.guest:
            pin_target(self._desktop_turn(c))
        # Only an explicit writer conflict on resume gets here. Never queue after
        # an uncertain turn/start or steer, which could already have succeeded.
        try:
            result = self.reader.call(
                "thread/queue/add",
                threadId=c["thread"],
                input=payload,
                clientUserMessageId=client_id,
            )
            q = result["queuedSubmission"]
            if (not isinstance(q["id"], str) or not q["id"].strip()
                    or q["clientUserMessageId"] != client_id
                    or ("input" in q and q["input"] != payload)):
                raise ValueError("Unexpected Codex queue receipt")
            return q["id"], "已入原队列"
        except Exception as error:
            # Even Busy after queue/add may mean the item was accepted. Only
            # reconcile by the original client id, never enqueue it again.
            raise Unknown(
                tr("Codex 排队回执待核实", "Unconfirmed Codex queue receipt.")
            ) from error

    def _submission_writer(self, c, *, collaboration=False):
        """Under the thread gate, close a superseded writer only on proven completion."""
        tid = c["thread"]
        api = self._live_writer(tid)
        if api is None:
            return None
        connection = _task_connection.get()
        # Generations may subclass one another. A full read on the old writer
        # must confirm its exact turn (or lost receipt) before a new one owns it.
        changed = connection is not None and type(api) is not connection
        if not (changed or (not collaboration and api.turn
                            and getattr(api, "executable", None)
                            and codex_runtime.is_outdated(api.executable))):
            return api
        try:
            if not self._finished(api, api.read(c)):
                return api
        except (Unknown, OSError) as error:
            # This submission hasn't touched the thread yet.
            raise Busy() from error
        self._release(tid, api)
        return None

    def send(self, m, c, payload, client_id):
        return self.send_channel(m, c, payload, client_id, None)

    def steer_channel(self, m, c, payload, client_id, turn_id):
        """Steer only the exact owner turn. A stale shortcut can never start work."""
        tid = self._collaboration_target(m, c, client_id)
        if (self.guest or not isinstance(turn_id, str) or not turn_id or c.get("group")
                or len(payload) != 1 or payload[0].get("type") != "text"
                or not payload[0].get("text", "").startswith("【Codex补充】")):
            raise Rejected()
        with self._gate(tid):
            writer = self._live_writer(tid)
            if (not writer or writer.resumed != tid or writer.turn != turn_id
                    or writer.completed == turn_id or writer.collaboration
                    or not writer.proc or writer.proc.poll() is not None):
                raise Busy()
            if client_id in writer.steer_clients:
                raise Unknown()
            with writer.history_process(writer.proc):
                if (writer.read(c, False)["status"]["type"] != "active"
                        or writer.completed == turn_id or writer.turn != turn_id):
                    raise Busy()
                writer.steer_clients.add(client_id)
                result = writer.call("turn/steer", threadId=tid, expectedTurnId=turn_id,
                                     clientUserMessageId=client_id, input=payload)
                if (not isinstance(result, dict) or result.get("turnId") != turn_id
                        or result.get("threadId", tid) != tid
                        or result.get("clientUserMessageId", client_id) != client_id):
                    raise Unknown()
                return turn_id, "插话"

    def fork_idle(self, m, c, client_id):
        """Continue a verified idle desktop lock. No business input is sent here."""
        from dialogs import continued_name

        tid = self._collaboration_target(m, c, client_id)
        def snapshot(api, chat):
            thread = api.read(chat)
            api._require_idle(chat, thread)
            turns = thread["turns"]
            if (not isinstance(turns, list) or any(
                    not row.get("id") or row["status"] not in ("completed", "interrupted", "failed")
                    or in_progress(row) or not row.get("completedAt") for row in turns)):
                raise Busy()
            if find_turn(turns, {"client": client_id}):
                raise Unknown()
            return thread, [(row["id"], row["status"], row["completedAt"],
                             [key(i["type"], i.get("clientId") or i.get("id"), i.get("content"),
                                  i.get("text"), i.get("phase")) for i in row["items"]
                              if i["type"] in ("userMessage", "agentMessage")]) for row in turns]

        with self._gate(tid):
            if self._live_writer(tid):
                raise Busy()
            with closing(self._connect()) as api:
                args = api.config(m, c)
                original, before = snapshot(api, c)
                opts = dict(threadId=tid, ephemeral=False, deferGoalContinuation=True, **args)
                if before:
                    opts["lastTurnId"] = before[-1][0]
                # Do not blindly retry a lost fork receipt. It cannot be used
                # to send the user's request to an unidentified conversation.
                try:
                    reply = api.call("thread/fork", **opts)
                    api.verify(reply, c)
                    child = reply["thread"]
                    new = child["id"]
                    if (not isinstance(new, str) or not new.strip() or new == tid
                            or child.get("forkedFromId") != tid or child.get("attachedToThreadId")
                            or not same(child.get("cwd"), c["cwd"])):
                        raise Rejected()
                    target = dict(c, thread=new)
                    copy, history = snapshot(api, target)
                    if (copy.get("forkedFromId") != tid or copy.get("attachedToThreadId")
                            or copy.get("projectId") != original.get("projectId") or history != before):
                        raise Rejected()
                    api.call("thread/name/set", threadId=new, name=continued_name(m["name"], new))
                    after, latest = snapshot(api, c)
                    if latest != before or after.get("updatedAt") != original.get("updatedAt"):
                        raise Rejected()
                    return new
                except Busy as exc:
                    raise Rejected("Continuation interrupted") from exc

    def send_channel(self, m, c, payload, client_id, pin_target):
        tid = c["thread"]
        with self._gate(tid):
            api = self._submission_writer(c)
            if api:
                return api.send(m, c, payload, client_id)
            if pin_target is None:
                return self._new_writer(m, c, payload, client_id)
            return self._new_writer(m, c, payload, client_id, pin_target=pin_target)

    def _collaboration_target(self, m, c, client_id):
        uid, mid, tid = c.get("uid"), c.get("member"), c.get("thread")
        # Older chats can retain "creating" after the thread was saved. As in
        # Team.chat, use only the bound ID and verify that original thread.
        if (
            not all(isinstance(v, str) and v.strip()
                    for v in (uid, mid, tid, c.get("project"), c.get("cwd"), client_id))
            or m.get("id") != mid or m.get("ready") is not True
            or m.get("retired")
            or c.get("cid") != uid + ":" + mid
            or self.guest != (uid != "owner")
            or (self.guest and (not re.fullmatch("[0-9a-f]{64}", uid)
                                or not c.get("verifiedProfile")
                                or c["verifiedProfile"] != (self.profile or {}).get("name")))
        ):
            raise Rejected(tr("协作会话不匹配", "Collaboration target mismatch."))
        # Desktop read access alone does not prove write access to that chat.
        cwd = Path(c["cwd"])
        expected = self.root if self.guest else self.root / "项目" / "班长" / mid
        if (
            cwd != expected or cwd.name != mid or not cwd.is_dir() or cwd.resolve() != cwd
            or cwd.parent.name != (uid if self.guest else "班长")
        ):
            raise Rejected(tr("工作范围不匹配。", "Conversation workspace mismatch."))
        return tid

    def steer_collaboration(self, m, c, payload, client_id, turn_id):
        """Only the original writer can steer a specific active collaboration."""
        tid = self._collaboration_target(m, c, client_id)
        if (not isinstance(turn_id, str) or not turn_id.strip()
                or not isinstance(payload, list) or len(payload) != 1
                or not isinstance(payload[0], dict) or payload[0].get("type") != "text"
                or not isinstance(payload[0].get("text"), str)
                or not payload[0]["text"].startswith("【协作补充】")
                or not payload[0]["text"].removeprefix("【协作补充】").strip()):
            raise Rejected(tr("无效的协作补充", "Invalid collaboration follow-up."))
        with self._gate(tid):
            writer = self.writers.get(tid)
            if not writer:
                raise Busy()
            return writer.steer_collaboration(c, payload, client_id, turn_id)

    def send_collaboration(self, m, c, payload, client_id):
        """Start a distinct collaboration. Only an explicit follow-up may steer it."""
        tid = self._collaboration_target(m, c, client_id)
        with self._gate(tid):
            if self._submission_writer(c, collaboration=True) is not None:
                raise Busy()
            return self._new_writer(m, c, payload, client_id, collaboration=True)

    def _idle_handoff(self, api, m, c, payload, client_id):
        # Only called for an explicit pre-start writer conflict. The other
        # process can look unloaded even during a turn. Check committed history
        # and the native queue again before submitting exactly one original item.
        if (self.guest or not settings.desktop() or api.resumed is not None
                or len(payload) != 1 or payload[0].get("type") != "text"
                or not payload[0].get("text", "").startswith("【协作】")):
            raise Busy()
        try:
            thread = api.read(c)
            turns = thread["turns"]
            if (not turns or turns[-1]["status"] != "completed" or not turns[-1].get("completedAt")
                    or any(t["status"] not in ("completed", "failed", "interrupted") for t in turns)
                    or not desktop_owner_policy(c, thread, m)):
                raise Busy()
            duplicate = find_turn(turns, dict(client=client_id)) or any(
                i.get("type") == "userMessage" and any(
                    part.get("text") == payload[0]["text"] for part in i.get("content", [])
                ) for t in turns for i in t["items"]
            )
            current = api.read(c, False)
            if ((thread.get("status") or {}).get("type") not in ("idle","notLoaded")
                    or current.get("updatedAt") != thread.get("updatedAt")
                    or not current.get("updatedAt") or not desktop_owner_policy(c, current, m)):
                raise Busy()
            api._require_idle(c, current)
        except (OSError, KeyError, TypeError, AttributeError, Rejected, Unknown) as error:
            raise Busy() from error
        if duplicate:
            raise Unknown("Unconfirmed collaboration")
        try:
            response = api.call("thread/queue/add", threadId=c["thread"], input=payload,
                                clientUserMessageId=client_id)
            item = response["queuedSubmission"]
            if (not isinstance(item["id"], str) or not item["id"].strip()
                    or item["clientUserMessageId"] != client_id or item["input"] != payload):
                raise Unknown("Unconfirmed collaboration")
            return item["id"], "已入原队列"
        except Exception as error:
            # Even a transport-level Busy after queue/add is not proof that
            # the original item was not accepted. Reconcile by client ID only.
            raise Unknown("Unconfirmed collaboration") from error

    def _new_writer(self, m, c, payload, client_id, *, collaboration=False, pin_target=None):
        tid = c["thread"]
        connection = _task_connection.get()
        api = (self._connect() if connection is None or connection is _Connection
               else connection(self.root, self.guest, self.profile))
        keep = False
        try:
            send = api.send_collaboration if collaboration else api.send
            result = send(m, c, payload, client_id)
            keep = True
            return result
        except OtherWriter as error:
            if collaboration:
                if str(error) != "thread/resume":
                    raise
                with api.history_process():
                    return self._idle_handoff(api, m, c, payload, client_id)
            if api.resumed == tid:
                keep = True
                raise Unknown("Unconfirmed Codex submission") from error
            if str(error) and str(error) != "thread/resume":
                raise
            if str(error) == "thread/resume":
                on_conflict = getattr(pin_target, "on_conflict", None)
                if callable(on_conflict):
                    on_conflict()
            return self._enqueue(c, payload, client_id, pin_target=pin_target)
        except Rejected:
            # A post-resume check may have observed new activity. Let the
            # watcher prove it is safe to release this writer before closing.
            keep = collaboration and api.resumed == tid
            raise
        except Exception as exc:
            # An unacknowledged submission might be running. Never retry it here.
            keep = api.resumed == tid
            if collaboration and not isinstance(exc, Unknown):
                raise Unknown(tr("协作回执待核实", "Unconfirmed collaboration receipt.")) from exc
            raise
        finally:
            if keep:
                self.writers[tid] = api
                threading.Thread(
                    target=self._watch, args=(dict(c), api), daemon=True
                ).start()
            else:
                api.close()

    def close(self):
        with self._history_gate:
            self._history_closed = True
            self._history_gate.notify_all()
            self._history_gate.wait_for(lambda: not self._history_active)
            readers, self._history_free = self._history_free, []
        for reader in readers:
            reader.close()
        for tid in list(self.writers):
            with self._gate(tid):
                if tid in self.writers:
                    self._release(tid, self.writers[tid])
        self.reader.close()
