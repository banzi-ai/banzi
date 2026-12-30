"""Launch the installed Windows desktop and one private loopback server per user."""

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time

# ruff: noqa: E402
# Wheel files live inside a private, versioned installation. Never add them to the user's Python.
_DEPS = Path(__file__).resolve().parent / "deps"
if sys.platform == "win32" and _DEPS.is_dir():
    _DLLS = os.add_dll_directory(str(_DEPS / "pywin32_system32"))
    sys.path[:0] = [str(_DEPS), str(_DEPS / "win32"), str(_DEPS / "win32" / "lib")]

import psutil
if sys.platform == "win32":
    import msvcrt
    import win32api
    import win32con
    import win32crypt
    import win32gui
    import win32process
    import win32security

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from shared_gateway import LOCAL, Gateway, Identities, require

from shared_scope import Scope

HOME = Path.home() / ".codex"
CFG = HERE / "desktop.json"
ACTIVE = HERE / "active.dpapi"
CONFIG_AT_IMPORT = hashlib.sha256(CFG.read_bytes()).hexdigest() if CFG.exists() else None
forbidden_env = ("CODEX_APP_SERVER_WS_URL", "CODEX_APP_SERVER_FORCE_CLI", "CODEX_ELECTRON_USER_DATA_PATH")


def setup(*, check_only=False):
    global APP, CLI, MAIN, NODE, ARGV, HOME
    require(sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode)
    root = Path(os.environ["LOCALAPPDATA"]) / "BanziCommunityShared"
    require(
        HERE.parent == root
        and (HERE.name == "current" or (check_only and re.fullmatch(r"stage-[0-9a-f]{32}", HERE.name)))
    )
    for p in (HERE.parent, HERE, CFG, HERE / "descriptor.json"):
        private(p)
    cfg = json.loads(CFG.read_bytes())
    descriptor = json.loads((HERE / "descriptor.json").read_bytes())
    APP = Path(cfg["app"])
    require(
        APP.parent.parent == Path(os.environ["ProgramFiles"]) / "WindowsApps"
        and APP.name == "app"
        and APP.resolve(strict=True) == APP
        and re.fullmatch(r"OpenAI\.Codex_[0-9.]+_x64__2p2nqsd0c76g0", APP.parent.name)
    )
    MAIN = APP / "ChatGPT.exe"
    CLI = APP / "resources" / "codex.exe"
    NODE = CLI.parent / "cua_node" / "bin" / "node_repl.exe"
    require(descriptor["version"] == 1)
    python = Path(descriptor["python"])
    require(
        python.name.lower() == "python.exe"
        and python.resolve(strict=True) == python
        and Path(sys.executable).resolve().parent == python.parent
        and checksum(python) == descriptor["python_sha256"]
    )
    ARGV = [str(python), "-I", "-B", "-X", "utf8", str(HERE / "transport.py")]
    require(checksum(HERE / "transport.py") == descriptor["transport_sha256"])
    require(
        set(cfg["modules"])
        == {
            "desktop.py",
            "shared_scope.py",
            "shared_gateway.py",
            "transport.py",
            "provider_config.py",
            "settings.py",
            "shared_install.py",
        }
    )
    for name, digest in cfg["modules"].items():
        private(HERE / name)
        require(checksum(HERE / name) == digest)
    require(not any(k in os.environ for k in forbidden_env))
    host, source, HOME = (Path(cfg[key]) for key in ("host", "source", "home"))
    require(
        host == root.parent / "BanziCommunity"
        and source.is_absolute()
        and source.resolve(strict=True) == source
        and source.is_dir()
        and not source.is_relative_to(host)
        and HOME.resolve(strict=True) == HOME
        and HOME.is_dir()
        and cfg["provider"] in {"openai", "banzi_api"}
        and re.fullmatch("[a-f0-9]{64}", cfg["route"])
        and (HOME == source or (cfg["provider"] == "banzi_api" and HOME == host / ".codex-community"))
    )
    require(
        "CODEX_HOME" not in os.environ
        or Path(os.environ["CODEX_HOME"]).resolve(strict=True) in (HOME, source)
    )
    require(sandbox_ok())
    require(
        set(cfg["binaries"])
        == {
            "ChatGPT.exe",
            "resources/codex.exe",
            "resources/app.asar",
            "resources/cua_node/bin/node_repl.exe",
            "resources/codex-command-runner.exe",
            "resources/codex-windows-sandbox-setup.exe",
            "resources/codex-windows-sandbox-service.exe",
        }
    )
    for rel, digest in cfg["binaries"].items():
        require(checksum(APP / rel) == digest)
    # Read only live owner bindings, never a copied allowlist of session IDs.
    return Scope(host, standalone=True, home=HOME, provider=cfg["provider"])


