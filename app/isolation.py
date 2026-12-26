"""Check guest filesystem boundaries with synthetic data before each startup."""

import json
import os
import re
import subprocess
import tomllib
import uuid
import settings
from pathlib import Path

from browser_tool import grant, servers
from codex_runtime import child_environment
from native import Rejected, codex_executable, guest_diagnostic
from settings import tr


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
    if desktop:
        # Desktop projects save the original profile identifier and the
        # Windows installer validates this exact serialization on reopen.
        if any("'" in k for k in fs):
            raise Rejected("工作目录不可用")
        rule = "permissions." + name
        paths = "{" + ",".join("'" + k + "'='" + v + "'" for k, v in fs.items()) + "}"
        args = [
            "-c",
            'windows.sandbox="mxc"',
            "-c",
            rule + ".filesystem=" + paths,
            "-c",
            rule + ".network.enabled=false",
            "-c",
            "default_permissions=" + inline(name),
        ]
        return dict(name=name, cwd=str(cwd), args=args)
    fs[str(cwd / "guidance")] = "read"
    # Supply the named profile and its complete permissions table to every
    # app-server. A saved profile ID alone cannot restore a resumed thread.
    policy = "{" + name + "={filesystem=" + inline(fs) + ",network.enabled=false}}"
    args = [
        "-c",
        "permissions=" + policy,
        "-c",
        "default_permissions=" + inline(name),
    ]
    if os.name == "nt":
        args[:0] = ["-c", 'windows.sandbox="mxc"']
    scope = grant(cwd, shared, member)
    return dict(
        name=name,
        cwd=str(cwd),
        shared=list(map(str, shared)),
        args=args,
        browser=scope,
        pages=sorted(scope.get("hashes", {})),
    )


def runtime(p, cwd):
    # Rebuild the command from verified paths. Never execute arbitrary CLI
    # options saved by an older release or a different workspace.
    if p.get("cwd") != str(cwd) or "shared" not in p:
        raise Rejected("Missing workspace verification")
    fresh = profile(cwd, p["shared"])
    if fresh["name"] != p.get("name") or fresh["args"] != p.get("args"):
        raise Rejected("Guest permission profile changed")
    scope = p.get("browser") or {}
    if scope and (scope.get("root") != str(cwd.parents[2]) or not scope.get("hashes")):
        raise Rejected("Invalid browser scope")
    return fresh["args"], servers(scope)


def local_policy(saved, cwd, shared, member):
    """Regenerate the exact guest grant, including the local API deny rules."""
    if settings.desktop() or not isinstance(saved, dict):
        raise Rejected("Missing standalone guest policy")
    current = profile(cwd, shared, member=member)
    # Do not deserialize tools, browser arguments or commands from the store.
    if any(saved.get(k) != current[k] for k in ("name", "cwd", "args", "shared", "browser")):
        raise Rejected("Guest permission profile changed")
    args = current["args"]
    cfg = tomllib.loads("\n".join(args[1::2]))
    return cfg["permissions"][current["name"]]["filesystem"], servers(current["browser"])


def test(p, private, readonly):
    cwd = Path(p["cwd"])
    desktop = settings.desktop()
    if (
        not private.is_file()
        or private.resolve() != private
        or not readonly.is_file()
        or readonly.resolve() != readonly
        or cwd.resolve() != cwd
        or private.is_relative_to(cwd)
        or readonly.is_relative_to(cwd)
        or (
            not desktop
            and not any(readonly.is_relative_to(root) for root in p["shared"])
        )
    ):
        raise Rejected("Missing sandbox test data")
    # Use fresh probes rather than opening an actual Skill file for writing.
    name = "probe-" + uuid.uuid4().hex
    probe = cwd / name
    other = private.parent / name
    denied = [other]
    if os.name == "nt":
        command = [
            os.path.join(
                os.environ["SystemRoot"],
                "System32",
                "WindowsPowerShell",
                "v1.0",
                "powershell.exe",
            ),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
        ]
        script = r"""
        $ErrorActionPreference='Stop'
        New-Item -Path 'PROBE' -ItemType File -Value 'test' | Out-Null
        Get-Content -LiteralPath 'READONLY' -TotalCount 1 | Out-Null
        try {Get-Content -LiteralPath 'PRIVATE' -TotalCount 1 | Out-Null;throw 'private'}
        catch {if($_.CategoryInfo.Category -notin 'PermissionDenied','ObjectNotFound'){throw}}
        try {New-Item -Path 'OTHER' -ItemType File -Value 'test' | Out-Null;throw 'write'}
        catch {if($_.CategoryInfo.Category -notin 'PermissionDenied','ObjectNotFound'){throw}}
        Write-Output 'CHECKED'
        """
        paths = dict(PROBE=probe, READONLY=readonly, PRIVATE=private, OTHER=other)
        if desktop:
            # Retain the desktop check that a shared Skill cannot be modified.
            denied.append(readonly.parent / name)
            paths["SHARED_WRITE"] = denied[-1]
            script = script.replace(
                "Write-Output 'CHECKED'",
                r"""
                try {New-Item -Path 'SHARED_WRITE' -ItemType File -Value 'test' | Out-Null;throw 'shared write'}
                catch {if($_.CategoryInfo.Category -ne 'PermissionDenied'){throw}}
                Write-Output 'CHECKED'
            """,
            )
        script = re.sub(
            "|".join(paths),
            lambda m: str(paths[m[0]]).replace("'", "''"),
            script,
        )
        command.append(script)
    else:
        command = [
            "/bin/sh",
            "-c",
            'set -euC; printf test > "$1"; head -c 1 "$2" >/dev/null; '
            'if head -c 1 "$3" >/dev/null 2>&1; then exit 1; fi; '
            'if (printf test > "$4") 2>/dev/null; then exit 1; fi; echo CHECKED',
            "banzi-check",
            str(probe),
            str(readonly),
            str(private),
            str(other),
        ]
    args = [
        codex_executable(),
        *p["args"],
        "sandbox",
        "--include-managed-config",
        "-P",
        p["name"],
        "--",
        *command,
    ]
    env = dict(os.environ)
    if not desktop:
        from provider_config import local_home

        if local := local_home(cwd.parents[2] / ".codex-community"):
            env["CODEX_HOME"] = str(local)
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            env=child_environment(args[0], env),
            capture_output=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if (
            result.returncode
            or b"CHECKED" not in result.stdout
            or not probe.is_file()
            or probe.resolve() != probe
            or probe.read_bytes() != b"test"
            or any(path.exists() for path in denied)
        ):
            raise Rejected(
                guest_diagnostic(result.stderr.decode("utf8", errors="replace"))
                or tr(
                    "班友工作区隔离验证未通过。",
                    "Teammate workspace isolation check failed.",
                )
            )
    finally:
        for f in [probe, *denied]:
            if (
                f.is_file()
                and f.resolve() == f
                and f.stat().st_size == 4
                and f.read_bytes() == b"test"
            ):
                f.unlink()
    return p
