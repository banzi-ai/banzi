"""Validate per-chat identity and bound skill paths, independently of shell policy."""

import json
import os
import settings
from pathlib import Path
from native import Rejected


def inline(value):
    """Serialize one complete TOML table, including paths with dots or spaces."""
    if isinstance(value, dict):
        return (
            "{" + ",".join(inline(k) + "=" + inline(v) for k, v in value.items()) + "}"
        )
    return json.dumps(value, ensure_ascii=False)


def profile(cwd, shared, tools=(), *, member=None):
    cwd = Path(cwd)
    if not cwd.is_absolute() or cwd.resolve() != cwd or not cwd.is_dir():
        raise Rejected("Invalid guest workspace")
    desktop = settings.desktop()
    name = settings.profile_name(cwd)
    fs = {":minimal": "read", str(cwd): "write"}
    if tools and not desktop:
        raise Rejected("Desktop tools require desktop mode")
    shared = list(dict.fromkeys(map(Path, [*shared, *tools])))
    for p in shared:
        path = Path(p)
        if (
            not path.is_absolute()
            or not (path.exists() if desktop else path.is_dir())
            or path.resolve() != path
            or path in cwd.parents
            or path.is_relative_to(cwd)
        ):
            raise Rejected("Invalid guest skill directory")
        fs[str(path)] = "read"
        if not desktop and os.path.lexists(path / ".local-api"):
            # Operational code and site policies are consumed by the helpers,
            # not by the guest shell or the language model.
            fs[str(path / ".local-api")] = "none"
    fs.update(
        {
            str(cwd / "AGENTS.md"): "read",
            str(cwd / ".codex"): "none",
            str(cwd / ".agents"): "read",
        }
    )
    if not desktop:
        fs[str(cwd / "guidance")] = "read"
    return dict(name=name, cwd=str(cwd), shared=list(map(str, shared)), files=fs)


def _legacy_args(p):
    # Match the exact pre-migration record. Never run it.
    policy = "{" + p["name"] + "={filesystem=" + inline(p["files"]) + ",network.enabled=false}}"
    args = ["-c", "permissions=" + policy, "-c", "default_permissions=" + inline(p["name"])]
    if os.name == "nt":
        args[:0] = ["-c", 'windows.sandbox="mxc"']
    return args


def runtime(p, cwd):
    if settings.desktop() or p.get("cwd") != str(cwd) or "shared" not in p:
        raise Rejected("Missing workspace verification")
    fresh = profile(cwd, p["shared"])
    if (fresh["name"] != p.get("name")
            or ("args" in p and p["args"] != _legacy_args(fresh))
            or ("files" in p and p["files"] != fresh["files"])
            or not ("args" in p or "files" in p)):
        raise Rejected("Guest workspace changed")
    return fresh["files"]


def local_policy(saved, cwd, shared, member):
    if settings.desktop() or not isinstance(saved, dict):
        raise Rejected("Missing standalone guest policy")
    current = profile(cwd, shared, member=member)
    if saved.get("shared") != current["shared"]:
        raise Rejected("Guest skill bindings changed")
    return runtime(saved, cwd)