def resolve_route(cfg, incoming=None):
    """Reopen from the same local configuration, or use the one-time automatic launch pipe."""
    from shared_install import route_id

    provider = None
    if incoming is not None:
        provider, source = incoming
        require(source == Path(cfg["source"]) and provider is not None)
    elif cfg["provider"] == "banzi_api":
        from provider_config import detect

        provider = detect(Path(cfg["source"]), Path(cfg["host"]) / ".codex-community", "api")
        require(provider is not None)
    require(cfg["provider"] == ("banzi_api" if provider is not None else "openai"))
    require(HOME == Path(cfg["home"]) and cfg["route"] == route_id(provider, HOME))
    return provider


def execution_options(port, digest, provider):
    """Only the backend needs API credentials. Keep the UI and command line clean."""
    from shared_install import env_for_owner

    argv = options(port, digest)
    ui = env_for_owner(HOME)
    if provider is not None and provider.variable:
        ui = {k: v for k, v in ui.items() if k.upper() != provider.variable.upper()}
    backend = ui.copy()
    if provider is None:
        argv.extend(["-c", 'model_provider="openai"'])
    else:
        provider.apply(argv, backend)
    return argv, backend, ui


def options(port, digest):
    require(1024 <= port <= 65535 and re.fullmatch(r"[a-f0-9]{64}", digest))
    return [
        str(CLI),
        "app-server",
        "--listen",
        f"ws://{LOCAL}:{port}",
        "--ws-auth",
        "capability-token",
        "--ws-token-sha256",
        digest,
        "-c",
        "features.hooks=false",
        "-c",
        "notify=[]",
        "-c",
        "features.code_mode_host=true",
        "--analytics-default-enabled",
        "-c",
        "features.prefer_mxc=true",
        "-c",
        "features.statsig_gates=true",
        "-c",
        "plugins.codex-app-tools@openai-bundled.mcp_servers.codex_app.enabled=true",
        "-c",
        "features.windows_sandbox_service=true",
        "--plugin-mcp-launch-cwd",
        "unified-computer-use@openai-bundled",
        "cua_repl",
        str(HOME),
        "--mcp-launch-cwd",
        "node_repl",
        str(NODE),
        str(HOME),
        "--mcp-launch-cwd",
        "artifact_session",
        str(NODE),
        str(HOME),
    ]


def sandbox_ok():
    try:
        service = psutil.win_service_get("CodexSandboxService.OpenAI.Codex")
        return service.status() == "running" and service.start_type() == "automatic"
    except Exception:
        return False


class DesktopRunning(PermissionError):
    pass


class StartupReported(RuntimeError):
    pass


def foreground_existing():
    """Handle a second shortcut click without creating another Codex window."""
    windows = []

    def consider(handle, unused):
        if not win32gui.IsWindowVisible(handle) or win32gui.GetWindow(handle, win32con.GW_OWNER):
            return True
        if win32gui.GetClassName(handle) != "Chrome_WidgetWin_1":
            return True
        try:
            process = psutil.Process(win32process.GetWindowThreadProcessId(handle)[1])
            image = Path(process.exe())
            if (
                image.name.lower() == "chatgpt.exe"
                and image.parent.name == "app"
                and image.parents[2] == Path(os.environ["ProgramFiles"]) / "WindowsApps"
                and image.parents[1].name.startswith("OpenAI.Codex_")
                and process.username() == psutil.Process().username()
            ):
                windows.append(handle)
        except psutil.Error:
            pass
        return True

    win32gui.EnumWindows(consider, None)
    if not windows:
        return False
    window = windows[0]
    if win32gui.IsIconic(window):
        win32gui.ShowWindow(window, win32con.SW_RESTORE)
    win32gui.SetForegroundWindow(window)
    return True


