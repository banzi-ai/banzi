"""Banzi Community CLI. Start the demo without contacting external services."""

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path

import settings
from settings import PORT, VERSION, data_root, language, tr

BASE = Path(__file__).resolve().parent
EGO_DOWNLOAD = "https://lite.ego.app/download"
DEMO_PORT = 17834


def prepare(root):
    root = Path(root)
    if root.name != "BanziCommunity" or not root.is_absolute():
        raise ValueError("Unexpected data location")
    for folder in [root, root / ".private", root / ".codex-community", root / "项目"]:
        if folder.resolve() != folder or folder.is_symlink():
            raise ValueError("Linked data directory")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    home = root / ".codex-community"
    # Set only for this process tree. Never edit a shell profile.
    os.environ["CODEX_HOME"] = str(home)
    return home


@contextmanager
def single_writer(root):
    # A second instance on another port must not read or replay a live queue.
    with (root / ".private" / "instance.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError(
                tr("已有社区版实例运行。", "Another community instance is running.")
            ) from None
        yield


def check(install=False):
    from native import Rejected, codex_executable

    ok = True

    def line(name, passed):
        nonlocal ok
        ok = ok and passed
        print(("[OK] " if passed else "[--] ") + name)

    line("Windows / macOS", sys.platform in ("win32", "darwin"))
    line("Python 3.12+", sys.version_info >= (3, 12))
    try:
        codex_executable()
        line("Codex CLI", True)
    except Rejected:
        line("Codex CLI", False)
    node = shutil.which("node")
    try:
        line(
            "Node.js 22+",
            bool(node)
            and int(
                subprocess.check_output([node, "--version"], text=True, timeout=10)
                .lstrip("v")
                .split(".")[0]
            )
            >= 22,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        line("Node.js 22+", False)
    if sys.platform == "darwin":
        for module in ["cryptography", "keyring"]:
            line(module, importlib.util.find_spec(module) is not None)
    ego = shutil.which("ego-browser")
    line("Ego CLI", bool(ego))
    if not ego:
        print(EGO_DOWNLOAD)
        if install:
            webbrowser.open(EGO_DOWNLOAD)
            print(
                tr(
                    "请在官网安装 Ego，完成初始配置并重新运行安装。",
                    "Install Ego from the official download, finish setup, then rerun setup.",
                )
            )
    manifest = BASE / "node_modules"
    modules = ["@larksuite/channel", "@larksuiteoapi/node-sdk", "qrcode"]

    def installed():
        return all(
            (manifest / m / "package.json").is_file()
            and (manifest / m).resolve() == manifest / m
            for m in modules
        )

    if install and ok and not installed():
        if manifest.exists() or manifest.is_symlink():
            raise RuntimeError(
                tr(
                    "依赖目录不完整，请在全新解压目录重试。",
                    "Partial dependencies. Retry in a fresh copy.",
                )
            )
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise RuntimeError("npm missing")
        subprocess.run(
            [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=BASE,
            check=True,
        )
    line("Feishu SDK / QR", installed())
    return ok


def _login_env(home):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("BANZI_", "CODEX_", "OPENAI_"))
    }
    env["CODEX_HOME"] = str(home)
    return env


