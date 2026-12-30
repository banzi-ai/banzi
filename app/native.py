"""Codex app-server. Shared reads, one short-lived writer per active thread."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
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


class HistoryUnverified(Busy):
    """The complete terminal turn list could not be pinned."""


class PreviousActionUnverified(Busy):
    """The prior turn may have caused an external action."""


class OtherWriter(Busy):
    pass


class SteerDeclined(Busy):
    """Explicit steer rejection with the same turn still running."""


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
    # A conversation profile identifies the sender's workspace only.
    # Start, resume and verify every shell with the same Codex workspace policy.
    return dict(
        approvalPolicy="on-request",
        approvalsReviewer="auto_review",
        permissions=":workspace",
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


def _codex_child(path, directory, *, home=None):
    """Allow a relocated Codex directory, never a redirect inside it."""
    root = (home or Path.home() / ".codex") / directory
    target = root.resolve(strict=True)
    if not path.is_absolute() or not target.is_dir():
        raise ValueError("Invalid Codex directory")
    rel = path.relative_to(root if path.is_relative_to(root) else target)
    if not rel.parts or ".." in rel.parts or path.resolve() != target / rel:
        raise ValueError("Invalid Codex path")
    return target / rel, rel


_INLINE = re.compile(rb'"(?:image_url|audio_url|imageUrl|audioUrl|url)"\s{0,8}:\s{0,8}"data:(?:image|audio)/[^,"\r\n]{1,80};base64,'
                     rb'|"input_audio"\s{0,8}:\s{0,8}\{\s{0,8}"data"\s{0,8}:\s{0,8}"')
_RECORD = re.compile(rb'"type"\s*:\s*"([^"]+)"')


def _sessions(api):
    if settings.desktop():
        return Path.home() / ".codex" / "sessions"
    from provider_config import execution_home
    dedicated = api._home()
    return (execution_home(dedicated) or dedicated) / "sessions"


def _history_file(api, c, meta):
    """Only the rollout named by the verified thread in this client's sessions."""
    if meta.get("id") != c["thread"] or not same(meta.get("cwd"), c["cwd"]):
        raise Rejected()
    root = _sessions(api)
    real = root.resolve(strict=True)
    path = Path(meta["path"].removeprefix("\\\\?\\"))
    rel = path.relative_to(root if path.is_relative_to(root) else real)
    if (".." in rel.parts or path.resolve(strict=True) != real / rel
            or not path.name.endswith("-" + c["thread"] + ".jsonl") or not path.is_file()):
        raise Rejected()
    st = path.stat()
    if st.st_nlink != 1:
        raise Rejected()
    return path, (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _media_profile(path):
    """Estimate decoded bytes, not HTTP size. Skip mirrored events and old compacted input."""
    total, answer = 0, ""
    # Lines can be much bigger than a request. Only hold one chunk and a
    # bounded overlap for a data URI header split across reads.
    with path.open("rb") as f:
        start, count, inside, tail = True, False, False, b""
        while chunk := f.readline(256 * 1024):
            if start:
                kind = _RECORD.search(chunk[:192])
                count = kind and kind[1] in (b"response_item", b"compacted")
                if kind and kind[1] == b"compacted":
                    total, answer = 0, ""
                if count and re.search(rb'"role"\s*:\s*"assistant"', chunk[:384]):
                    answer = ""
                    if len(chunk) < 65536:
                        row = json.loads(chunk)["payload"]
                        if (row.get("role") == "assistant" and row.get("type") == "message"
                                and row.get("phase") in (None, "final_answer")):
                            answer = "\n".join(i["text"] for i in row["content"] if i["type"] == "output_text")
                inside, tail = False, b""
            start = chunk.endswith(b"\n")
            if not count:
                continue
            block = tail + chunk
            pos = 0
            tail = b""
            while pos < len(block):
                if not inside:
                    match = _INLINE.search(block, pos)
                    if not match:
                        tail = block[max(pos, len(block) - 192):]
                        break
                    pos = match.end()
                    inside = True
                end = block.find(b'"', pos)
                if end == -1:
                    total += len(block) - pos
                    break
                total += end - pos
                pos, inside = end + 1, False
    return total * 3 // 4, answer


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


def desktop_handoff_policy(c, thread, m, *, local_project=None):
    """Only the original conversation's saved workspace may take a desktop handoff."""
    try:
        project = c["project"] if settings.desktop() else local_project
        if (not project
                or c["cid"] != c["uid"] + ":" + m["id"] or m["id"] != c["member"]
                or thread["id"] != c["thread"] or thread["projectId"] != project
                or not same(thread["cwd"], c["cwd"]) or thread.get("canAcceptDirectInput") is False):
            return False
        path, _ = _codex_child(Path(thread["path"].removeprefix("\\\\?\\")), "sessions")
        if not path.name.endswith(c["thread"] + ".jsonl") or not path.is_file():
            return False
        saved = latest_desktop_settings(path)
        return (saved["model"] == m["model"]
                and (not m.get("effort") or saved["reasoning_effort"] == m["effort"])
                and _workspace_matches(c, saved))
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RuntimeError):
        return False


def _workspace_matches(c, saved, *, home=None):
    """Validate the saved workspace and the optional per-thread visualization root."""
    expected = thread_permissions(c, c.get("uid") != "owner")
    policy = saved["permission_profile"]
    fs = policy["file_system"]
    if (saved["active_permission_profile"]["id"] != expected["permissions"]
            or saved["approval_policy"] != expected["approvalPolicy"]
            or saved["approvals_reviewer"] != expected["approvalsReviewer"]
            or not same(saved["cwd"], c["cwd"])
            or policy["network"] != "restricted" or fs["type"] != "restricted"):
        return False
    cwd = Path(c["cwd"])
    roots = [Path(p.removeprefix("\\\\?\\")) for p in saved["runtime_workspace_roots"]]
    if (not cwd.is_absolute() or cwd.resolve() != cwd
            or roots.count(cwd) != 1 or len(roots) not in (1, 2)):
        return False
    for root in roots:
        if root != cwd:
            _, rel = _codex_child(root, "visualizations", home=home)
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
        if (c["verifiedProfile"] != settings.profile_name(c["cwd"])
                or (expected is not None and (expected["name"] != c["verifiedProfile"]
                                               or expected["cwd"] != c["cwd"]))
                or not _workspace_matches(c, meta)):
            return
        return "workspace:" + key(
            c["cid"],
            c["thread"],
            c["verifiedProfile"],
            stable_permission(permission),
            meta["runtime_workspace_roots"],
        )
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RuntimeError):
        return


def _feishu_text(items):
    return bool(items) and all(
        isinstance(item, dict) and item.get("type") == "text"
        and isinstance(item.get("text"), str) and item["text"].startswith("【飞书】")
        for item in items
    )


def same(a, b):
    return Path(str(a).removeprefix("\\\\?\\")).resolve() == Path(b).resolve()


def _adapter_acl(path):
    """Verify the launcher ACL with Windows' native API, even outside its venv."""
    import ctypes as ct
    from ctypes import wintypes as w

    adv = ct.WinDLL("advapi32", winmode=0x800)
    kernel = ct.WinDLL("kernel32", winmode=0x800)
    ptr, dword = ct.c_void_p, w.DWORD
    token, sd, owner, acl = ptr(), ptr(), ptr(), ptr()
    adv.GetNamedSecurityInfoW.restype = dword
    adv.GetNamedSecurityInfoW.argtypes = [
        w.LPCWSTR, dword, dword, ct.POINTER(ptr), ptr, ct.POINTER(ptr), ptr, ct.POINTER(ptr)
    ]
    adv.OpenProcessToken.argtypes = [w.HANDLE, dword, ct.POINTER(ptr)]
    adv.GetTokenInformation.argtypes = [w.HANDLE, ct.c_int, ptr, dword, ct.POINTER(dword)]
    adv.ConvertSidToStringSidW.argtypes = [ptr, ct.POINTER(w.LPWSTR)]
    adv.GetAce.argtypes = [ptr, dword, ct.POINTER(ptr)]
    kernel.LocalFree.argtypes = [ptr]
    kernel.LocalFree.restype = ptr
    kernel.CloseHandle.argtypes = [w.HANDLE]

    def sid_text(sid):
        text = w.LPWSTR()
        if not sid or not adv.ConvertSidToStringSidW(sid, ct.byref(text)):
            raise ValueError()
        try:
            return text.value
        finally:
            kernel.LocalFree(text)

    def token_sid(kind):
        size = dword()
        adv.GetTokenInformation(token, kind, None, 0, ct.byref(size))
        if not size.value:
            raise ValueError()
        data = ct.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, kind, data, size, ct.byref(size)):
            raise ValueError()
        return sid_text(ptr.from_buffer(data).value)

    try:
        # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION.
        if (adv.GetNamedSecurityInfoW(str(path), 1, 5, ct.byref(owner), None, ct.byref(acl),
                                      None, ct.byref(sd)) or not acl
                or not adv.OpenProcessToken(w.HANDLE(-1), 8, ct.byref(token))):
            raise ValueError()
        allowed = {token_sid(1), "S-1-5-18"}
        who = sid_text(owner)
        if who not in allowed and not (who == "S-1-5-32-544" and who == token_sid(4)):
            raise ValueError()
        # ACL.AceCount and ACCESS_ALLOWED_ACE.SidStart. Reject other ACE
        # layouts rather than treating a more complex grant as user-only.
        count = w.WORD.from_address(acl.value + 4).value
        if not count:
            raise ValueError()
        for index in range(count):
            ace = ptr()
            if (not adv.GetAce(acl, index, ct.byref(ace)) or not ace
                    or ct.c_ubyte.from_address(ace.value).value != 0
                    or sid_text(ace.value + 8) not in allowed):
                raise ValueError()
    finally:
        if sd:
            kernel.LocalFree(sd)
        if token:
            kernel.CloseHandle(token)