def notice(reason):
    messages = {
        "open": "主窗口已经在运行，未另开窗口。若要切换服务，请等任务完成后从托盘完全退出，再打开原快捷方式。",
        "active": "请使用已运行的主窗口。",
        "check": "共享执行服务启动检查未通过，可能是 Codex 已升级。请重新核对桌面版本。可以从 Windows 应用列表正常启动 ChatGPT。",
        "failed": "未能启动共享执行服务。已有任务保持原状。请核对桌面应用、班子安装和启动状态。",
        "lost": "与执行服务的连接已断开。请保留当前工作，确认任务已完成后再重开主窗口，不要重复提交。",
    }
    win32api.MessageBox(0, messages[reason], "Codex · 班子", win32con.MB_OK | win32con.MB_ICONINFORMATION)


def cold():
    require(sandbox_ok())
    ensure_closed()


def ensure_closed():
    for process in psutil.process_iter():
        try:
            name = process.name().lower()
            if name == "chatgpt.exe" or (
                name == "codex.exe" and Path(process.exe()).parent.name.lower() == "app"
            ):
                raise DesktopRunning("Desktop must already be completely closed")
        except psutil.NoSuchProcess:
            pass


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def private(path):
    require(path.resolve(strict=True) == path and not path.is_symlink())
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    allowed = {win32security.ConvertSidToStringSid(sid), "S-1-5-18"}
    info = win32security.GetFileSecurity(
        str(path), win32security.DACL_SECURITY_INFORMATION | win32security.OWNER_SECURITY_INFORMATION
    )
    # Windows may stamp new files with this token's default Administrators owner.
    # Do not grant the group access. ACL entries must still be just this user or SYSTEM.
    owner = win32security.ConvertSidToStringSid(info.GetSecurityDescriptorOwner())
    require(
        owner in allowed
        or (
            owner == "S-1-5-32-544"
            and owner
            == win32security.ConvertSidToStringSid(
                win32security.GetTokenInformation(token, win32security.TokenOwner)
            )
        )
    )
    acl = info.GetSecurityDescriptorDacl()
    require(acl and acl.GetAceCount())
    for i in range(acl.GetAceCount()):
        require(win32security.ConvertSidToStringSid(acl.GetAce(i)[-1]) in allowed)


@contextlib.contextmanager
def exclusive():
    file = HERE.parent / "host.lck"
    private(file)
    with file.open("r+b") as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def stale_endpoint():
    # Only the exclusive launcher may remove a record left by its dead predecessor.
    if not os.path.lexists(ACTIVE):
        return
    private(ACTIVE)
    existing = ACTIVE.read_bytes()
    meta = json.loads(win32crypt.CryptUnprotectData(existing, None, None, None, 1)[1])
    require(meta["v"] == 1 and meta["base"] == str(HERE))
    for who in ("gateway", "backend", "desktop"):
        pid, created = meta[who]
        try:
            require(psutil.Process(pid).create_time() != created)
        except psutil.NoSuchProcess:
            pass
    require(ACTIVE.read_bytes() == existing)
    ACTIVE.unlink()


@contextlib.contextmanager
def publish(url, ids):
    require(not os.path.lexists(ACTIVE))

    def identity(pid):
        return [pid, psutil.Process(pid).create_time()]

    state = dict(
        v=1,
        url=url,
        base=str(HERE),
        gateway=identity(os.getpid()),
        backend=identity(ids.backend.pid),
        desktop=identity(ids.desktop.pid),
    )
    encrypted = win32crypt.CryptProtectData(json.dumps(state).encode(), None, None, None, None, 1)
    temp = HERE / ("pending-" + secrets.token_hex(8) + ".dpapi")
    with temp.open("xb") as f:
        f.write(encrypted)
    try:
        private(temp)
        temp.rename(ACTIVE)
        try:
            yield
        finally:
            if ACTIVE.is_file() and ACTIVE.resolve() == ACTIVE and ACTIVE.read_bytes() == encrypted:
                ACTIVE.unlink()
    finally:
        if temp.is_file() and temp.resolve() == temp and temp.read_bytes() == encrypted:
            temp.unlink()


