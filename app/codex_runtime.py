"""Select an intact local Codex installation even when the parent PATH is stale."""

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


class RuntimeUnavailable(RuntimeError):
    pass


HOST = "codex-code-mode-host.exe"
_PACKAGE = re.compile(r"OpenAI\.Codex_[0-9]+(?:\.[0-9]+){3}_[^\\/]+", re.I)
_LOCK = threading.Lock()
_cached = None
_refresh_at = 0.0


def _packaged(exe):
    p = Path(exe)
    return (
        p.name.lower() == "codex.exe"
        and p.parent.name.lower() == "resources"
        and p.parent.parent.name.lower() == "app"
        and bool(_PACKAGE.fullmatch(p.parent.parent.parent.name))
    )


def _intact(path):
    try:
        p = Path(path)
        if not p.is_absolute() or not p.is_file():
            return False
        if _packaged(p):
            host = p.with_name(HOST)
            return p.stat().st_size > 0 and host.is_file() and host.stat().st_size > 0
        return os.access(p, os.X_OK)
    except (OSError, ValueError):
        return False


def _registered():
    root = os.environ.get("SystemRoot")
    if not root or not Path(root).is_absolute():
        return None
    powershell = (
        Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    try:
        r = subprocess.run(
            [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                "(Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation",
            ],
            capture_output=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not r.returncode:
            root = Path(r.stdout.decode("utf-8-sig").strip())
            exe = root / "app" / "resources" / "codex.exe"
            if root.is_absolute() and _packaged(exe):
                return str(exe)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return None


def mac_cli(bundle: Path) -> Path:
    resources = bundle / "Contents/Resources"
    embedded = resources / "codex-cli/CodexCLI.app/Contents/MacOS/codex"
    if embedded.is_file():
        return embedded
    target = resources / "codex"
    return target / "bin/codex" if target.is_dir() else target


def _candidates():
    first = shutil.which("codex")
    if first:
        yield first
    if sys.platform == "win32":
        # The first match can be an old package with only codex.exe remaining.
        for folder in os.get_exec_path():
            p = Path(folder.strip('"'))
            if p.is_absolute():
                yield str(p / "codex.exe")
    elif sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            for app in ("Codex.app", "ChatGPT.app"):
                yield str(mac_cli(base / app))


def resolve_codex():
    global _cached, _refresh_at
    with _LOCK:
        now = time.monotonic()
        if _cached and now < _refresh_at and _intact(_cached):
            return _cached
        registered = _registered() if sys.platform == "win32" else None
        if registered and _intact(registered):
            candidate = registered
        else:
            candidate = next((x for x in _candidates() if _intact(x)), None)
        if not candidate:
            _cached = None
            raise RuntimeUnavailable("No complete local Codex runtime found")
        _cached = str(candidate)
        _refresh_at = now + (20 if registered or sys.platform != "win32" else 5)
        return _cached


def is_outdated(executable):
    if not executable:
        return False
    try:
        return Path(resolve_codex()) != Path(executable)
    except RuntimeUnavailable:
        # Keep a running reader when no replacement has been verified.
        return False


def child_environment(exe, env):
    result = dict(env)
    if not _packaged(exe):
        return result
    folder = str(Path(exe).parent)
    for key in list(result):
        if key.upper() in (
            "CODEX_APP_RUNTIME_CLI_PATH",
            "CODEX_CODE_MODE_HOST",
            "CODEX_CODE_MODE_HOST_PATH",
        ):
            result.pop(key)
    var = next((k for k in result if k.upper() == "PATH"), "PATH")
    keep = [
        p
        for p in result.get(var, "").split(os.pathsep)
        if p and not _packaged(Path(p.strip('"')) / "codex.exe")
    ]
    result[var] = os.pathsep.join([folder, *keep])
    return result