def signed_in(home):
    """Use Codex's own credential store (including the system keychain)."""
    from codex_runtime import child_environment
    from native import codex_executable

    cli = codex_executable()
    try:
        result = subprocess.run(
            [cli, "login", "status"],
            cwd=home,
            env=child_environment(cli, _login_env(home)),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # Some versions report success on stderr. Never relay account details.
    return result.returncode == 0 and any(
        re.match(rb"Logged in (?:using|with|via) ChatGPT\b", line.strip(), re.I)
        for stream in (result.stdout, result.stderr) for line in stream.splitlines()
    )


def _mac_start(root, *, stopping, app):
    # Old updaters run check in the original venv. Bootstrap the optional
    # desktop libraries only after admission, outside the listener thread.
    try:
        from mac_dependencies import prepare
        if stopping.is_set():
            return
        if not prepare():
            raise RuntimeError("Missing desktop libraries")
        if stopping.is_set():
            return
        from shared_macos import on_start
        on_start(root, stopping=stopping, app=app)
    except Exception:
        print(tr("Mac 桌面共享未就绪，请检查桌面依赖和安装目录。班子继续运行。",
                 "Mac desktop sharing unavailable. Check dependencies and installation. Banzi is still running."),
              file=sys.stderr, flush=True)


def serve(team, port, launch_browser):
    from reviews import service as review_service
    from site_app import listen

    with listen(team, port) as http:
        app = http.app
        gate = None
        stopping = threading.Event()
        jobs = [lambda: app.d.service(stopping), lambda: team.watch_records(stopping)]
        live = not getattr(team, "demo", False)
        if live:
            import horse_plans
            import local_sidebar
            import space_service
            from space_guard import startup

            from shared_install import mac_enabled

            if ((sys.platform == "win32" or mac_enabled()) and not settings.desktop()
                    and getattr(team, "mockapi", None) is None and getattr(team, "root", None) == data_root()):
                # Same admission point on setup, run and first boot after an idle upgrade.
                # Never touch a shortcut or start a desktop from check, demo or staging.
                if mac_enabled():
                    on_start = _mac_start
                else:
                    from shared_install import on_start

                jobs.append(lambda: on_start(team.root, stopping=stopping, app=app))
            jobs.append(app.f.listener)
            jobs.append(lambda: review_service(team, stopping))
            jobs.append(lambda: startup(team, stopping, gate))
            # run() admits these jobs only after the update gate is installed.
            jobs.append(lambda: space_service.serve(team, stopping, gate=gate))
            jobs.append(lambda: horse_plans.serve(app.d, stopping, gate=gate))
            if local_sidebar.enabled(team):
                team.local_sidebar = local_sidebar.LocalSidebar(team)
                jobs.append(lambda: team.local_sidebar.serve(stopping, gate))
        admitted = threading.Event()

        def run(job):
            admitted.wait()
            if not stopping.is_set():
                job()

        workers = []
        try:
            if live and getattr(team, "update_worker", None):
                import live_units

                live_units.attach(http)
            for job in jobs:
                thread = threading.Thread(target=run, args=(job,), daemon=True)
                thread.start()
                workers.append(thread)
            if getattr(team, "update_worker", None):
                import updater

                gate = updater.ready(http, team.update_worker)
            admitted.set()
            url = f"http://127.0.0.1:{http.server_port}/"
            print(url, flush=True)
            if launch_browser:
                webbrowser.open(url)
            http.serve_forever()
        finally:
            stopping.set()
            if gate:
                gate.stopping.set()
            if getattr(team, "local_sidebar", None):
                team.local_sidebar.wake.set()
            admitted.set()
            app.d.wake.set()
            if live:
                app.f.stop()
            for pipe in list(app.f.pipes.values()):
                pipe.close()
            # A drained handoff must finish every database consumer before
            # releasing the writer lock. Manual interrupts remain bounded.
            for thread in workers:
                thread.join(None if gate and gate.closed else 2)
            team.api.close()
            for api in team.visitors.values():
                api.close()
        if gate and gate.closed:
            return updater.SWITCH


def main(argv=None):
    p = argparse.ArgumentParser(description="Banzi Community " + VERSION)
    p.add_argument(
        "mode", choices=("check", "setup", "run", "demo"), nargs="?", default="run"
    )
    p.add_argument("--lang", choices=("en", "zh"), default=language())
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--auth", choices=("auto", "api", "login"), default="auto",
                   help="Use local Codex authentication. The legacy login option only checks ChatGPT status.")
    a = p.parse_args(argv)
    if settings.desktop() and a.mode in ("setup", "run"):
        print(
            tr(
                "已检测到原工作区，请使用原启动入口。",
                "Existing workspace detected. Use its existing launcher.",
            ),
            file=sys.stderr,
        )
        return 1
    settings._standalone = True
    os.environ["BANZI_LANG"] = a.lang
    if sys.version_info < (3, 12):
        print("Python 3.12+ required")
        return 1
    if a.mode == "demo":
        from demo import make_demo

        with tempfile.TemporaryDirectory(prefix="banzi-demo-") as tmp:
            team = make_demo(Path(tmp).resolve())
            try:
                serve(team, DEMO_PORT, not a.no_open)
            finally:
                team.s.db.close()
        return 0
    if a.mode == "check":
        return 0 if check() else 1

    worker = None
    if __name__ == "__main__":
        import updater

        worker = os.environ.pop(updater.WORKER, None)
        if not worker and updater.packaged(BASE):
            restart = ["run", "--lang", a.lang, "--auth", a.auth, "--no-open"]
            return updater.supervise(BASE, sys.argv[1:], restart, single_writer)

    import provider_config

    source = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    root = data_root()
    dedicated = prepare(root)
    with single_writer(root), provider_config.session(
        source, dedicated, a.auth, probe=signed_in
    ) as api:
        if not check(a.mode == "setup"):
            print(tr("补齐依赖后运行 setup。", "Install missing prerequisites, then run setup."))
            return 1
        provider_config.pin_local_home(dedicated)
        if api:
            print(tr(
                "已选用本机 Codex API 配置，沿用已核验的会话目录。请通过首次对话核对连接。",
                "Using your local Codex API configuration and verified history. Check the connection in your first chat.",
            ))
        else:
            print(tr(
                "已沿用本机 Codex 的 ChatGPT 登录。班子工作文件保存在独立目录。",
                "Using your local Codex ChatGPT sign-in. Banzi keeps work files in its own folder.",
            ))
        from team import Team

        team = Team(root)
        try:
            team.setup()
            team.update_worker = worker
            result = serve(team, PORT, not a.no_open)
            if result:
                return result
        finally:
            team.api.close()
            with team.lock:
                team.s.db.close()
    return 0


if __name__ == "__main__":
    from native import Rejected, Unknown

    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print(tr("已退出。", "Stopped."))
    except (
        Rejected,
        Unknown,
        RuntimeError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        print(tr("启动未完成。", "Startup incomplete."), str(exc), file=sys.stderr)
        sys.exit(1)
