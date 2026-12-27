"""Workspace setup and recovery. Business Skills run in Codex."""

import logging
from functools import lru_cache
from importlib import import_module
from pathlib import Path

import settings
from native import Rejected

BASE = Path(__file__).resolve().parent
_BUNDLED = ("ego_recovery",)
_generation_modules = {}


@lru_cache
def _load(name):
    if name not in _BUNDLED:
        raise Rejected("Unknown local adapter")
    if name in _generation_modules:
        return _generation_modules[name]
    path = BASE / (name + ".py")
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        raise Rejected("班子组件缺失，已停止对应操作")
    from importlib.util import find_spec

    spec = find_spec(name)
    if not spec or not spec.origin or Path(spec.origin) != path:
        raise Rejected("班子组件路径不符")
    return import_module(name)


def _adapter(name):
    return _load(name)


def start_recovery(team, stop):
    """Existing launcher. New installs start the same watcher under the update gate."""
    if not settings.desktop() or team.mockapi:
        return None
    try:
        if (BASE / "ego_recovery.py").is_file():
            return _adapter("ego_recovery").start(team, stop)
    except Exception:
        logging.getLogger(__name__).warning("Browser space recovery unavailable")
    return None


def sync_access(team, c):
    """Refresh the project configuration for a local standalone Codex window."""
    if (not settings.desktop() and c["uid"] != "owner"
            and not getattr(team, "demo", False) and not getattr(team, "mockapi", None)):
        return sync_local_guest(team, c)


def sync_local_guest(team, c):
    """Provide the same per-chat sandbox to Codex when it opens a saved thread."""
    import guest_config
    import isolation
    import provider_config
    from team import GUIDES, connector_recipient

    if (settings.desktop() or getattr(team, "mockapi", None) or getattr(team, "demo", False)
            or not c or c.get("uid") == "owner" or not getattr(team, "root", None)):
        return False
    try:
        if team.root != settings.runtime_root():
            return False
        home = provider_config.local_home(team.root / ".codex-community")
        if not home:
            return False
        with team.lock:
            state = team.get()
            chat = state["chats"].get(c["cid"])
            if not chat or any(chat.get(k) != c.get(k) for k in (
                "cid", "uid", "member", "cwd", "thread", "verifiedProfile"
            )):
                return False
            cwd = team.check_path(chat)
            name = settings.profile_name(cwd)
            member = state["members"].get(chat["member"], {})
            if (not settings.is_guest_enabled() or not chat.get("thread")
                    or chat.get("verifiedProfile") != name
                    or chat["cid"] in state["revoked"] or chat["uid"] in state["owners"]
                    or not member.get("ready") or member.get("retired")
                    or member.get("id") != chat["member"]
                    or chat["member"] not in state["apps"]
                    or not connector_recipient(state, chat, read_only=True)):
                guest_config.remove_local(cwd, home, name)
                return False
            saved = team.s.get("isolate:" + chat["cid"])
            try:
                shared = [GUIDES / "banzi-common", *(
                    Path(path).parent for path in member["business"].values()
                )]
                fs = isolation.local_policy(saved, cwd, shared)
                guest_config.install_local(cwd, home, name, fs)
            except Exception:
                # A stale profile must not retain an obsolete skill or connector.
                guest_config.remove_local(cwd, home, name)
                raise
            return True
    except Exception:
        # Never expose local configuration in logs or interrupt the Feishu inbox.
        logging.getLogger(__name__).warning("Local Codex guest configuration unavailable")
        return False


def refresh_tools(team, c):
    # Rewrite only Banzi-managed project settings, preserving user configuration.
    if not settings.desktop() or team.mockapi or c["uid"] == "owner":
        return
    from guest_config import install
    from team import ensure

    p = team.s.get("isolate:" + c["cid"])
    ensure(p and p["name"] == c["verifiedProfile"] and p["cwd"] == c["cwd"])
    return install(p)


def refresh_guest_connectors(team):
    """Refresh existing managed chats before starting readers or accepting DMs."""
    if not settings.desktop() or team.mockapi:
        return
    with team.lock:
        t = team.get()
        for cid, c in t["chats"].items():
            member = t["members"][c["member"]]
            if (c["uid"] == "owner" or not c.get("verifiedProfile") or not c.get("thread")
                    or cid in t["revoked"] or member.get("retired") or not member.get("ready")):
                continue
            try:
                cwd = team.check_path(c)
                if not (cwd / ".codex" / "config.toml").is_file():
                    continue
                receipt = refresh_tools(team, c)
                if receipt and receipt.changed:
                    try:
                        team.guide(member, c, refresh_only=True)
                    except Exception:
                        receipt.rollback()
                        raise
            except Exception:
                # A conflicting or user-edited project must not delay unrelated DMs.
                logging.getLogger(__name__).warning("Guest tool refresh deferred")


def desktop_profile(team, m, c):
    from isolation import profile
    from team import BASE, ATTACHMENT_PYTHON

    cwd = Path(c["cwd"])
    shared = [
        BASE / "skills" / m["personal"],
        BASE / "skills" / "banzi-common",
        *[Path(v).parent for v in m["business"].values()],
    ]
    shared.extend(Path(path) for path in m.get("tools", []))
    if not team.mockapi and ATTACHMENT_PYTHON.is_file():
        shared.append(ATTACHMENT_PYTHON.parent)
    p = profile(cwd, shared)
    if not team.mockapi:
        from guest_config import install

        install(p)
    return p


def instructions(team, c):
    if getattr(team, "mockapi", None) or getattr(team, "demo", False):
        return []
    result = []
    rule = BASE / "desktop-rules.txt"
    if settings.desktop() and rule.is_file() and rule.resolve() == rule and rule.stat().st_nlink == 1:
        result.append(rule.read_text("utf-8-sig").strip())
    return result