def _private_adapter_path(path, *, directory=False):
    import stat

    info = path.lstat()
    if (path.resolve(strict=True) != path or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if directory else
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise ValueError()
    _adapter_acl(path)


def _verified_route(home, provider):
    """Match the installed shared backend to the active configuration before sending any input."""
    from shared_install import route_id
    folder = Path(os.environ["LOCALAPPDATA"]) / "BanziCommunityShared" / "current"
    path = folder / "desktop.json"
    try:
        _private_adapter_path(path)
        if path.stat().st_size > 16384:
            return False
        metadata = json.loads(path.read_bytes())
        if Path(metadata["home"]) != home or Path(metadata["host"]) != folder.parent.parent / "BanziCommunity":
            return False
        # A still running .100 server is always a ChatGPT server.
        if metadata.get("version") == "0.2.0-alpha.100" and "provider" not in metadata:
            return provider is None
        return (metadata["provider"] == ("banzi_api" if provider else "openai")
                and metadata["route"] == route_id(provider, home))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        return False


def _shared_adapter():
    """No active desktop means native stdio. A broken active install must fail closed."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    base = Path(local) / ("BanziSharedDesktop" if settings.desktop() else "BanziCommunityShared")
    folder = base / "current"
    descriptor, active = folder / "descriptor.json", folder / "active.dpapi"
    script = folder / "transport.py"
    try:
        if not folder.is_absolute() or not re.fullmatch("[a-zA-Z]:", folder.drive):
            raise ValueError()
        try:
            active.lstat()
        except FileNotFoundError:
            return None
        for path in (base, folder):
            _private_adapter_path(path, directory=True)
        for path in (descriptor, active, script):
            _private_adapter_path(path)
        if descriptor.stat().st_size > 16384:
            raise ValueError()
        cfg = json.loads(descriptor.read_text("utf-8"))
        if (type(cfg.get("version")) is not int or cfg["version"] != 1
                or set(cfg) != {"version", "python", "transport_sha256", "python_sha256"}
                or hashlib.sha256(script.read_bytes()).hexdigest() != cfg["transport_sha256"]):
            raise ValueError()
        exe = Path(cfg["python"])
        if (not exe.is_absolute() or not re.fullmatch("[a-zA-Z]:", exe.drive)
                or exe.name.lower() != "python.exe" or exe.resolve(strict=True) != exe
                or not exe.is_file() or exe.is_symlink()
                or hashlib.sha256(exe.read_bytes()).hexdigest() != cfg["python_sha256"]):
            raise ValueError()
        return (str(exe), "-I", "-B", "-X", "utf8", str(script))
    except Exception as exc:
        raise Rejected("Unverified desktop transport") from exc


def _shared_binding(root, c):
    # The dispatcher resolves base, dialog, delegation and continuation IDs.
    # Bind its exact verified target, never a name, prefix or latest thread.
    mid, tid = c.get("member"), c.get("thread")
    dialog, original = c.get("dialog", ""), c.get("continuedFrom")
    project, cwd = c.get("project"), c.get("cwd")
    valid_id = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
    if (c.get("uid") != "owner" or c.get("group") or c.get("verifiedProfile") is not None
            or (sys.platform == "darwin" and c.get("internalHelp"))
            or c.get("archived") or not isinstance(mid, str) or not re.fullmatch("[A-Za-z0-9_-]{1,128}", mid)
            or c.get("cid") != "owner:" + mid
            or not isinstance(tid, str) or not re.fullmatch(valid_id, tid)
            or not isinstance(project, str) or not project.strip()
            or not isinstance(dialog, str) or (dialog and not re.fullmatch("[a-f0-9]{32}", dialog))
            or (original is not None and (not isinstance(original, str) or original == tid
                                        or not re.fullmatch(valid_id, original)))
            or not isinstance(cwd, str) or not root.is_absolute()
            or Path(cwd) != root / "项目" / "班长" / mid
            or (not settings.desktop() and project != "local-" + key(str(Path(cwd).parent)))
            or not Path(cwd).is_dir() or Path(cwd).resolve() != Path(cwd)):
        raise Rejected("Unverified desktop writer binding")
    return tid, mid, project, cwd, dialog, original


def in_progress(turn):
    # A reader in another process projects a running Desktop turn as an
    # interruption with no completion timestamp until its writer commits.
    return turn["status"] == "inProgress" or (
        turn["status"] == "interrupted"
        and "completedAt" in turn
        and turn["completedAt"] is None
        and not turn.get("error")
    )


def _idle_history(turns):
    """Check the full, oldest-first thread/read history without dropping any items."""
    if not isinstance(turns, list):
        return False
    seen = set()
    for row in reversed(turns):
        if not isinstance(row, dict):
            return False
        tid, status, end = row.get("id"), row.get("status"), row.get("completedAt")
        if (not isinstance(tid, str) or not tid.strip() or tid in seen
                or status not in ("completed", "interrupted", "failed")):
            return False
        # An undated interruption can survive a later committed turn. The
        # newest turn must itself have a confirmed end before this exception.
        if not (seen and status == "interrupted" and end is None):
            if type(end) is not int or end <= 0:
                return False
        seen.add(tid)
    return True


def _history_signature(turns):
    return [(row["id"], row["status"], row.get("completedAt"),
             [key(i["type"], i.get("clientId") or i.get("id"), i.get("content"),
                  i.get("text"), i.get("phase")) for i in row["items"]
              if i["type"] in ("userMessage", "agentMessage")]) for row in turns]


def _disconnected_input(turn, expected):
    """Confirm a failed transport with exactly the original input and no work."""
    error, items = turn.get("error"), turn.get("items")
    if (turn.get("status") != "failed" or not isinstance(error, dict)
            or turn.get("willRetry") or error.get("willRetry")
            or not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict)
            or items[0].get("type") != "userMessage"):
        return False
    info = error.get("codexErrorInfo")
    if isinstance(info, dict) and len(info) == 1:
        info = next(iter(info))
    # Some CLI builds classify a closed response stream as "other".
    if info not in ("responseStreamDisconnected", "responseStreamConnectionFailed"):
        message = error.get("message")
        if (info != "other" or not isinstance(message, str)
                or not message.startswith("stream disconnected before completion: ")):
            return False
    client, digest = expected
    item = items[0]
    parts = item.get("content")
    return bool(client and digest and (item.get("clientId") or item.get("id")) == client
                and isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict)
                and parts[0].get("type") == "text" and isinstance(parts[0].get("text"), str)
                and key(parts[0]["text"]) == digest)


def _unique_queued_input(path, tid, turn_id, expected):
    """Prove the queued input occurs on the disconnected turn only, even after a steer attempt."""
    client, digest = expected
    if not isinstance(client, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", client):
        return False
    # The app server persists UserMessage.client_id on the item_completed
    # event. Avoid loading earlier full turns (which may include huge data URIs).
    needle = b'"' + client.encode("ascii") + b'"'
    seen = False
    with path.open("rb") as stream:
        tail = b""
        while chunk := stream.readline(256 * 1024):
            line = tail + chunk
            if needle in line:
                if seen or tail or not chunk.endswith(b"\n"):
                    return False
                row = json.loads(chunk)
                event = row.get("payload")
                if (row.get("type") != "event_msg" or event.get("type") != "item_completed"
                        or event.get("thread_id") != tid or event.get("turn_id") != turn_id):
                    return False
                item = event.get("item")
                parts = item.get("content")
                if (item.get("type") != "UserMessage" or item.get("client_id") != client
                        or not isinstance(parts, list) or len(parts) != 1 or parts[0].get("type") != "text"
                        or not isinstance(parts[0].get("text"), str) or key(parts[0]["text"]) != digest):
                    return False
                seen = True
            tail = b"" if chunk.endswith(b"\n") else chunk[1-len(needle):]
    return seen and not tail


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


# The RPC reader must never wait for a chat reply or interpret chat as approval.
# Only fixed codes can enter a job. A non-secret question stays in memory until
# the dispatcher can match its turn and user, even if the writer just exited.
_APPROVAL_ACTIONS = {
    "command": "command", "execve": "command", "writeStdin": "command",
    "applyPatch": "file", "networkAccess": "network", "mcpToolCall": "tool",
    "requestPermissions": "permissions",
}


def _business_question(params):
    # Use the same user-facing shape as async final messages. Never copy an
    # MCP form, tool arguments, secret fields or an implicit default choice.
    rows = params.get("questions")
    item = params.get("itemId")
    if not isinstance(item, str) or not item or not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        return None
    questions = []
    for row in rows:
        if not isinstance(row, dict) or row.get("isSecret", False) is not False:
            return None
        title = row.get("question")
        options = row.get("options")
        if options is None:
            options = []
        if (not isinstance(title, str) or not title.strip() or len(title) > 2000
                or not isinstance(options, list) or len(options) > 20):
            return None
        labels = []
        for opt in options:
            label = opt.get("label") if isinstance(opt, dict) else None
            if not isinstance(label, str) or not label.strip() or len(label) > 400:
                return None
            labels.append(label.strip())
        questions.append(dict(title=title.strip(), options=labels))
    if sum(len(q["title"]) + sum(map(len, q["options"])) for q in questions) > 6000:
        return None
    return dict(type="agentMessage", id=item, phase="final_answer", delivery="async",
                questions=questions)


class _TurnFeedback:
    def __init__(self):
        self.lock = threading.Lock()
        self.rows = {}

    def add(self, thread, turn, code, question, client):
        with self.lock:
            row = self.rows.setdefault((thread, turn), {})
            if code:
                row.setdefault("reviews", set()).add(code)
            if code == "input:private":
                row.pop("questions", None)
            if question and client:
                questions = row.setdefault("questions", {})
                questions[question["id"]] = (client, question)
                if len(questions) > 8:
                    questions.pop(next(iter(questions)))
            if len(self.rows) > 256:
                self.rows.pop(next(iter(self.rows)))

    def read(self, thread, turn):
        with self.lock:
            row = self.rows.get((thread, turn), {})
            return sorted(row.get("reviews", ())), list(row.get("questions", {}).values())


class _WriterApprovals:
    """One writer's live server requests. No secrets or decisions are persisted.

    The owner of this pipe is the only client that can answer its server RPC.
    All state changes use the existing writer lock. The DM service registers
    and invalidates tickets in memory; it must not do I/O on the reader thread.
    """

    def __init__(self, api, bridge, chat):
        self.api, self.bridge, self.chat = api, bridge, dict(chat)
        self.pending = {}
        self.seen = set()
        self.files = {}
        self.queue_turn = None
        self.starting = False

    def _matches(self, p, params):
        return (p is not None and self.api.proc is p and self.api.closing is not p
                and isinstance(params, dict) and self.chat["thread"]
                and params.get("threadId") == self.chat["thread"])

    def _live(self, p, params):
        api = self.api
        turn = params["turnId"]
        return (self._matches(p, params) and p.poll() is None
                and api.resumed == self.chat["thread"]
                and turn == (api.turn or (api.started if api.pending_client else None))
                and api.started in (None, turn) and api.completed != turn)

    def _drop(self, rid):
        ticket = self.pending.pop(rid)
        if cancel := ticket.get("cancel"):
            cancel()

    def clear(self):
        for rid in list(self.pending):
            self._drop(rid)
        self.files.clear()
        self.seen.clear()
        self.queue_turn = None

    def _answer(self, ticket, result):
        p, req = ticket["proc"], ticket["request"]
        rid = req["id"]
        with self.api.lock:
            if self.pending.get(rid) is not ticket:
                return False
            self._drop(rid)
            if not self._live(p, req["params"]):
                return False
            try:
                if req["method"] == "item/permissions/requestApproval":
                    valid = (isinstance(result, dict) and result.get("scope") == "turn"
                             and set(result) == {"permissions", "scope"}
                             and result["permissions"] in ({}, req["params"].get("permissions")))
                else:
                    valid = (result in ({"decision": "accept"}, {"decision": "decline"},
                                        {"decision": "cancel"}))
                if not valid:
                    reply = self.api._unsupported(
                        p, req, ticket["action"], outcome="unconfirmed" if "cancel" in ticket else "interactive"
                    )
                else:
                    reply = dict(id=rid, result=result)
                self.api._write(p, reply)
                return True
            except Unknown:
                # Never retry an uncertain write, even on the same process.
                return False

    def _offer(self, ticket, *, verified=True):
        req = ticket["request"]
        params, rid = req["params"], req["id"]
        p = ticket["proc"]
        if not verified or not self._live(p, params):
            # A mismatched receipt cannot authorize a DM. Release the
            # unsupported RPC without ever writing to a replacement process.
            self._drop(rid)
            if self._matches(p, params) and p.poll() is None:
                self.api._write(p, self.api._unsupported(p, req, ticket["action"]))
            return
        item = self.files.get((params["turnId"], params["itemId"]))
        try:
            import plan_reports as approval_dm
            cancel = approval_dm.defer(self.bridge, self.chat, req, item,
                                       lambda result: self._answer(ticket, result))
        except Exception:
            # Never echo operation details from an exception.
            cancel = None
        if not callable(cancel):
            self._answer(ticket, None)
        elif self.pending.get(rid) is ticket:
            ticket["cancel"] = cancel
        else:
            cancel()

    def request(self, p, req, action):
        params, rid = req["params"], req["id"]
        if (req["method"] not in ("item/commandExecution/requestApproval",
                                  "item/fileChange/requestApproval",
                                  "item/permissions/requestApproval")
                or type(rid) not in (int, str)
                or params.get("kind", "command") not in ("command", "humanCommand", "writeStdin")
                or (params.get("approvalId") is not None and not isinstance(params["approvalId"], str))
                or not all(isinstance(params.get(k), str) and params[k].strip()
                           for k in ("threadId", "turnId", "itemId"))):
            return False
        with self.api.lock:
            if not self._matches(p, params):
                return False
            if rid in self.pending:
                self._drop(rid)
                return False
            # Requests can overtake the resume or turn/start receipt. No DM
            # until the returned workspace and exact turn have been checked.
            hold = self.starting or getattr(self.api, "_resuming_queue", None)
            if not hold and not self._live(p, params):
                return False
            identity = (params["turnId"], params["itemId"], req["method"],
                        params.get("kind", "command"), params.get("approvalId"))
            if identity in self.seen:
                return False
            self.seen.add(identity)
            ticket = dict(proc=p, request=req, action=action)
            self.pending[rid] = ticket
            if not hold:
                self._offer(ticket)
            return True

    def flush(self, *, verified=True):
        self.starting = False
        if self.queue_turn and not self.api.started:
            self.api.started = self.queue_turn
        self.queue_turn = None
        for ticket in list(self.pending.values()):
            if "cancel" not in ticket:
                self._offer(ticket, verified=verified)

    def notice(self, p, method, params):
        with self.api.lock:
            if not self._matches(p, params):
                return
            if method == "serverRequest/resolved":
                rid = params.get("requestId")
                if type(rid) in (int, str) and rid in self.pending:
                    self._drop(rid)
                return
            if method in ("turn/started", "turn/completed"):
                row = params.get("turn")
                turn = row.get("id") if isinstance(row, dict) else None
                if not isinstance(turn, str) or not turn:
                    return
                if method == "turn/started" and getattr(self.api, "_resuming_queue", None):
                    self.queue_turn = turn
                if method == "turn/completed" and turn == self.queue_turn:
                    self.queue_turn = None
                def keep(other):
                    return other == turn if method == "turn/started" else other != turn
                for rid, ticket in list(self.pending.items()):
                    if not keep(ticket["request"]["params"]["turnId"]):
                        self._drop(rid)
                self.files = {k: v for k, v in self.files.items() if keep(k[0])}
                return
            item = params.get("item")
            iid = item.get("id") if isinstance(item, dict) else params.get("itemId")
            turn = params.get("turnId")
            if not all(isinstance(k, str) and k for k in (iid, turn)):
                return
            key = (turn, iid)
            if method == "item/started" and isinstance(item, dict) and item.get("type") == "fileChange":
                self.files[key] = item
            if method == "item/fileChange/patchUpdated" and key in self.files:
                if self.files[key].get("changes") == params.get("changes"):
                    return
                self.files[key] = dict(self.files[key], changes=params.get("changes"))
            elif method == "item/completed":
                self.files.pop(key, None)
            else:
                return
            for rid, ticket in list(self.pending.items()):
                args = ticket["request"]["params"]
                if (args["turnId"], args["itemId"]) == key:
                    if method == "item/completed":
                        self._drop(rid)
                    else:
                        # The reviewed diff no longer describes this action.
                        self._answer(ticket, None)


class _Connection:
    # Kept off __init__ so a hot-loaded writer can also run on an older host.
    _shared = None
    _shared_argv = None
    _mac_pin = None
    _mac_context = None
    _shared_started = False
    _shared_project = None

    def _can_share(self):
        if settings.desktop():
            return True
        from shared_install import eligible

        return eligible(self.root) is not None

    def _verify_shared_project(self, thread, *, reading=False):
        # The local-* grouping key is not a Codex project ID. Pin the
        # server's own project (including no project) on the first verified
        # read; never assign, create, or silently switch it during resume.
        project = thread.get("projectId")
        if settings.desktop():
            if project != self._shared[2]:
                raise Rejected("Desktop project mismatch")
            return
        if project is not None and (not isinstance(project, str) or not project.strip()
                                    or project == self._shared[2]):
            raise Rejected("Invalid conversation project")
        if self._shared_project is None and reading:
            self._shared_project = (project,)
        if self._shared_project != (project,):
            raise Rejected("Conversation project changed")

    def _prepare_writer(self, m, c):
        # A live process, including a pre-upgrade independent one, owns its
        # transport until the normal completion/receipt watcher releases it.
        if self._shared is None:
            if (self.proc is not None or self.resumed or self.executable or self.shared_reader
                    or self.guest or self.profile
                    or c.get("uid") != "owner" or c.get("group")):
                return
            if sys.platform == "darwin":
                if settings.desktop() or c.get("internalHelp") or not self._can_share():
                    return
                # Keep stdio while the original desktop is still in use. An
                # unverified or changing published endpoint must fail closed.
                try:
                    from provider_config import active, execution_home
                    from shared_mac_route import select

                    endpoint = select(execution_home(self._home()), active(), optional=True)
                    if endpoint is None:
                        return
                    argv, self._mac_pin = endpoint
                except Exception:
                    raise Rejected(tr("Mac 共享服务尚未核验，未发送。", "Mac desktop unavailable. Nothing sent.")) from None
            else:
                if os.name != "nt" or not self._can_share():
                    return
                argv = _shared_adapter()
                if not argv:
                    return
                if not settings.desktop():
                    from provider_config import active, execution_home
                    if not _verified_route(execution_home(self._home()), active()):
                        raise Rejected(tr("共享服务配置与当前 Codex 不一致，未发送。", "Shared provider mismatch. Nothing sent."))
            self._shared = _shared_binding(self.root, c)
            self._shared_argv = (*argv, "--thread", self._shared[0])
        if (self._shared != _shared_binding(self.root, c) or m.get("id") != self._shared[1]
                or m.get("ready") is not True or m.get("retired")):
            raise Rejected("Desktop writer identity mismatch")
        if self._mac_pin and not self._shared_started:
            self._mac_context = (m, c)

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

    def _feedback_event(self, p, params, code=None, question=None, *, legacy=False):
        feedback = getattr(self, "_feedback", None)
        if feedback is None or not isinstance(params, dict):
            return
        with self.lock:
            tid = params.get("conversationId" if legacy else "threadId")
            current = self.turn or self.started
            turn = current if legacy else params.get("turnId")
            if self.proc is not p or not tid or not isinstance(turn, str) or not turn:
                return
            if getattr(self, "_resuming_queue", None) == tid:
                # Resume can drain the queue before sending its own receipt.
                # Quarantine these events until the workspace has been verified.
                if len(self._early_feedback) < 32:
                    self._early_feedback.append((tid, turn, code, question, self.pending_client))
                return
            if (tid != self.resumed or (current != turn and (current or not self.pending_client))
                    or self.started not in (None, turn) or self.completed == turn):
                return
            client = (getattr(self, "_input_client", None) if self.turn else None) or self.pending_client
            feedback.add(tid, turn, code, question, client)

    def _respond(self, p, request):
        if self._shared:
            # The desktop owns its server requests, including approvals.
            return None
        method, rid = request["method"], request["id"]
        params = request.get("params")
        if not isinstance(params, dict):
            return dict(id=rid, error=dict(code=-32602, message="Invalid request parameters"))
        if method == "item/tool/requestUserInput":
            # No selection has been made. The real reply follows as a normal
            # user message on this thread, never as a tool authorization.
            question = _business_question(params)
            self._feedback_event(p, params, None if question else "input:private", question)
            return dict(id=rid, result=dict(answers={}))
        # Only an explicit, still-live server request may await a human.
        # An auto review notification is never an approval request.
        action = {
            "item/commandExecution/requestApproval": "command",
            "item/fileChange/requestApproval": "file",
            "item/permissions/requestApproval": "permissions",
            "mcpServer/elicitation/request": "tool",
            "execCommandApproval": "command",
            "applyPatchApproval": "file",
        }.get(method)
        approvals = getattr(self, "_approvals", None)
        if approvals and approvals.request(p, request, action):
            return None
        return self._unsupported(p, request, action)

    def _unsupported(self, p, request, action, *, outcome="interactive"):
        method, rid, params = request["method"], request["id"], request["params"]
        if action:
            if action == "command" and params.get("networkApprovalContext") is not None:
                action = "network"
            self._feedback_event(p, params, action + ":" + outcome,
                                 legacy=method in ("execCommandApproval", "applyPatchApproval"))
        return dict(id=rid, error=dict(code=-32601, message="Unsupported Codex server request"))

    def _notice(self, p, o):
        method = o.get("method")
        params = o.get("params")
        if self._shared and (self.proc is not p or self.closing is p
                             or not isinstance(params, dict) or params.get("threadId") != self._shared[0]):
            return
        if method in ("error", "item/started", "item/completed", "item/agentMessage/delta",
                      "item/reasoning/summaryTextDelta", "item/commandExecution/outputDelta") and isinstance(params, dict):
            with self.lock:
                turn = params.get("turnId")
                retry = method == "error" and params.get("willRetry") is True
                item = params.get("item")
                progress = method not in ("error", "item/started", "item/completed") or (
                    isinstance(item, dict) and item.get("type") not in (None, "userMessage"))
                if ((retry or progress) and self.proc is p and self.resumed
                        and self.resumed == params.get("threadId") and turn
                        and turn == (self.started or self.turn) and self.completed != turn):
                    old = getattr(self, "_transport", {})
                    retries = old.get("retries", 0) if old.get("turn") == turn else 0
                    self._transport = dict(turn=turn, retries=retries + int(retry),
                                           phase="retrying" if retry else "running", at=int(time.time()))
        approvals = getattr(self, "_approvals", None)
        if approvals and method in ("item/started", "item/completed", "item/fileChange/patchUpdated",
                                    "serverRequest/resolved"):
            approvals.notice(p, method, o.get("params"))
        if method == "item/autoApprovalReview/completed":
            params = o.get("params")
            if isinstance(params, dict):
                action, review = params.get("action"), params.get("review")
                status = review.get("status") if isinstance(review, dict) else None
                kind = action.get("type") if isinstance(action, dict) else None
                if status in ("denied", "timedOut", "aborted"):
                    category = _APPROVAL_ACTIONS.get(kind, "permissions") if isinstance(kind, str) else "permissions"
                    self._feedback_event(p, params, category + ":" + status)
            return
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
            if approvals:
                approvals.notice(p, method, params)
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
                    reply = self._respond(p, o)
                    if reply is not None:
                        self._write(p, reply)
                    continue
                q = self.wait.get(o["id"])
                if q:
                    q.put(o)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, Unknown):
            # Do not log malformed protocol lines. They may contain user data.
            pass
        finally:
            with self.lock:
                if self.proc is p and (approvals := getattr(self, "_approvals", None)):
                    approvals.clear()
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
            if self._shared:
                if self._shared_started:
                    raise Unknown("Desktop transport disconnected")
                if self.guest or self.shared_reader or not self._shared_argv or not self._can_share():
                    raise Rejected("Desktop writer unavailable")
                self._shared_started = True
            home = None if desktop else self._home()
            exe = self._shared_argv[0] if self._shared else codex_executable()
            if running:
                self.close()
            self.resumed = None
            self.started = None
            self.completed = None
            args = list(self._shared_argv) if self._shared else [exe, "app-server", "--listen", "stdio://"]
            local = None
            provider = None
            if not desktop:
                from provider_config import active, execution_home

                local = execution_home(home)
                provider = active()
            if self.guest and not desktop and self.profile:
                from isolation import runtime

                runtime(self.profile, self.root)
            if self.guest and (not self.profile or self.profile.get("cwd") != str(self.root)
                               or self.profile.get("name") != settings.profile_name(self.root)):
                raise Rejected(tr("工作环境尚未核验", "Unverified workspace."))
            if self._shared:
                # The adapter needs only process startup variables,
                # never an API key or flags meant for a local Codex CLI.
                env = {k: v for k, v in os.environ.items() if k.upper() in {
                    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PATH",
                    "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "PROGRAMFILES",
                    "PROGRAMDATA", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
                }}
                if self._mac_pin:
                    from shared_mac_route import PIN

                    env.update(HOME=str(Path.home()))
                    env[PIN] = self._mac_pin
            elif desktop:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().startswith(("STUDIO_", "BANZI_", "CODEX_THREAD"))
                }
            else:
                # Only the Codex child uses the selected session. Keep the
                # installation, conversation roots and permission checks intact.
                if local is not None or provider:
                    args.extend(["-c", "features.hooks=false", "-c", "notify=[]"])
                    if not provider:
                        args.extend(["-c", 'model_provider="openai"'])
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().startswith(("BANZI_", "CODEX_", "OPENAI_"))
                }
                env = {k: v for k, v in env.items()
                       if not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}
                env["CODEX_HOME"] = str(local or home)
                if provider:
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

            # Only the first initialize RPC may be repeated on a Mac adapter.
            # Once acknowledged, even config/read must not open a new socket.
            context, self._mac_context = self._mac_context, None
            delays = (0.6, 1.5)
            for attempt in range(len(delays) + 1):
                try:
                    p = spawn()
                except FileNotFoundError:
                    if self._shared:
                        raise Rejected("Desktop transport unavailable")
                    updated = codex_executable()
                    if updated == exe:
                        raise
                    args[0] = exe = updated
                    p = spawn()
                self.proc = p
                self.executable = None if self._shared else exe
                threading.Thread(target=self._read, args=(p,), daemon=True).start()
                initializing = True
                try:
                    self.call(
                        "initialize",
                        clientInfo=dict(
                            name="banzi" if desktop else "banzi_community", version=VERSION
                        ),
                        capabilities=self._capabilities(),
                    )
                    initializing = False
                    self._write(p, dict(method="initialized", params={}))
                    if local:
                        # Reusing the user's sign-in must not start unrelated hooks.
                        cfg = self.call("config/read", includeLayers=False)["config"]
                        if self._shared and (cfg.get("features", {}).get("hooks") is not False
                                             or cfg.get("notify") is not False):
                            raise Rejected("Desktop hooks unavailable")
                        if (cfg.get("features") or {}).get("hooks") or cfg.get("notify"):
                            raise Rejected(tr(
                                "无法关闭本机 Codex 自动脚本。", "Could not disable local Codex hooks."
                            ))
                    return
                except Exception as exc:
                    self.close()
                    if not initializing or not self._mac_pin or not isinstance(exc, Unknown):
                        raise
                    if attempt == len(delays):
                        raise Rejected(tr("Mac 共享服务连接中断，未发送。",
                                          "Mac desktop disconnected. Nothing sent.")) from None
                    time.sleep(delays[attempt])
                    try:
                        from shared_mac_route import select

                        # Revalidate the exact caller's binding here. Each new
                        # handshake also checks the live store at the gateway.
                        self._prepare_writer(*context)
                        if (not self._can_share() or active() != provider
                                or execution_home(self._home()) != local
                                or select(local, provider) != (self._shared_argv[:-2], self._mac_pin)):
                            raise ValueError()
                    except Exception:
                        raise Rejected(tr("Mac 共享服务已变更，未发送。",
                                          "Mac desktop changed. Nothing sent.")) from None

    def _capabilities(self):
        caps = dict(experimentalApi=True)
        if not self._shared and not self.shared_reader and getattr(self, "_approvals", None):
            caps["requiredHumanApproval"] = True
        return caps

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
            if approvals := getattr(self, "_approvals", None):
                approvals.clear()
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
        if self._shared and method != "initialize":
            if method == "config/read":
                # The gateway exposes only the two hook-state booleans once,
                # before the first standalone thread read.
                if (settings.desktop() or self._shared_project is not None
                        or set(params) != {"includeLayers"} or params["includeLayers"] is not False):
                    raise Rejected("Desktop configuration unavailable")
            elif params.get("threadId") != self._shared[0] or method not in (
                    "thread/read", "thread/turns/list", "thread/queue/list",
                    "thread/resume", "turn/start", "turn/steer"):
                raise Rejected("Desktop RPC outside bound conversation")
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
                if self._shared:
                    # OtherWriter and Busy trigger queue/fork or steer retries
                    # on the ordinary stdio path. Never replay on this path.
                    raise Rejected(method + " rejected by desktop")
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
            result = o["result"]
            if self._shared and method == "turn/start":
                turn = result.get("turn") if isinstance(result, dict) else None
                tid = turn.get("id") if isinstance(turn, dict) else None
                if (not isinstance(tid, str) or not tid.strip() or self.started not in (None, tid)
                        or any(k in row and row[k] != params[k] for row in (result, turn)
                               for k in ("threadId", "clientUserMessageId"))):
                    raise Unknown("Unconfirmed desktop turn")
            return result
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
        if self._shared and self._shared != _shared_binding(self.root, c):
            raise Rejected("Desktop conversation changed")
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
        if self._shared and not settings.desktop():
            # Match the isolated CLI's local-session overrides on this
            # conversation without changing global desktop preferences.
            from provider_config import active
            cfg.update({"model_provider": "banzi_api" if active() else "openai",
                        "features.hooks": False, "notify": []})
        if self.guest:
            if c.get("uid") in (None, "owner") or not c.get("verifiedProfile"):
                raise Rejected(tr("班友工作环境尚未核验", "Unverified teammate workspace."))
            cfg.update({"features.memories": False, "memories.use_memories": False, "memories.generate_memories": False})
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

    def create(self, m, c, *, fresh_from=None):
        args = self.config(m, c)
        if settings.desktop():
            args["projectId"] = c["project"]
        elif fresh_from is not None and fresh_from.get("projectId") is not None:
            # Standalone chats can already belong to a Codex project. The
            # local Banzi grouping key is not that server-issued project ID.
            project = fresh_from["projectId"]
            if (not isinstance(project, str) or not project.strip()
                    or fresh_from.get("id") != c["thread"] or not same(fresh_from["cwd"], c["cwd"])):
                raise Rejected()
            args["projectId"] = project
        response = self.call(
            "thread/start", ephemeral=False, allowProviderModelFallback=False, **args
        )
        self.verify(response, c)
        t = response["thread"]
        if not same(t["cwd"], c["cwd"]):
            raise Rejected(tr("工作目录不匹配", "Working directory mismatch."))
        tid = t["id"]
        name = m["name"]
        if fresh_from is not None:
            from dialogs import continued_name

            # Reject a stale start receipt before writing metadata to any thread.
            if (not isinstance(tid, str) or not tid.strip() or tid == fresh_from["id"]
                    or t.get("forkedFromId") or t.get("attachedToThreadId")
                    or t.get("turns") != [] or t.get("canAcceptDirectInput") is False
                    or response.get("model", args["model"]) != args["model"]
                    or (not settings.desktop() and t.get("projectId") != fresh_from.get("projectId"))):
                raise Rejected()
            name = continued_name(name, tid)
        if settings.desktop():
            if not t.get("projectId"):
                self.call(
                    "thread/metadata/update", threadId=tid, projectId=c["project"]
                )
            elif t["projectId"] != c["project"]:
                raise Rejected(tr("项目归属待核", "Project ownership mismatch."))
        self.call("thread/name/set", threadId=tid, name=name)
        self.call(
            "thread/settings/update", threadId=tid, **_model_args(m)
        )
        return tid

    def verify(self, r, c):
        want = thread_permissions(c, self.guest)
        sandbox = r.get("sandbox") or {}
        roots = r.get("runtimeWorkspaceRoots") or []
        if self._shared:
            self._scope(c)
            thread = r.get("thread") or {}
            if (thread.get("id") != self._shared[0]
                    or not same(thread.get("cwd"), c["cwd"]) or thread.get("archived")
                    or thread.get("attachedToThreadId") or thread.get("parentThreadId") or thread.get("ephemeral")
                    or thread.get("canAcceptDirectInput") is False):
                raise Rejected("Unverified desktop conversation")
            self._verify_shared_project(thread)
            if isinstance(roots, list) and len(roots) == 2:
                # Only Desktop's own visualizations/<date>/<thread> is a
                # permissible second root. Pin the saved policy as well.
                try:
                    home = _sessions(self).parent
                    pv, rel = _codex_child(Path(roots[1].removeprefix("\\\\?\\")), "visualizations", home=home)
                    session, _ = _codex_child(Path(thread["path"].removeprefix("\\\\?\\")), "sessions", home=home)
                    if (not session.name.endswith(c["thread"] + ".jsonl") or not session.is_file()
                            or not same(roots[0], c["cwd"]) or not pv.is_dir()
                            or len(rel.parts) != 4 or rel.name != c["thread"]
                            or not re.fullmatch(r"\d{4}/\d{2}/\d{2}", rel.parent.as_posix())):
                        raise ValueError()
                    saved = latest_desktop_settings(session)
                    expected = saved["runtime_workspace_roots"]
                    if (len(expected) != 2 or not same(expected[0], c["cwd"]) or not same(expected[1], pv)
                            or saved["model"] != r["model"] or not _workspace_matches(c, saved, home=home)):
                        raise ValueError()
                    roots = roots[:1]
                    sandbox = dict(sandbox, writableRoots=[
                        p for p in sandbox.get("writableRoots", []) if not same(p, pv)])
                except (KeyError, TypeError, ValueError, AttributeError, OSError, RuntimeError) as exc:
                    raise Rejected("Unverified desktop workspace") from exc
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
        ):
            raise Rejected(tr("权限配置未加载", "Codex permission policy not applied."))

    def read(self, c, full=True):
        self._scope(c)
        t = self.call("thread/read", threadId=c["thread"], includeTurns=full)["thread"]
        if (
            t["id"] != c["thread"]
            or not same(t["cwd"], c["cwd"])
            or (settings.desktop() and t.get("projectId") != c["project"])
            or (self._shared and (t.get("archived") or t.get("attachedToThreadId") or t.get("ephemeral")
                                  or t.get("parentThreadId")
                                  or t.get("canAcceptDirectInput") is False))
        ):
            raise Rejected(tr("原对话归属不符", "Conversation ownership mismatch."))
        if self._shared:
            self._verify_shared_project(t, reading=True)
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
        # Idle-only fresh and delegated sends may enter from an older
        # host's unbound send_fresh. Archive readers are already connected.
        if only_idle and not getattr(self._history, "process", None):
            self._prepare_writer(m, c)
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

    def _require_idle(self, c, thread, *, require_cursor=False):
        if (thread.get("status") or {}).get("type") not in ("idle", "notLoaded"):
            raise Busy()
        # An empty first page with a cursor does not prove the queue is empty.
        page = self.call("thread/queue/list", threadId=c["thread"], limit=1, cursor=None)
        if (not isinstance(page, dict) or page.get("data") != []
                or (require_cursor and "nextCursor" not in page)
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
                if self._shared:
                    raise Rejected("Unable to verify desktop collaboration") from error
                # Read checks may be retried. No turn/start has been issued yet.
                raise Busy() from error
            turns = thread["turns"]
            if (any(t["status"] not in ("completed", "failed", "interrupted") for t in turns)
                    or (turns and in_progress(turns[-1]))):
                raise Busy()
            if find_turn(turns, dict(client=client_id)):
                raise Unknown(tr("请核对原协作轮次", "Reconcile the original collaboration."))
            opts = dict(input=payload, threadId=c["thread"], clientUserMessageId=client_id)
            return _Connection._start_verified(self, m, opts, prior={t["id"] for t in turns})

    def send_fresh(self, m, c, payload, client_id):
        """Reserve the empty successor and submit its first turn, without steering."""
        with self.history_process():
            try:
                self.resume(m, c, only_idle=True)
                thread = self.read(c)
                self._require_idle(c, thread)
                if (thread.get("turns") != [] or thread.get("forkedFromId")
                        or thread.get("attachedToThreadId") or thread.get("nextCursor")
                        or thread.get("canAcceptDirectInput") is False):
                    raise Rejected()
            except Exception as exc:
                # No input was sent. Even an active desktop writer cannot
                # redirect this request to its queue or to a second fork.
                raise Rejected("Fresh conversation unavailable") from exc
            opts = dict(input=payload, threadId=c["thread"], clientUserMessageId=client_id)
            try:
                # Use the strict receipt checks in the host's start protocol.
                # This remains a normal message for approvals and follow-ups.
                result = _Connection._start_verified(self, m, opts, prior=set())
                self._input_client = client_id
                return result
            except Rejected as exc:
                raise Rejected("Fresh submission refused") from exc
            except Exception as exc:
                raise Unknown("Unconfirmed fresh submission") from exc
            finally:
                self.collaboration = None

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
        # The dispatcher also reuses the turn decision with a transportless
        # writer. Only native connections own a desktop/stdio transport.
        if isinstance(self, _Connection):
            self._prepare_writer(m, c)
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
                raise SteerDeclined(active)
            self.turn = active
            try:
                o = self.call("turn/steer", expectedTurnId=active, **opts)
            except Busy:
                # Only retry a definitive negative reply. A lost acknowledgement
                # is reconciled by the dispatcher and must never trigger a replay.
                previous = active
                continue
            if (o.get("turnId") != active or o.get("threadId", c["thread"]) != c["thread"]
                    or o.get("clientUserMessageId", client_id) != client_id):
                raise Unknown(tr("插话状态不明", "Message insertion not confirmed."))
            self._input_client = client_id
            return active, "插话"
        else:
            raise Busy()
        receipt = _Connection._start_verified(self, m, opts)
        self._input_client = client_id
        return receipt

    def _start_verified(self, m, opts, *, prior=None):
        approvals = getattr(self, "_approvals", None)
        if not approvals:
            return self._start_turn(m, opts, prior=prior)
        with self.lock:
            approvals.starting = True
        verified = False
        try:
            receipt = self._start_turn(m, opts, prior=prior)
            verified = True
            return receipt
        finally:
            with self.lock:
                approvals.flush(verified=verified)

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
    def _writer_headers(api, tid, *, pages=5):
        """Return all turn headers, newest first, at one persisted revision."""
        result = Native._turn_headers(api, tid, pages)
        return result[1] if result else None

    @staticmethod
    def _turn_headers(api, tid, pages, *, single_unversioned=False):
        """Only a handoff with an independent rollout stamp may use a null revision."""
        cursor = revision = None
        rows, seen, cursors = [], set(), set()
        for _ in range(pages):
            try:
                page = api.call("thread/turns/list", threadId=tid, cursor=cursor,
                                limit=100, sortDirection="desc", itemsView="notLoaded")
            except Busy:
                raise
            except Rejected:
                return None
            data = page.get("data") if isinstance(page, dict) else None
            if (not isinstance(data, list) or not 1 <= len(data) <= 100
                    or "nextCursor" not in page or "itemsRevision" not in page):
                return None
            token = page["itemsRevision"]
            if token is None:
                if not single_unversioned or cursor is not None or page["nextCursor"] is not None:
                    return None
            elif not isinstance(token, str) or not token.strip():
                return None
            if revision and token != revision:
                if single_unversioned:
                    raise HistoryUnverified()
                raise Busy()
            revision = token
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
                return revision, rows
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

    def _queue_proof(self, c, thread):
        if not self.guest or not settings.desktop():
            return
        p = self.profile or {}
        # Pre-upgrade pins describe a different policy. Check the live
        # thread, its identity and every writable root on every handoff.
        proof = desktop_proof(c, thread, expected=p)
        saved = None if c.get("dialog") or c.get("continuedFrom") else p.get("desktopProof")
        if not proof or (saved and saved.startswith("workspace:") and saved != proof):
            raise Busy("等待原工作环境可用")
        return proof

    def _queue_target(self, c):
        uid, mid = c.get("uid"), c.get("member")
        if (not isinstance(uid, str) or not uid or not isinstance(mid, str) or not mid
                or self.guest != (uid != "owner")
                or c.get("cid") != uid + ":" + mid):
            raise Busy(tr("会话使用中", "Conversation busy."))
        if self.guest:
            p = self.profile or {}
            if (not re.fullmatch("[0-9a-f]{64}", uid) or not c.get("verifiedProfile")
                    or not c.get("cwd") or p.get("name") != c["verifiedProfile"]
                    or p.get("cwd") != c["cwd"] or p["name"] != settings.profile_name(c["cwd"])
                    or self.root.parent.name != uid or self.root.name != mid
                    or self.root.resolve() != self.root or not self.root.is_dir()
                    or str(self.root) != c["cwd"]):
                raise Busy("等待原工作环境可用")
        # read checks the original thread, project and working directory.
        return self._queue_proof(c, self.reader.read(c, False))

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
        if not queue_id or not expected or (self.guest and not _feishu_text(expected)):
            raise Rejected()
        with self._gate(tid):
            if self._live_writer(tid):
                return
            self._queue_target(c)
            queue = list(self.reader.rows("thread/queue/list", threadId=tid))
            if (len(queue) != 1 or queue[0].get("id") != queue_id
                    or queue[0].get("clientUserMessageId") != client
                    or queue[0].get("input") != expected):
                return
            thread = self.reader.read(c)
            if ((thread["status"] or {}).get("type") not in ("idle", "notLoaded")
                    or not _idle_history(thread["turns"])
                    or find_turn(thread["turns"], dict(client=client))):
                return
            api = self._connect()
            keep = False
            try:
                self._bind_feedback(api)
                self._bind_approvals(api, c)
                api.pending_client = api._input_client = client
                api._resuming_queue = tid
                api._early_feedback = []
                api.resume(m, c)
                with api.lock:
                    api._resuming_queue = None
                    if approvals := getattr(api, "_approvals", None):
                        approvals.flush()
                    for event in api._early_feedback:
                        api._feedback.add(*event)
                    api._early_feedback.clear()
                keep = True
            finally:
                if keep:
                    self.writers[tid] = api
                    threading.Thread(target=self._watch, args=(dict(c), api), daemon=True).start()
                else:
                    api.close()

    def _continuation_source(self, m, c, tid, client, turn_id, *, own=False):
        """Check the pinned source under its gate. Never resume its desktop writer."""
        writer = self._live_writer(tid)
        if (self._collaboration_target(m, c, client) != tid
                or (writer and (not own or writer.resumed != tid or writer.turn != turn_id
                                or writer.collaboration or writer.pending_client))
                or not isinstance(turn_id, str) or not turn_id.strip()):
            raise Busy()
        proof = self._queue_target(c)
        thread = self.reader.read(c)
        if settings.desktop() and not self.guest and not desktop_handoff_policy(c, thread, m):
            raise Busy()
        turns = thread.get("turns")
        if (thread.get("attachedToThreadId") or not isinstance(turns, list) or not turns
                or not _idle_history(turns[:-1])
                or any(not isinstance(t, dict) or not isinstance(t.get("items"), list) for t in turns)
                or turns[-1].get("id") != turn_id or any(t["id"] == turn_id for t in turns[:-1])
                or find_turn(turns, dict(client=client))):
            raise Busy()
        state = (thread.get("status") or {}).get("type")
        last = turns[-1]
        if (state in ("active", "notLoaded") and last.get("status") in ("inProgress", "interrupted")
                and in_progress(last) and last.get("completedAt") is None and not last.get("error")):
            return thread, True, proof
        if state in ("idle", "notLoaded") and _idle_history(turns):
            return thread, False, proof
        raise Busy()

    def _continuation_queue(self, tid):
        # One complete page only. A cursor cannot prove uniqueness or emptiness.
        page = self.reader.call("thread/queue/list", threadId=tid, limit=2, cursor=None)
        if (not isinstance(page, dict) or not isinstance(page.get("data"), list)
                or page.get("nextCursor") not in (None, "")):
            raise Busy()
        return page["data"]

    def _idle_source(self, m, c, client, project):
        """Identify an unchanged, completed parent without taking the desktop's lock."""
        tid = self._collaboration_target(m, c, client)
        if self._live_writer(tid):
            raise Busy()
        proof = self._queue_target(c)
        thread = self.reader.read(c)
        turns = thread.get("turns")
        # A bound thread created in Codex Desktop retains that origin even
        # after Banzi has completed turns there. Verify its saved policy too.
        origin = thread.get("originator")
        if (origin not in ("Codex Desktop", "banzi" if settings.desktop() else "banzi_community")
                or thread.get("archived")
                or thread.get("attachedToThreadId") or thread.get("ephemeral")
                or thread.get("status", {}).get("type") not in ("idle", "notLoaded")
                or not desktop_handoff_policy(c, thread, session_member(m), local_project=project)
                or not turns or not _idle_history(turns) or turns[-1]["status"] != "completed"):
            raise Busy()
        if find_turn(turns, dict(client=client)):
            raise Unknown("Input already observed")
        latest = self.reader.call("thread/turns/list", threadId=tid, cursor=None,
                                  limit=1, sortDirection="desc", itemsView="notLoaded")
        rows = latest.get("data")
        if (not isinstance(rows, list) or len(rows) != 1
                or any(rows[0].get(k) != turns[-1][k] for k in ("id", "completedAt", "status"))):
            raise Busy()
        # Keep outstanding Banzi queue receipts valid across upgrades.
        if origin == "Codex Desktop":
            proof = key(origin, proof)
        return key(tid, c["cid"], client, proof, thread["projectId"], _history_signature(turns))

    def offer_idle(self, m, c, client, payload, project, reserve):
        """Give the existing writer one native queue item. Never equate it to a turn."""
        if (not project or not payload or (self.guest and not _feishu_text(payload))
                or any(x.get("type") != "text" or not isinstance(x.get("text"), str)
                       or not x["text"].startswith(("【飞书】", "【web】")) for x in payload)):
            return None
        tid = c["thread"]
        with self._gate(tid), self.reader.history_process():
            try:
                proof = self._idle_source(m, c, client, project)
            except Busy:
                # No enqueue has happened. Normal verified idle fork is still safe.
                return None
            if self._continuation_queue(tid):
                raise Busy()
        # The dispatcher uses a store lock that must not nest inside a writer gate.
        reserve(proof)
        with self._gate(tid), self.reader.history_process():
            if self._idle_source(m, c, client, project) != proof or self._continuation_queue(tid):
                raise Busy()
            try:
                item = self.reader.call("thread/queue/add", threadId=tid, input=payload,
                                        clientUserMessageId=client)["queuedSubmission"]
                if (not isinstance(item["id"], str) or not item["id"].strip()
                        or item.get("clientUserMessageId") != client or item.get("input") != payload):
                    raise ValueError()
                return item["id"], "已入原队列"
            except Exception as exc:
                raise Unknown("Unconfirmed idle queue receipt") from exc

    def take_queued(self, m, c, queue_id, client, expected, turn_id, *, idle_proof=None, project=None) -> bool:
        """Withdraw one still-pending channel request. Never replay an uncertain delete."""
        tid = self._collaboration_target(m, c, client)
        if (not isinstance(queue_id, str) or not queue_id.strip()
                or not isinstance(expected, list) or not expected
                or any(not isinstance(x, dict) or x.get("type") != "text"
                       or not isinstance(x.get("text"), str)
                       or not x["text"].startswith(("【飞书】", "【web】")) for x in expected)
                or (self.guest and not _feishu_text(expected))):
            raise Rejected()
        with self._gate(tid), self.reader.history_process():
            try:
                if idle_proof:
                    proof = self._idle_source(m, c, client, project)
                    active = proof == idle_proof and turn_id is None
                else:
                    _, active, proof = self._continuation_source(m, c, tid, client, turn_id)
                queue = self._continuation_queue(tid)
                if (not active or len(queue) != 1 or not isinstance(queue[0], dict)
                        or queue[0].get("id") != queue_id or queue[0].get("clientUserMessageId") != client
                        or queue[0].get("input") != expected
                        or (not idle_proof and self._desktop_turn(c) != turn_id)):
                    return False
            except Busy:
                return False
            try:
                receipt = self.reader.call("thread/queue/delete", threadId=tid, queuedSubmissionId=queue_id)
                if (not isinstance(receipt, dict)
                        or receipt.get("threadId", tid) != tid
                        or receipt.get("queuedSubmissionId", queue_id) != queue_id
                        or receipt.get("clientUserMessageId", client) != client
                        or type(receipt.get("deleted")) is not bool):
                    raise ValueError()
                if receipt["deleted"] is False:
                    return False
                if self._continuation_queue(tid):
                    raise Busy()
                if idle_proof:
                    current = self._idle_source(m, c, client, project)
                else:
                    _, _, current = self._continuation_source(m, c, tid, client, turn_id)
                if current != proof:
                    raise Busy()
                return True
            except Exception as exc:
                raise Unknown("Unconfirmed queue withdrawal") from exc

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
        self._queue_target(c)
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
        if [x["text"] for x in items] != expected or (self.guest and not _feishu_text(items)):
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
        if self.guest and not _feishu_text(payload):
            raise Busy("等待原工作环境可用")
        self._queue_target(c)
        if not isinstance(client_id, str) or not client_id.strip():
            raise Rejected(tr("消息标识无效", "Invalid message id."))
        if pin_target is not None:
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
        """Steer only the exact live turn. A stale shortcut can never start work."""
        tid = self._collaboration_target(m, c, client_id)
        if (not isinstance(turn_id, str) or not turn_id or (c.get("group") and not self.guest)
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
                writer._input_client = client_id
                return turn_id, "插话"

    def start_continuation(self, m, c, client, turn_id, *, own=False):
        """Create once after a verified withdrawal. No original input is submitted."""
        from dialogs import continued_name

        tid = self._collaboration_target(m, c, client)
        with self._gate(tid), self.reader.history_process(), closing(self._connect()) as api:
            source, _, proof = self._continuation_source(m, c, tid, client, turn_id, own=own)
            if self._continuation_queue(tid):
                raise Busy()
            # A running turn never enters the successor. If it finished during
            # withdrawal, don't copy its work into the independent conversation.
            history = _history_signature(source["turns"][:-1])
            args = api.config(m, c)
            try:
                # Forking before the first turn also yields an empty chat,
                # preserving the verified project from the very first read.
                reply = api.call("thread/fork", threadId=tid, beforeTurnId=turn_id,
                                 ephemeral=False, deferGoalContinuation=True, **args)
                api.verify(reply, c)
                child = reply["thread"]
                new = child["id"]
                parent = tid
                if (not isinstance(new, str) or not new.strip() or new == tid
                        or not same(child["cwd"], c["cwd"]) or child.get("attachedToThreadId")
                        or child.get("forkedFromId") != parent
                        or child.get("projectId") != source.get("projectId")):
                    raise Rejected()
                target = dict(c, thread=new)

                def check_child():
                    copy = api.read(target)
                    api._require_idle(target, copy)
                    if (copy.get("forkedFromId") != parent or copy.get("attachedToThreadId")
                            or copy.get("projectId") != source.get("projectId")
                            or not _idle_history(copy["turns"]) or find_turn(copy["turns"], dict(client=client))
                            or _history_signature(copy["turns"]) != history):
                        raise Rejected()
                    return copy

                check_child()
                title = continued_name(m["name"], new)
                api.call("thread/name/set", threadId=new, name=title)
                if check_child().get("name") != title:
                    raise Rejected()
                latest, _, current = self._continuation_source(m, c, tid, client, turn_id, own=own)
                if (current != proof or self._continuation_queue(tid)
                        or latest.get("projectId") != source.get("projectId")
                        or _history_signature(latest["turns"][:-1]) != history):
                    raise Rejected()
                return new
            except Exception as exc:
                # Even a late validation failure can leave an existing child.
                # The dispatcher must not try another creation or submit input.
                raise Unknown("Unconfirmed continuation") from exc

    def transport(self, c, turn):
        writer = self.writers.get(c["thread"])
        event = getattr(writer, "_transport", None)
        if (event and event["turn"] == turn and writer.resumed == c["thread"]
                and writer.completed != turn):
            return event.copy()

    def media_history(self, c):
        """A missing or non-local rollout is unknown, never a reason to switch."""
        try:
            if not _sessions(self.reader).is_dir():
                return None
            meta = self.reader.read(c, False)
            path, stamp = _history_file(self.reader, c, meta)
            size, answer = _media_profile(path)
            if _history_file(self.reader, c, meta) == (path, stamp):
                return dict(size=size, stamp=stamp, answer=answer)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError, Rejected, Unknown):
            pass

    def start_fresh(self, m, c, client, turn_id, *, expected_turn=None, history=None):
        """Create an empty thread after a verified failure or before unsent input."""
        from dialogs import continued_name

        tid = self._collaboration_target(m, c, client)

        def header(turn):
            return turn.get("id"), turn.get("status"), turn.get("completedAt")

        def proof(turn):
            # thread/read and turns/list can disagree on display metadata.
            if (not isinstance(turn, dict) or not isinstance(turn.get("error"), dict)
                    or turn.get("willRetry") or turn["error"].get("willRetry")
                    or turn.get("itemsView", "full") != "full"
                    or not isinstance(turn.get("items"), list)
                    or any(not isinstance(i, dict) for i in turn["items"])):
                raise Busy()
            return header(turn), turn["error"].get("codexErrorInfo"), turn["items"]

        def media_proof(api, meta):
            # Compare the entire ordered header list on both sides of creation.
            # Never load the old media or combine pages without a shared revision.
            result = self._turn_headers(api, tid, 50, single_unversioned=True)
            if not result:
                raise HistoryUnverified()
            revision, headers = result
            last = headers[0]
            if (not _idle_history(headers[::-1]) or (turn_id and last["id"] != turn_id)
                    or any(t.get("error") is not None and not isinstance(t["error"], dict) for t in headers)):
                raise HistoryUnverified()
            if any(t.get("willRetry") or (t.get("error") or {}).get("willRetry") for t in headers):
                raise PreviousActionUnverified()
            steer = history.get("steer")
            delivered = history.get("confirmedTurns", ())
            if steer is not None:
                linked = next((t for t in headers if t["id"] == steer["target"]), None)
                if not linked or not history.get("failedInput"):
                    raise PreviousActionUnverified()
                steer.update(number=len(headers) - headers.index(linked), actual=len(headers))
                if linked is not last and (linked["status"] != "completed" or linked.get("error")
                                           or linked["id"] not in delivered):
                    steer["issue"] = "receipt"
                    raise PreviousActionUnverified()
            if revision is None:
                # Headers are newest first. Only a later, dated success with
                # an independent delivery record can close an old interruption.
                if (not turn_id or type(meta.get("updatedAt")) is not int
                        or self._turn_headers(api, tid, 1, single_unversioned=True) != result):
                    raise HistoryUnverified()
            if revision is None or steer is not None:
                settled = False
                for row in headers:
                    if row.get("completedAt") is None:
                        if "completedAt" not in row or row["status"] != "interrupted" or not settled:
                            raise HistoryUnverified()
                    elif row["status"] == "completed" and not row.get("error") and row["id"] in delivered:
                        settled = True
            if (meta.get("archived") or meta.get("attachedToThreadId") or meta.get("ephemeral")
                    or meta.get("canAcceptDirectInput") is False
                    or (settings.desktop() and not self.guest and not desktop_handoff_policy(c, meta, m))):
                raise Busy()
            failed_input = history.get("failedInput")
            detail = None
            if last["status"] == "completed":
                if failed_input or last.get("error"):
                    raise PreviousActionUnverified()
            else:
                if last["status"] != "failed" or not turn_id or not (failed_input or history.get("explicit")):
                    raise PreviousActionUnverified()
                page = self._history_page(api, tid, None, 1)
                rows = page and page["data"]
                if (not rows or len(rows) != 1 or header(rows[0]) != header(last)
                        or (revision is None and rows[0].get("itemsView") != "full")
                        or not isinstance(rows[0].get("error"), dict)
                        or rows[0]["error"] != last.get("error")):
                    raise HistoryUnverified()
                turn = rows[0]
                if failed_input:
                    if not _disconnected_input(turn, failed_input):
                        if steer is not None and any(isinstance(i, dict) and i.get("type") in (
                                "commandExecution", "mcpToolCall", "dynamicToolCall", "fileChange", "imageGeneration"
                        ) for i in turn["items"]):
                            steer["issue"] = "action"
                        raise PreviousActionUnverified()
                elif (turn.get("willRetry") or not turn["items"]
                      or any(not isinstance(i, dict) or i.get("type") not in ("userMessage", "reasoning")
                             for i in turn["items"])):
                    raise PreviousActionUnverified()
                detail = key(json.dumps(turn, sort_keys=True))
            policy = self._queue_proof(c, meta)
            def checked_file():
                try:
                    path, stamp = _history_file(api, c, meta)
                except (OSError, ValueError, KeyError, Rejected) as exc:
                    raise HistoryUnverified() from exc
                if stamp != history["stamp"]:
                    raise HistoryUnverified()
                return path, stamp

            if steer is not None:
                original = checked_file()
                try:
                    if not _unique_queued_input(original[0], tid, turn_id, failed_input):
                        raise PreviousActionUnverified()
                except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                    raise HistoryUnverified() from exc
            api._require_idle(c, meta, require_cursor=revision is None or steer is not None)
            path, stamp = checked_file()
            if steer is not None and original != (path, stamp):
                raise HistoryUnverified()
            return (path, stamp, meta.get("projectId"), meta.get("updatedAt"), meta["status"]["type"],
                    policy, revision, key(json.dumps(headers, sort_keys=True)), detail)

        def snapshot(api):
            if self._live_writer(tid) or self._collaboration_target(m, c, client) != tid:
                raise Busy()
            meta = api.read(c, False)
            if history is not None:
                return meta, media_proof(api, meta)
            headers = self._writer_headers(api, tid)
            if headers is not None:
                page = self._history_page(api, tid, None, 1)
                if (not page or len(page["data"]) != 1 or not _idle_history(headers[::-1])
                        or header(page["data"][0]) != header(headers[0])):
                    raise Busy()
                last, revision = page["data"][0], page.get("itemsRevision")
            else:
                meta = api.read(c)
                turns = meta.get("turns")
                if (not turns or not _idle_history(turns) or meta.get("nextCursor")
                        or any(t.get("itemsView", "full") != "full"
                               or not isinstance(t.get("items"), list) for t in turns)):
                    raise Busy()
                headers, last, revision = turns[::-1], turns[-1], None
            current = proof(last)
            messages = [i for i in last["items"] if i.get("type") == "userMessage"]
            if (last["id"] != turn_id or last["status"] != "failed" or len(messages) != 1
                    or (messages[0].get("clientId") or messages[0].get("id")) != client
                    or (expected_turn is not None and current != proof(expected_turn))
                    or meta.get("attachedToThreadId") or meta.get("canAcceptDirectInput") is False
                    or (settings.desktop() and not self.guest and not desktop_handoff_policy(c, meta, m))):
                raise Busy()
            policy = self._queue_proof(c, meta)
            api._require_idle(c, meta)
            return meta, (meta.get("projectId"), meta.get("updatedAt"), policy, revision,
                          [header(t) for t in headers], current)

        with self._gate(tid), closing(self._connect()) as api, api.history_process():
            source, before = snapshot(api)
            try:
                new = api.create(m, c, fresh_from=source)
                target = dict(c, thread=new)
                child = api.read(target)
                api._require_idle(target, child, require_cursor=history is not None)
                if (child.get("turns") != [] or child.get("forkedFromId")
                        or child.get("attachedToThreadId") or child.get("canAcceptDirectInput") is False
                        or child.get("projectId") != source.get("projectId")
                        or child.get("name") != continued_name(m["name"], new)):
                    raise Rejected()
                if snapshot(api)[1] != before:
                    raise HistoryUnverified()
                return new
            except Exception as exc:
                # A lost thread/start receipt or changed original must never
                # authorize a second start or an automatic business action.
                raise Unknown("Unconfirmed fresh conversation") from exc

    def fork_idle(self, m, c, client_id, *, idle_proof=None, project=None):
        """Continue a verified idle desktop lock. No business input is sent here."""
        from dialogs import continued_name

        tid = self._collaboration_target(m, c, client_id)
        def snapshot(api, chat):
            thread = api.read(chat)
            api._require_idle(chat, thread)
            turns = thread["turns"]
            if not _idle_history(turns):
                raise Busy()
            if find_turn(turns, {"client": client_id}):
                raise Unknown()
            return thread, _history_signature(turns)

        with self._gate(tid):
            if self._live_writer(tid):
                raise Busy()
            if idle_proof and self._idle_source(m, c, client_id, project) != idle_proof:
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
                    if (latest != before or after.get("updatedAt") != original.get("updatedAt")
                            or (idle_proof and self._idle_source(m, c, client_id, project) != idle_proof)):
                        raise Rejected()
                    return new
                except Busy as exc:
                    raise Rejected("Continuation interrupted") from exc

    def archive_duplicate(self, m, source, child):
        """Archive a redundant intermediate fork only while both writers are ours."""
        from contextlib import ExitStack
        from dialogs import continued_name

        attempted = False
        try:
            old = self._collaboration_target(m, source, "archive")
            new = self._collaboration_target(m, child, "archive")
            root = source["continuedFrom"]
            project = source["project"] if settings.desktop() else m["archiveProject"]
            if (not all(isinstance(s, str) and s.strip() for s in (root, project, m["name"]))
                    or len({old, new, root}) != 3 or child != dict(source, thread=new)):
                return False

            def snapshot(api, chat):
                row = api.read(chat)
                tid = chat["thread"]
                path = Path(row["path"].removeprefix("\\\\?\\"))
                turns = row["turns"]
                if (row.get("archived") or "archived_sessions" in path.parts
                        or "sessions" not in path.parts or not path.name.endswith(tid + ".jsonl")
                        or row["ephemeral"] is not False or row.get("section") or row.get("nextCursor")
                        or row["originator"] != ("banzi" if settings.desktop() else "banzi_community")
                        or row["projectId"] != project or row.get("attachedToThreadId")
                        or row.get("parentThreadId") or row.get("canAcceptDirectInput") is False
                        or row["name"] != continued_name(m["name"], tid)
                        or (tid == new and row.get("forkedFromId") != old)
                        or not turns or not _idle_history(turns) or turns[-1]["status"] != "completed"
                        or any(t.get("itemsView", "full") != "full" or not isinstance(t["items"], list)
                               for t in turns)):
                    raise Busy()
                if api.call("thread/goal/get", threadId=tid)["goal"] is not None:
                    raise Busy()
                api._require_idle(chat, row)
                # Resuming an idle writer alone updates updatedAt. Compare
                # the actual history, including tool items, across the lock.
                return row.get("forkedFromId"), path, turns

            with ExitStack() as stack:
                for tid in sorted((old, new)):
                    gate = self._gate(tid)
                    if not gate.acquire(blocking=False):
                        return False
                    stack.callback(gate.release)
                    if tid in self.writers:
                        return False
                api = stack.enter_context(closing(self._connect()))
                # Pin the transport on the first read. Never reopen and archive
                # on an unverified connection after an app-server restart.
                stack.enter_context(api.history_process())
                before = snapshot(api, source)
                after = snapshot(api, child)
                count = len(before[2])
                if len(after[2]) <= count or after[2][:count] != before[2]:
                    return False
                # A desktop may own even a completed chat. There is no
                # compare-and-archive RPC, so don't race either writer.
                api.resume(m, source, only_idle=True)
                api.resume(m, child, only_idle=True)
                if snapshot(api, child) != after or snapshot(api, source) != before:
                    return False
                attempted = True
                if api.call("thread/archive", threadId=old) != {}:
                    raise Unknown()
                saved = api.read(source, False)
                path = Path(saved["path"])
                if ("archived_sessions" not in path.parts or path.name != Path(before[1]).name):
                    raise Unknown()
                return True
        except Exception as exc:
            if attempted:
                raise Unknown("Unconfirmed conversation archive") from exc
            return False

    def send_fresh(self, m, c, payload, client_id):
        tid = self._collaboration_target(m, c, client_id)
        with self._gate(tid):
            if self._live_writer(tid) is not None:
                raise Rejected("Fresh conversation is in use")
            return self._new_writer(m, c, payload, client_id, fresh=True)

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
        if (not settings.desktop() or api.resumed is not None
                or len(payload) != 1 or payload[0].get("type") != "text"
                or not payload[0].get("text", "").startswith("【协作】")):
            raise Busy()
        try:
            thread = api.read(c)
            turns = thread["turns"]
            if (not turns or turns[-1]["status"] != "completed" or not turns[-1].get("completedAt")
                    or any(t["status"] not in ("completed", "failed", "interrupted") for t in turns)
                    or not desktop_handoff_policy(c, thread, m)):
                raise Busy()
            self._queue_proof(c, thread)
            duplicate = find_turn(turns, dict(client=client_id)) or any(
                i.get("type") == "userMessage" and any(
                    part.get("text") == payload[0]["text"] for part in i.get("content", [])
                ) for t in turns for i in t["items"]
            )
            current = api.read(c, False)
            if ((thread.get("status") or {}).get("type") not in ("idle","notLoaded")
                    or current.get("updatedAt") != thread.get("updatedAt")
                    or not current.get("updatedAt") or not desktop_handoff_policy(c, current, m)):
                raise Busy()
            self._queue_proof(c, current)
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

    def _bind_feedback(self, api):
        # Native views share their state across code updates. Existing writers
        # retain the original transport until the active turn ends.
        api._feedback = self.__dict__.setdefault("_feedback", _TurnFeedback())

    def _bind_approvals(self, api, c):
        bridge = getattr(self, "report_bridge", None)
        if bridge is not None:
            api._approvals = _WriterApprovals(api, bridge, c)

    def _new_writer(self, m, c, payload, client_id, *, collaboration=False, pin_target=None, fresh=False):
        tid = c["thread"]
        connection = _task_connection.get()
        api = (self._connect() if connection is None or connection is _Connection
               else connection(self.root, self.guest, self.profile))
        if not collaboration:
            self._bind_feedback(api)
        self._bind_approvals(api, c)
        keep = False
        try:
            if fresh:
                # The transport can belong to the host generation, which
                # predates send_fresh. Use this generation's preflight checks.
                result = _Connection.send_fresh(api, m, c, payload, client_id)
            else:
                send = api.send_collaboration if collaboration else api.send
                result = send(m, c, payload, client_id)
            keep = True
            return result
        except OtherWriter as error:
            if fresh:
                raise Rejected("Fresh conversation is in use") from error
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