def wait_for_backend(ids, port):
    from shared_gateway import pid_for_flow

    for _ in range(100):
        require(ids.backend.poll() is None)
        try:
            with socket.create_connection((LOCAL, port), timeout=0.4) as sock:
                target = {"pid": ids.backend.pid, "opening": True} if sys.platform == "darwin" else {}
                require(ids.server(pid_for_flow(sock.getpeername(), sock.getsockname(), **target)))
                return
        except (ConnectionRefusedError, TimeoutError):
            time.sleep(0.08)
    raise TimeoutError()


def idle_snapshot(gw):
    """Do not subscribe or persist any response. Return only in-memory loaded IDs."""
    with gw.upstream() as ws:
        counter = 0

        def call(method, params):
            nonlocal counter
            counter += 1
            ws.send(json.dumps(dict(id=counter, method=method, params=params)))
            deadline = time.monotonic() + 6
            for _ in range(200):
                require(time.monotonic() < deadline)
                frame = json.loads(ws.recv(timeout=max(0.05, deadline - time.monotonic())))
                if "method" in frame:
                    require("id" not in frame)
                    continue
                require(
                    frame.get("id") == counter and "error" not in frame and type(frame.get("result")) is dict
                )
                return frame["result"]
            raise TimeoutError()

        call(
            "initialize",
            dict(
                clientInfo=dict(name="single_window_idle_check", version="1.0"),
                capabilities=dict(experimentalApi=True),
            ),
        )
        ws.send(json.dumps(dict(method="initialized", params={})))
        ids = set()
        cursor = None
        for _ in range(64):
            page = call("thread/loaded/list", dict(limit=100, cursor=cursor))
            require(type(page.get("data")) is list)
            for tid in page["data"]:
                require(isinstance(tid, str) and tid and tid not in ids)
                ids.add(tid)
            nxt = page.get("nextCursor")
            if nxt is None or nxt == "":
                break
            require(type(nxt) is str and nxt != cursor)
            cursor = nxt
        else:
            raise ValueError("unstable loaded list")
        for tid in ids:
            # Only request metadata. Do not log, inspect or save conversation bodies.
            meta = call("thread/read", dict(threadId=tid, includeTurns=False))["thread"]
            require(meta["id"] == tid and meta.get("status", {}).get("type") == "idle")
            del meta
        return frozenset(ids)


def retire_after_idle(gw, ids, delay=2.0):
    """No forced shutdown on a timeout, an unknown state, or a surviving desktop."""
    gw.retiring.set()
    gw.stop_listening()
    while ids.desktop is not None and ids.desktop.poll() is None and ids.backend.poll() is None:
        time.sleep(delay)
    with gw.worker_gate:
        previous = None
        safe = 0
        while ids.backend.poll() is None:
            try:
                require(not gw.desktop_up.is_set() and ids.server(ids.backend.pid))
                snapshot = idle_snapshot(gw)
                require(isinstance(snapshot, frozenset))
                safe = safe + 1 if previous == snapshot else 1
                previous = snapshot
                if safe >= 3 and ids.backend.poll() is None:
                    require(
                        (ids.desktop is None or ids.desktop.poll() is not None)
                        and not gw.desktop_up.is_set()
                        and ids.server(ids.backend.pid)
                    )
                    # Only an app-server handle owned by this launcher, never an existing PID.
                    if not ids.backend.stdin.closed:
                        ids.backend.stdin.close()
                    try:
                        ids.backend.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        require(ids.server(ids.backend.pid) and idle_snapshot(gw) == snapshot)
                        if ids.backend.poll() is None:
                            ids.backend.terminate()
                            ids.backend.wait(timeout=5)
                    return
            except Exception:
                safe = 0
                previous = None
            if ids.backend.poll() is None:
                time.sleep(delay)


