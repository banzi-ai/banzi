"""Shared connectors. Only operator-approved bindings and data are host-local."""

import logging
from functools import lru_cache
from importlib import import_module
from pathlib import Path

import settings
from native import Rejected

BASE = Path(__file__).resolve().parent
_BUNDLED = ("shared_read", "scoped_browser", "metric_tool", "skill_clients", "ego_recovery")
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


def long_read(operation, args):
    """Only the installed read adapter can opt an operation into a longer wait."""
    if not (BASE / "metric_tool.py").is_file():
        return False
    match = getattr(_adapter("metric_tool"), "long_read", None)
    return bool(match and match(operation, args) is True)


def approved_servers():
    # Verify the exact programs, arguments and allowed tools in guest_config.
    if not settings.desktop():
        raise Rejected("Only existing desktop projects use a persisted config")
    return {
        "banziread": ("metric_tool.py", _adapter("metric_tool").NAMES),
        "ego_browser": ("browser_tool.py", ["browser"]),
        "banziapi": ("skill_api_tool.py", ["skill_api"]),
    }


def sync_access(team, c):
    if c["uid"] == "owner" or getattr(team, "demo", False) or getattr(team, "mockapi", None):
        return
    _adapter("shared_read").sync_access(team, c)
    # A first DM or group mention can create the Native reader before its
    # grant exists. Refresh subsequent writers without closing an active turn.
    visitor = team.visitors.get(c["cid"])
    if (
        visitor
        and visitor.guest
        and visitor.profile.get("name") == c["verifiedProfile"]
    ):
        visitor.profile["desktopTools"] = guest_servers(team, c)
    if not settings.desktop():
        sync_local_guest(team, c)


def browser_enabled(team):
    """Only the installed service can register its built-in browser helper."""
    if (not settings.is_guest_enabled() or getattr(team, "mockapi", None)
            or getattr(team, "demo", False)):
        return False
    return settings.desktop() or getattr(team, "root", None) == settings.runtime_root()


def enabled(team):
    """Private HTTP adapters still require the operator's pinned registry."""
    if not browser_enabled(team):
        return False
    if settings.desktop():
        return True
    import installed_skills

    return installed_skills.enabled()


def browser_registration(team, c):
    return _adapter("scoped_browser").registration(team, c)


def direct_ego(profile, nonce, op, args):
    return _adapter("scoped_browser").direct(profile, nonce, op, args)


def serve_read(*args):
    return _adapter("shared_read").serve(*args)


def serve_skill(team, bridge, profile, nonce, op, args):
    from skill_api import dispatch

    return dispatch(
        team,
        bridge,
        profile,
        nonce,
        op,
        args,
        browser=_adapter("scoped_browser"),
        clients=_adapter("skill_clients"),
    )


def guest_servers(team, c):
    if c["uid"] == "owner" or not browser_enabled(team):
        return {}
    registered = browser_registration(team, c)
    if not enabled(team):
        # A browser grant is not a Skill API or read-provider grant.
        return {name: tool for name, tool in registered.items() if name == "ego_browser"}
    return {
        **_adapter("shared_read").registration(team, c),
        **registered,
    }


def combined_servers(pages, registered):
    """Both tools can coexist. Never silently replace an existing shared reader."""
    if "ego_browser" in registered and "ego_browser" in pages:
        pages = dict(pages)
        pages["banzi_shared_page"] = pages.pop("ego_browser")
    if registered.keys() & pages.keys():
        raise Rejected("Conflicting guest tools")
    return {**pages, **registered}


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
                fs, pages = isolation.local_policy(saved, cwd, shared, member)
                servers = combined_servers(pages, guest_servers(team, chat))
                guest_config.install_local(cwd, home, name, fs, servers)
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
    # Existing chats may predate a connector. Reuse verified registrations only.
    if not settings.desktop() or team.mockapi or c["uid"] == "owner":
        return
    from guest_config import install
    from team import ensure

    servers = guest_servers(team, c)
    p = team.s.get("isolate:" + c["cid"])
    ensure(p and p["name"] == c["verifiedProfile"] and p["cwd"] == c["cwd"])
    return install(p, servers=servers)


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
                        team.guide(member, c)
                    except Exception:
                        receipt.rollback()
                        raise
            except Exception:
                # A conflicting or user-edited project must not delay unrelated DMs.
                logging.getLogger(__name__).warning("Guest tool refresh deferred")


def desktop_profile(team, m, c):
    from isolation import profile, test
    from team import BASE, atomic, ATTACHMENT_PYTHON

    cwd = Path(c["cwd"])
    skills = [
        BASE / "skills" / m["personal"],
        BASE / "skills" / "banzi-common",
        *[Path(v).parent for v in m["business"].values()],
    ]
    tools = [Path(p) for p in m.get("tools", [])]
    if not team.mockapi:
        reader = _adapter("shared_read")
        if reader.needs_runtime(m) or ATTACHMENT_PYTHON.is_file():
            tools.append(ATTACHMENT_PYTHON.parent)
    p = profile(cwd, skills, tools)
    if not team.mockapi:
        from guest_config import install

        sentinel = team.s.root / "隔离检查"
        if not sentinel.is_file():
            atomic(sentinel, "sample")
        test(p, sentinel, BASE / "skills/banzi-common/SKILL.md")
        install(
            p, servers={**reader.registration(team, c), **browser_registration(team, c)}
        )
    return p


def instructions(team, c):
    if not browser_enabled(team):
        return []
    result = []
    if c["uid"] != "owner":
        servers = guest_servers(team, c)
        for key, service in (("shared_read", "banziread"), ("scoped_browser", "ego_browser")):
            if service in servers:
                result.append(_adapter(key).HELP)
        if "banziapi" in servers:
            from skill_api_tool import HELP

            result.append(HELP)
    rule = BASE / "desktop-rules.txt"
    if settings.desktop() and rule.is_file() and rule.resolve() == rule and rule.stat().st_nlink == 1:
        result.append(rule.read_text("utf-8-sig").strip())
    return result
