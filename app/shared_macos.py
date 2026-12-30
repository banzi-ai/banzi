"""Connect the owner's Mac desktop once per start. Never take over a running window."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import mmap
import os
from pathlib import Path
import plistlib
import secrets
import socket
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    if sys.platform == "darwin":
        from mac_dependencies import activate

        if not activate():
            raise SystemExit("Banzi macOS desktop libraries unavailable")

import psutil  # noqa: E402
import provider_config  # noqa: E402
import settings  # noqa: E402
import shared_mac_route as route  # noqa: E402
from codex_runtime import mac_cli  # noqa: E402
from shared_desktop import wait_for_backend, retire_after_idle  # noqa: E402
from shared_gateway import Gateway, Identities, LOCAL, MAC_REQUIREMENT, require  # noqa: E402
from shared_install import FLAGS, eligible, env_for_owner, mac_enabled, pipe_request, read_request  # noqa: E402
from shared_scope import Scope  # noqa: E402

NAMES = {"ChatGPT", "Codex"}
DEVNULL = subprocess.DEVNULL
QUIET = dict(stdin=DEVNULL, stderr=DEVNULL)
PHASES = {
    "ready": ("共享服务已连接，已核验桌面进程和本人会话。", "Verified shared desktop connected."),
    "pending": ("已有桌面或任务在运行，保留原状。", "Existing desktop or tasks left running."),
    "unsupported": ("应用签名、共享功能或 Python 环境不符合要求，未接入。",
                    "Unsupported application signature, sharing capability or Python environment."),
    "unverified": ("未能核验共享连接，已阻止班子向原会话写入。",
                   "Desktop verification failed. Shared writes blocked."),
    "unavailable": ("本次共享未就绪，未关闭原窗口或迁移对话。",
                    "Sharing unavailable. Existing windows and conversations left in place."),
}


def _identity(path):
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
            and info.st_uid in {0, os.getuid()} and not info.st_mode & 0o022)
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


@dataclass(frozen=True)
class Bundle:
    main: Path
    cli: Path
    archive: Path
    stamp: tuple

    def intact(self):
        try:
            return self.stamp == tuple(_identity(p) for p in (self.main, self.cli, self.archive))
        except (OSError, ValueError, PermissionError):
            return False


def verify(bundle):
    require(bundle.name in {name + ".app" for name in NAMES} and bundle.resolve(strict=True) == bundle)
    base = bundle / "Contents"
    info = plistlib.loads((base / "Info.plist").read_bytes())
    name = info["CFBundleExecutable"]
    require(name in NAMES and info["CFBundleIdentifier"] in {"com.openai.codex", "com.openai.chat"})
    main, cli, archive = base / "MacOS" / name, mac_cli(bundle), base / "Resources/app.asar"
    image = Bundle(main, cli, archive, tuple(_identity(p) for p in (main, cli, archive)))
    require(os.access(main, os.X_OK) and os.access(cli, os.X_OK))
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "--deep", "-R=" + MAC_REQUIREMENT, str(bundle)],
        **QUIET, stdout=DEVNULL, check=True, timeout=90,
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R=" + MAC_REQUIREMENT, str(cli)],
        **QUIET, stdout=DEVNULL, check=True, timeout=30,
    )
    require(image.intact())
    with archive.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as code:
        require(code.find(b"CODEX_APP_SERVER_WS_URL") >= 0)
    help_text = subprocess.run(
        [str(cli), "app-server", "--help"], **QUIET, stdout=subprocess.PIPE, check=True, timeout=15,
        env=env_for_owner(Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))),
    ).stdout
    require(all(word in help_text for word in (b"--listen", b"--ws-auth", b"--ws-token-sha256")))
    require(image.intact())
    return image


def installed():
    options = [
        parent / (name + ".app")
        for parent in (Path("/Applications"), Path.home() / "Applications") for name in NAMES
        if mac_cli(parent / (name + ".app")).is_file()
    ]
    require(len(options) == 1)
    return verify(options[0])


def desktop_running():
    # Include another installed copy, even outside /Applications. An uncertain
    # identity is never permission to start a second window.
    for proc in psutil.process_iter(["name", "uids"]):
        if proc.info["name"] not in NAMES:
            continue
        if proc.info["uids"] and proc.info["uids"].effective != os.getuid():
            continue
        try:
            if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            pass
    return False


def options(image, home, port, digest, provider):
    require(1024 <= port <= 65535 and len(digest) == 64)
    args = [str(image.cli), "app-server", "--listen", f"ws://{LOCAL}:{port}",
            "--ws-auth", "capability-token", "--ws-token-sha256", digest,
            "-c", "features.hooks=false", "-c", "notify=[]"]
    ui = env_for_owner(home)
    if provider and provider.variable:
        ui = {k: v for k, v in ui.items() if k.upper() != provider.variable.upper()}
    backend = ui.copy()
    if provider is None:
        args.extend(["-c", 'model_provider="openai"'])
    else:
        provider.apply(args, backend)
    return args, backend, ui


@contextmanager
def exclusive(host):
    import fcntl

    folder = host / ".private"
    require(folder.resolve(strict=True) == folder and folder.stat().st_uid == os.getuid()
            and not folder.stat().st_mode & 0o077)
    path = folder / "shared-mac.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb+") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                and not info.st_mode & 0o077)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run_gateway(image, home, provider, scope, report, admit):
    ids = Identities(image.main, image.cli, route.argv())
    require(image.intact())
    if desktop_running():
        return report("pending")
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        port = sock.getsockname()[1]
    token = secrets.token_urlsafe(40)
    args, backend, ui = options(image, home, port, hashlib.sha256(token.encode()).hexdigest(), provider)
    gateway = Gateway(port, ids, token, scope, image.intact)
    ids.backend = subprocess.Popen(args, cwd=home, env=backend, stdin=subprocess.PIPE,
                                   stdout=DEVNULL, stderr=DEVNULL)
    try:
        wait_for_backend(ids, port)
        desktop_url = gateway.start(True)
        worker_url = gateway.start(False)
        # The slow signature and server checks must not authorize opening
        # a window after the supervisor stopped or a new task arrived.
        if not admit():
            return report("pending")
        require(image.intact())
        if desktop_running():
            return report("pending")
        ids.desktop = subprocess.Popen(
            [str(image.main)], cwd=home, env=dict(ui, CODEX_APP_SERVER_WS_URL=desktop_url),
            stdout=DEVNULL, **QUIET,
        )
        ids.started.set()
        require(gateway.bound.wait(45) and gateway.desktop_up.is_set() and image.intact())
        with route.publish(worker_url, ids, home, provider):
            require(route.is_live(home, provider) and gateway.desktop_up.is_set())
            report("ready")
            while ids.desktop.poll() is None and ids.backend.poll() is None:
                if gateway.retiring.wait(1) or not image.intact():
                    break
            gateway.retiring.set()
    finally:
        gateway.retiring.set()
        if ids.desktop is None:
            # This particular child has never accepted a desktop or worker.
            gateway.stop_listening()
            if ids.backend.poll() is None:
                ids.backend.terminate()
                ids.backend.wait(timeout=5)
        else:
            report("unverified")
            retire_after_idle(gateway, ids)


def _gateway():
    sent = False

    def report(state):
        nonlocal sent
        if not sent:
            sent = True
            try:
                print(state, flush=True)
                sys.stdout.close()
            except OSError:
                pass

    def admit():
        print("confirm", flush=True)
        return sys.stdin.buffer.readline(4) == b"go\n"

    try:
        require(sys.platform == "darwin" and sys.flags.isolated and sys.dont_write_bytecode
                and sys.flags.utf8_mode and os.getuid() != 0)
        os.umask(0o077)
        payload = sys.stdin.buffer.readline(65537)
        require(payload.endswith(b"\n"))
        provider, home = read_request(io.BytesIO(payload[:-1]))
        require(home == Path(os.environ["CODEX_HOME"]))
        root = settings.data_root()
        if desktop_running():
            return report("pending")
        try:
            route.argv()
            image = installed()
        except Exception:
            return report("unsupported")
        scope = Scope(root, standalone=True, home=home, provider="banzi_api" if provider else "openai")
        # Validate the store even for a new team with no threads yet. Scope
        # resolves each later request against the live, unique owner binding.
        scope.list_bindings()
        with exclusive(root):
            if desktop_running():
                return report("pending")
            route.clear_stale()
            run_gateway(image, home, provider, scope, report, admit)
    except Exception:
        report("unavailable")


def _launch(home, provider, admit):
    env = env_for_owner(home)
    if provider and provider.variable:
        env = {k: v for k, v in env.items() if k.upper() != provider.variable.upper()}
    child = subprocess.Popen(
        [sys.executable, *FLAGS, str(HERE / "shared_macos.py"), "--gateway"],
        cwd=HERE, env=env, start_new_session=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=DEVNULL,
    )
    # Only the anonymous pipe carries provider credentials. EOF without an
    # explicit second message cancels startup before the desktop is opened.
    with child.stdout, child.stdin:
        child.stdin.write(pipe_request(provider, home) + b"\n")
        child.stdin.flush()
        state = child.stdout.readline(32).decode("ascii").strip()
        if state == "confirm":
            if not admit():
                return "pending"
            child.stdin.write(b"go\n")
            child.stdin.flush()
            state = child.stdout.readline(32).decode("ascii").strip()
    return state if state in PHASES else "unavailable"


def start(root, stopping, app):
    import updater

    home = eligible(root)
    provider = provider_config.active()
    dedicated = root / ".codex-community"
    require(mac_enabled() and home and app.t.root == root)
    require(home == provider_config.source_home() or (
        provider is not None and home == dedicated and home == provider_config.execution_home(dedicated)
    ))

    def admit():
        return (not stopping.is_set() and home == eligible(root)
                and provider == provider_config.active() and not updater.busy(app))

    told = False
    while not stopping.is_set():
        if route.is_live(home, provider):
            return "ready"
        if route.busy() or desktop_running() or updater.busy(app):
            if not told:
                print(settings.tr("等待原桌面自然退出和班子空闲。无需关闭正在工作的窗口。",
                                  "Waiting for the current desktop to exit naturally and Banzi to be idle."), flush=True)
                told = True
            if stopping.wait(2):
                break
            continue
        if stopping.wait(1) or home != eligible(root) or provider != provider_config.active():
            break
        if desktop_running() or not admit():
            continue
        # Unpackaged runs don't have an update supervisor.
        gate = getattr(app, "update_gate", None)
        if gate is not None and not gate.enter():
            break
        try:
            if stopping.is_set():
                break
            state = _launch(home, provider, admit)
        finally:
            if gate is not None:
                gate.leave()
        # "pending" is returned only before opening a desktop. Never reopen
        # a window the user has quit after a successful connection.
        if state != "pending":
            return state
    return "pending"


def on_start(root, *, stopping, app):
    try:
        state = start(root, stopping, app)
    except Exception:
        state = "unavailable"
    print(settings.tr(*PHASES[state]), flush=True)


def _selfcheck():
    """Check actual macOS ownership and loopback access, without opening a user session."""
    from shared_gateway import pid_for_flow

    require(sys.platform == "darwin" and os.getuid() and sys.flags.isolated)
    image = installed()
    Identities(image.main, image.cli, route.argv())
    with socket.socket() as listener:
        listener.bind((LOCAL, 0))
        listener.listen()
        listener.settimeout(3)
        with socket.create_connection(listener.getsockname(), timeout=3) as sender:
            with listener.accept()[0] as receiver:
                require(receiver.getpeername() == sender.getsockname())
                require(pid_for_flow(receiver.getpeername(), receiver.getsockname(), pid=os.getpid()) == os.getpid())
    print("Mac 官方应用、进程身份和本机连接检查通过。")
    if desktop_running():
        print("已检测到桌面窗口。请等待它自然退出，不会打断当前任务。")


def main():
    if sys.argv[1:] == ["--gateway"]:
        _gateway()
        return 0
    if sys.argv[1:] != ["--check"]:
        return 2
    try:
        _selfcheck()
    except Exception:
        print("Mac 预检未通过。请核对客户端签名和版本、Python 环境、进程权限及原有安装位置。保留原状。",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
