"""Compatibility boundary for a pre-existing desktop installation.

Local adapters are supplied by the installation. A standalone service never
loads them. The public package contains neither the adapters nor their data.
"""

import logging
from functools import lru_cache
from importlib import import_module
from pathlib import Path

import settings
from native import Rejected

BASE = Path(__file__).resolve().parent
_LOCAL = ("shared_read", "scoped_browser", "metric_tool", "skill_clients", "ego_recovery")


@lru_cache
def _load(name):
    if name not in _LOCAL:
        raise Rejected("Unknown local adapter")
    path = BASE / (name + ".py")
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        raise Rejected("桌面扩展缺失，已停止对应操作")
    from importlib.util import find_spec

    spec = find_spec(name)
    if not spec or not spec.origin or Path(spec.origin) != path:
        raise Rejected("桌面扩展路径不符")
    return import_module(name)


def _adapter(name):
    if not settings.desktop():
        raise Rejected("Local adapter unavailable")
    return _load(name)


def start_recovery(team, stop):
    """Optional on existing desktops. Missing adapters must not block chat."""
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
    if not settings.desktop() or not (BASE / "metric_tool.py").is_file():
        return False
    match = getattr(_adapter("metric_tool"), "long_read", None)
    return bool(match and match(operation, args) is True)


def approved_servers():
    # Verify the exact programs, arguments and allowed tools in guest_config.
    return {
        "banziread": ("metric_tool.py", _adapter("metric_tool").NAMES),
        "ego_browser": ("browser_tool.py", ["browser"]),
        "banziapi": ("skill_api_tool.py", ["skill_api"]),
    }


def sync_access(team, c):
    _adapter("shared_read").sync_access(team, c)
    # The first verified DM creates its Native reader before a sender grant exists.
    # Future writers must use this DM's new registrations, without closing a turn.
    visitor = team.visitors.get(c["cid"])
    if (
        visitor
        and visitor.guest
        and visitor.profile.get("name") == c["verifiedProfile"]
    ):
        visitor.profile["desktopTools"] = guest_servers(team, c)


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
    if not settings.desktop() or team.mockapi or c["uid"] == "owner":
        return {}
    return {
        **_adapter("shared_read").registration(team, c),
        **browser_registration(team, c),
    }


def refresh_tools(team, c):
    # Existing chats may predate a connector. Reuse verified registrations only.
    if not settings.desktop() or team.mockapi or c["uid"] == "owner":
        return
    from guest_config import install
    from team import ensure

    servers = guest_servers(team, c)
    if "banziapi" not in servers:
        return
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
    if not settings.desktop() or team.mockapi:
        return []
    result = []
    if c["uid"] != "owner":
        for key in ("shared_read", "scoped_browser"):
            mod = _adapter(key)
            if mod.registration(team, c):
                result.append(mod.HELP)
        if "banziapi" in browser_registration(team, c):
            from skill_api_tool import HELP

            result.append(HELP)
    rule = BASE / "desktop-rules.txt"
    if rule.is_file() and rule.resolve() == rule and rule.stat().st_nlink == 1:
        result.append(rule.read_text("utf-8-sig").strip())
    return result
