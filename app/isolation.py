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


def profile(cwd, shared):
    cwd = Path(cwd)
    if not cwd.is_absolute() or cwd.resolve() != cwd or not cwd.is_dir():
        raise Rejected("Invalid guest workspace")
    desktop = settings.desktop()
    name = settings.profile_name(cwd)
    fs = {":minimal": "read", str(cwd): "write"}
    shared = list(dict.fromkeys(map(Path, shared)))
    for path in shared:
        if (
            not path.is_absolute()
            or not path.is_dir()
            or path.resolve() != path
            or path in cwd.parents
            or path.is_relative_to(cwd)
        ):
            raise Rejected("Invalid guest skill directory")
        fs[str(path)] = "read"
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


def _matches_saved_policy(p, fresh):
    """Recognize the old optional exclusions without opening anything in a Skill."""
    files, args = p.get("files", {}), p.get("args", [])
    if not isinstance(files, dict) or not isinstance(args, list) or not ("files" in p or "args" in p):
        return False
    if "args" in p and (len(args) != len(_legacy_args(fresh)) or not isinstance(args[-3], str)):
        return False
    policy = args[-3] if args else ""
    expected = {}
    for path, access in fresh["files"].items():
        expected[path] = access
        if path in fresh["shared"]:
            old = str(Path(path) / ".local-api")
            if old in files or inline(old) + '="none"' in policy:
                expected[old] = "none"
    return (("files" not in p or files == expected)
            and ("args" not in p or args == _legacy_args(dict(fresh, files=expected))))


def runtime(p, cwd):
    if settings.desktop() or p.get("cwd") != str(cwd) or "shared" not in p:
        raise Rejected("Missing workspace verification")
    fresh = profile(cwd, p["shared"])
    if fresh["name"] != p.get("name") or not _matches_saved_policy(p, fresh):
        raise Rejected("Guest workspace changed")
    return fresh["files"]


def local_policy(saved, cwd, shared):
    if settings.desktop() or not isinstance(saved, dict):
        raise Rejected("Missing standalone guest policy")
    current = profile(cwd, shared)
    if saved.get("shared") != current["shared"]:
        raise Rejected("Guest skill bindings changed")
    return runtime(saved, cwd)