def launch_once(scope, provider):
    """The current app and all active turns retain their original owner."""
    require(Path(sys.executable).name.lower() == "pythonw.exe")
    ids = Identities(MAIN, CLI, ARGV)
    with exclusive():
        cold()
        # The installer uses this same interprocess lock for an atomic version swap.
        require(checksum(CFG) == CONFIG_AT_IMPORT)
        stale_endpoint()
        token = secrets.token_urlsafe(40)
        with socket.socket() as sock:
            sock.bind((LOCAL, 0))
            port = sock.getsockname()[1]
        gw = Gateway(port, ids, token, scope, sandbox_ok)
        args, backend, ui = execution_options(port, hashlib.sha256(token.encode()).hexdigest(), provider)
        ids.backend = subprocess.Popen(
            args,
            env=backend,
            cwd=HOME,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            wait_for_backend(ids, port)
            desktop_url = gw.start(True)
            worker_url = gw.start(False)
            cold()
            ids.desktop = subprocess.Popen(
                [str(MAIN)],
                cwd=APP,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=dict(ui, CODEX_APP_SERVER_WS_URL=desktop_url),
            )
            ids.started.set()
            require(gw.bound.wait(45) and gw.desktop_up.is_set() and ids.desktop.poll() is None)
            require(sandbox_ok())
            with publish(worker_url, ids):
                while ids.desktop.poll() is None and ids.backend.poll() is None:
                    if not sandbox_ok() or gw.retiring.wait(0.5):
                        break
                gw.retiring.set()
            # Normal exit also closes the socket. Allow the desktop to exit
            # before declaring a loss. A dialog must never hold the idle drain.
            try:
                ids.desktop.wait(timeout=5)
            except subprocess.TimeoutExpired:
                threading.Thread(target=notice, args=("lost",), daemon=True).start()
        except Exception as exc:
            if ids.desktop is not None:
                gw.retiring.set()
                threading.Thread(target=notice, args=("failed",)).start()
                raise StartupReported() from exc
            raise
        finally:
            gw.retiring.set()
            if ids.desktop is None:
                # No desktop was launched, no capability published or work admitted.
                gw.stop_listening()
                if ids.backend.poll() is None:
                    ids.backend.terminate()
                    ids.backend.wait(timeout=5)
            else:
                retire_after_idle(gw, ids)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--launch", action="store_true")
    group.add_argument("--preflight", action="store_true")
    group.add_argument("--auto", action="store_true")
    group.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    try:
        if args.recover:
            # The installer has detected a record left behind by a previous run.
            require(HERE == Path(os.environ["LOCALAPPDATA"]) / "BanziCommunityShared" / "current")
            with exclusive():
                stale_endpoint()
            return 0
        incoming = None
        if args.auto and json.loads(CFG.read_bytes())["provider"] == "banzi_api":
            from shared_install import read_request

            incoming = read_request(sys.stdin.buffer if sys.stdin else os.fdopen(0, "rb", closefd=False))
        if not args.preflight:
            cold()
        scope = setup(check_only=args.preflight)
        if args.preflight:
            bindings = scope.list_bindings()
            require(bool(bindings))
            if sys.stdout:
                print("Checked", len({b["member"] for b in bindings}), "members,", len(bindings), "bindings")
        else:
            require(checksum(CFG) == CONFIG_AT_IMPORT)
            cfg = json.loads(CFG.read_bytes())
            require(not args.auto or cfg["provider"] == "openai" or incoming is not None)
            launch_once(scope, resolve_route(cfg, incoming))
        return 0
    except Exception as e:
        if args.auto and isinstance(e, DesktopRunning):
            return 20
        if sys.stderr:
            print("Unavailable", type(e).__name__, file=sys.stderr)
        if args.launch and not isinstance(e, StartupReported):
            if isinstance(e, DesktopRunning):
                with contextlib.suppress(Exception):
                    if foreground_existing():
                        return 0
                notice("active" if ACTIVE.is_file() else "open")
            else:
                notice("check" if isinstance(e, (PermissionError, FileNotFoundError)) else "failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
