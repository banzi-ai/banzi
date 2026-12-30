"""One-time provisioning for the local Windows ChatGPT installation.

The supervisor calls this only after admitting a real, verified owner session.
The separate Python process never loads private wheels into the Banzi server.
"""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
FLAGS = ["-I", "-B", "-X", "utf8"]
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODULES = {
    "desktop.py": "shared_desktop.py",
    "transport.py": "shared_transport.py",
    "shared_gateway.py": "shared_gateway.py",
    "shared_scope.py": "shared_scope.py",
    "provider_config.py": "provider_config.py",
    "settings.py": "settings.py",
    "shared_install.py": "shared_install.py",
}
PREVIOUS_MODULES = {"desktop.py", "transport.py", "shared_scope.py", "shared_gateway.py"}
BINARIES = (
    "ChatGPT.exe",
    "resources/codex.exe",
    "resources/app.asar",
    "resources/cua_node/bin/node_repl.exe",
    "resources/codex-command-runner.exe",
    "resources/codex-windows-sandbox-setup.exe",
    "resources/codex-windows-sandbox-service.exe",
)
# Only Windows amd64 release wheels. No sdists, transitive installs or global pip changes.
WHEELS = """psutil==7.1.3 --hash=sha256:f39c2c19fe824b47484b96f9692932248a54c43799a84282cfe58d05a6449efd
pywin32==311 --hash=sha256:b8c095edad5c211ff31c05223658e71bf7116daa0ecf3ad85f3201ea3190d067 --hash=sha256:718a38f7e5b058e76aee1c56ddd06908116d35147e133427e59a3983f703a20d
websockets==15.0.1 --hash=sha256:fcd5cf9e305d7b8338754470cf69cf81f420459dbae8a3b40cee57417f4614a7 --hash=sha256:e09473f095a819042ecb2ab9465aee615bd9c2028e4ef7d933600a8401c79561
"""
LABEL = "ChatGPT（班子共享）.lnk"


def check(condition):
    if not condition:
        raise ValueError("Shared desktop precondition failed")


def digest(path):
    check(path.resolve(strict=True) == path and path.is_file())
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def put(path, data):
    with path.open("xb") as dest:
        dest.write(data)
    check(path.resolve(strict=True) == path and path.read_bytes() == data)


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def route_id(provider, home):
    """Nonsecret route identity. Different addresses, models or history roots cannot share a writer."""
    identity = ["openai", os.path.normcase(home)]
    if provider is not None:
        identity = [
            "banzi_api",
            os.path.normcase(home),
            provider.url,
            provider.model,
            provider.effort,
            provider.variable,
            bool(provider.key),
        ]
    return hashlib.sha256(encode(identity)).hexdigest()


def pipe_request(provider, source):
    """Only for the anonymous stdin pipe of the identified child. Never log this payload."""
    payload = {"source": str(source)}
    if provider is not None:
        payload["api"] = [provider.url, provider.model, provider.effort, provider.key, provider.variable]
    value = encode(payload)
    check(len(value) <= 65536)
    return value


def read_request(stream):
    from provider_config import Provider
    import urllib.parse

    raw = stream.read(65537)
    check(len(raw) <= 65536)
    obj = json.loads(raw)
    check(isinstance(obj, dict) and set(obj) <= {"api", "source"})
    source = Path(obj["source"])
    check(source.is_absolute() and source.resolve(strict=True) == source and source.is_dir())
    if "api" not in obj:
        return None, source
    fields = obj["api"]
    check(
        isinstance(fields, list)
        and len(fields) == 5
        and all(isinstance(v, str) and (not v or v.isprintable()) for v in fields)
    )
    api = Provider(*fields)
    url = urllib.parse.urlsplit(api.url)
    loopback = url.hostname in ("localhost", "127.0.0.1", "::1")
    check(
        url.hostname
        and url.username is None
        and not url.query
        and not url.fragment
        and (url.scheme == "https" or (loopback and url.scheme == "http"))
        and (api.key or loopback)
        and (not api.key or not any(api.key in v for v in (api.url, api.model)))
    )
    return api, source


def env_for_owner(home):
    # Exclude the community home, provider overrides and inherited desktop capabilities.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("BANZI_", "CODEX_", "OPENAI_", "PYTHON", "PIP_"))
        and not k.upper().endswith(("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD"))
    }
    env["CODEX_HOME"] = str(home)
    return env


def mac_enabled():
    return sys.platform == "darwin" and os.environ.get("BANZI_SHARED_DESKTOP") != "0"


def eligible(root):
    if not (sys.platform == "win32" or mac_enabled()) or os.environ.get("BANZI_SHARED_DESKTOP") == "0":
        return None
    import provider_config
    import settings

    root = Path(root)
    expected = settings.data_root() if mac_enabled() else Path(os.environ["LOCALAPPDATA"]) / "BanziCommunity"
    if root != expected:
        return None
    api = provider_config.active()
    if api is not None and not isinstance(api, provider_config.Provider):
        return None
    history = root / ".codex-community"
    home = provider_config.execution_home(history)
    if home is None:
        return None
    source = provider_config.source_home() or (Path.home() / ".codex").resolve(strict=True)
    if source.is_relative_to(root) or not source.is_dir() or source.resolve(strict=True) != source:
        return None
    if home == source or (api is not None and home == history):
        return home
    return None


def _after_exit(pid, stopping):
    """Wait for the particular window present at install time. Never request termination."""
    import ctypes
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return ctypes.get_last_error() == 87 and not stopping.is_set()
    try:
        while not stopping.is_set():
            result = kernel.WaitForSingleObject(handle, 1000)
            if result == 0:
                return True
            if result != 258:
                break
        return False
    finally:
        kernel.CloseHandle(handle)


def _deferred(pid, stopping, app, home, launch):
    """At most one switch, only after natural exit and idle. No recurring app watchdog."""
    import updater

    if stopping is None or app is None or not _after_exit(pid, stopping):
        return "pending"
    while not stopping.wait(2):
        if updater.busy(app):
            continue
        if eligible(app.t.root) != home or stopping.is_set():
            return "pending"
        return launch()
    return "pending"


def on_start(root, *, stopping=None, app=None):
    """Run after admission. Never abort the site or a sender on desktop incompatibility."""
    import settings

    if sys.platform != "win32":
        return
    try:
        home = eligible(root)
        if home is None:
            state = "separate"
        else:
            exe = Path(getattr(sys, "_base_executable", sys.executable)).with_name("python.exe")

            def launch():
                import provider_config

                api = provider_config.active()
                source = provider_config.source_home() or home
                result = subprocess.run(
                    [str(exe), *FLAGS, str(HERE / "shared_install.py"), "--prepare"],
                    input=pipe_request(api, source),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=env_for_owner(home),
                    timeout=270,
                    creationflags=QUIET,
                )
                return (
                    result.stdout.decode("ascii", "replace").strip()
                    if not result.returncode
                    else "unavailable"
                )

            state = launch()
            if re.fullmatch(r"wait:[1-9][0-9]{0,9}", state):
                print(
                    settings.tr(
                        "共享入口已就绪。当前 ChatGPT 完全退出且班子空闲后会自动打开一次。无需现在退出。",
                        "Shared launch prepared. After ChatGPT exits naturally and Banzi is idle, it will open once.",
                    ),
                    flush=True,
                )
                state = _deferred(int(state.split(":")[1]), stopping, app, home, launch)
    except Exception:
        state = "unavailable"
    phrases = {
        "ready": ("共享执行服务已连接。", "Shared desktop connected."),
        "pending": (
            "已准备共享入口。现有窗口保持不变，完全退出后请打开「ChatGPT（班子共享）」。",
            "Shared launcher ready. After quitting the current app, open ChatGPT (Banzi).",
        ),
        "separate": ("未启用桌面共享，保留当前会话。", "Desktop sharing inactive. Current chats preserved."),
        "in_use": ("现有共享服务正在使用，保留到本轮结束。", "Existing shared service left intact."),
        "unavailable": (
            "共享入口暂不可用，保留原班子和会话。",
            "Shared launch unavailable. Banzi is unchanged.",
        ),
    }
    print(settings.tr(*phrases.get(state, phrases["unavailable"])), flush=True)


def dependencies(dest, *, offline=None):
    requirements = dest.parent / "requirements.txt"
    put(requirements, WHEELS.encode("ascii"))
    source = (
        ["--no-index", "--find-links", str(offline)]
        if offline is not None
        else ["--index-url", "https://pypi.org/simple"]
    )
    subprocess.run(
        [
            sys.executable,
            *FLAGS,
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-deps",
            "--no-compile",
            "--require-hashes",
            "--only-binary=:all:",
            "--retries",
            "1",
            "--timeout",
            "15",
            "--target",
            str(dest),
            "-r",
            str(requirements),
            *source,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=QUIET,
        timeout=135,
        check=True,
    )


def use_deps(folder):
    global _DLLS
    check(folder.resolve(strict=True) == folder)
    _DLLS = os.add_dll_directory(str(folder / "pywin32_system32"))
    sys.path[:0] = [str(folder), str(folder / "win32"), str(folder / "win32" / "lib")]


def private_root(root):
    # Create with an explicit DACL before installing any dependency.
    import ctypes as ct
    from ctypes import wintypes as w
    from native import _private_adapter_path

    check(root.parent.resolve(strict=True) == root.parent)
    if not os.path.lexists(root):

        class SecurityAttributes(ct.Structure):
            _fields_ = [("size", w.DWORD), ("sd", ct.c_void_p), ("inherit", w.BOOL)]

        adv = ct.WinDLL("advapi32", winmode=0x800)
        kernel = ct.WinDLL("kernel32", winmode=0x800)
        token, sid, sd = w.HANDLE(), w.LPWSTR(), ct.c_void_p()
        adv.OpenProcessToken.argtypes = (w.HANDLE, w.DWORD, ct.POINTER(w.HANDLE))
        adv.GetTokenInformation.argtypes = (w.HANDLE, ct.c_int, ct.c_void_p, w.DWORD, ct.POINTER(w.DWORD))
        adv.ConvertSidToStringSidW.argtypes = (ct.c_void_p, ct.POINTER(w.LPWSTR))
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
            w.LPCWSTR,
            w.DWORD,
            ct.POINTER(ct.c_void_p),
            ct.c_void_p,
        )
        kernel.CreateDirectoryW.argtypes = (w.LPCWSTR, ct.POINTER(SecurityAttributes))
        kernel.LocalFree.argtypes = [ct.c_void_p]
        kernel.CloseHandle.argtypes = [w.HANDLE]
        try:
            size = w.DWORD()
            check(adv.OpenProcessToken(w.HANDLE(-1), 8, ct.byref(token)))
            adv.GetTokenInformation(token, 1, None, 0, ct.byref(size))
            data = ct.create_string_buffer(size.value)
            check(adv.GetTokenInformation(token, 1, data, size, ct.byref(size)))
            check(adv.ConvertSidToStringSidW(ct.c_void_p.from_buffer(data), ct.byref(sid)))
            acl = "D:P(A;OICI;FA;;;" + sid.value + ")(A;OICI;FA;;;SY)"
            check(adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(acl, 1, ct.byref(sd), None))
            attrs = SecurityAttributes(ct.sizeof(SecurityAttributes), sd, False)
            check(kernel.CreateDirectoryW(str(root), ct.byref(attrs)))
        finally:
            if sid:
                kernel.LocalFree(sid)
            if sd:
                kernel.LocalFree(sd)
            if token:
                kernel.CloseHandle(token)
    _private_adapter_path(root, directory=True)


@contextlib.contextmanager
def locked(root):
    import msvcrt
    from native import _private_adapter_path

    path = root / "host.lck"
    if not os.path.lexists(path):
        put(path, b"0")
    _private_adapter_path(path)
    with path.open("r+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _documents(app, host, home, python, *, provider=None, source=None):
    from settings import VERSION

    check(
        app.parent.parent == Path(os.environ["ProgramFiles"]) / "WindowsApps"
        and app.name == "app"
        and app.resolve(strict=True) == app
        and re.fullmatch(r"OpenAI\.Codex_[0-9.]+_x64__2p2nqsd0c76g0", app.parent.name)
    )
    files = {k: digest(HERE / v) for k, v in MODULES.items()}
    cfg = dict(
        version=VERSION,
        host=str(host),
        home=str(home),
        source=str(source or home),
        route=route_id(provider, home),
        provider="banzi_api" if provider is not None else "openai",
        app=str(app),
        modules=files,
        binaries={k: digest(app / k) for k in BINARIES},
        wheels=hashlib.sha256(WHEELS.encode()).hexdigest(),
    )
    desc = dict(
        version=1, python=str(python), python_sha256=digest(python), transport_sha256=files["transport.py"]
    )
    return {"desktop.json": encode(cfg), "descriptor.json": encode(desc)}


def verify_old(current, *, recovering=False):
    from native import _private_adapter_path

    _private_adapter_path(current, directory=True)
    for name in ("desktop.json", "descriptor.json"):
        _private_adapter_path(current / name)
    old = json.loads((current / "desktop.json").read_bytes())
    expected = PREVIOUS_MODULES if old.get("version") == "0.2.0-alpha.100" else set(MODULES)
    check(set(old["modules"]) == expected)
    for name in expected:
        _private_adapter_path(current / name)
        check(digest(current / name) == old["modules"][name])
    check(recovering or not os.path.lexists(current / "active.dpapi"))


def preflight(folder):
    subprocess.run(
        [sys.executable, *FLAGS, str(folder / "desktop.py"), "--preflight"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=35,
        check=True,
        creationflags=QUIET,
    )


def shortcut(desktop, current, app):
    import pythoncom
    from win32com.shell import shell
    from win32com.propsys import propsys, pscon

    path = desktop / LABEL
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    args = subprocess.list2cmdline([*FLAGS, str(current / "desktop.py"), "--launch"])

    def new():
        return pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
        )

    def verify(p):
        check(p.resolve(strict=True) == p)
        link = new()
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(p))
        check(
            Path(link.GetPath(0)[0]) == pythonw
            and link.GetArguments() == args
            and Path(link.GetWorkingDirectory()) == current
        )
        check(
            link.QueryInterface(propsys.IID_IPropertyStore).GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
            == "com.openai.codex"
        )

    if os.path.lexists(path):
        verify(path)
        return
    tmp = desktop / (uuid.uuid4().hex + ".lnk")
    link = new()
    link.SetPath(str(pythonw))
    link.SetArguments(args)
    link.SetWorkingDirectory(str(current))
    link.SetIconLocation(str(app / "ChatGPT.exe"), 0)
    link.SetDescription("班子共享启动器 · ChatGPT with Banzi")
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(
        pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType("com.openai.codex", pythoncom.VT_LPWSTR)
    )
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(tmp), True)
    verify(tmp)
    try:
        tmp.rename(path)
        verify(path)
    finally:
        if tmp.exists() and tmp.resolve() == tmp:
            tmp.unlink()


def prepare(host, home, app, desktop, *, offline=None, provider=None, source=None):
    """No workspaces, history, accounts or user shortcuts are replaced."""
    from native import _private_adapter_path

    root = host.parent / "BanziCommunityShared"
    current = root / "current"
    py = Path(sys.executable)
    check(
        py.name.lower() == "python.exe"
        and py.resolve(strict=True) == py
        and py.with_name("pythonw.exe").is_file()
    )
    docs = _documents(app, host, home, py, provider=provider, source=source)
    if os.path.lexists(root):
        _private_adapter_path(root, directory=True)
    if os.path.lexists(current):
        _private_adapter_path(current, directory=True)
        if os.path.lexists(current / "active.dpapi"):
            with locked(root) as free:
                if not free:
                    return "in_use"
                verify_old(current, recovering=True)
            # Reacquire under the launcher's own lock. A live PID or uncertain state is never removed.
            subprocess.run(
                [str(py), *FLAGS, str(current / "desktop.py"), "--recover"],
                check=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
                creationflags=QUIET,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        with locked(root) as free:
            if not free:
                return "in_use"
            verify_old(current)
            if all((current / k).read_bytes() == v for k, v in docs.items()):
                preflight(current)
                use_deps(current / "deps")
                shortcut(desktop, current, app)
                return "installed"
    # Use a fresh folder on the same volume for an atomic switch.
    private_root(root)
    with tempfile.TemporaryDirectory(dir=root, prefix="build-") as scratch:
        pending = Path(scratch)
        dependencies(pending / "deps", offline=offline)
        with locked(root) as free:
            if not free:
                return "in_use"
            had = os.path.lexists(current)
            old = root / ("previous-" + uuid.uuid4().hex)
            if had:
                verify_old(current)
            stage = root / ("stage-" + uuid.uuid4().hex)
            stage.mkdir()
            (pending / "deps").rename(stage / "deps")
            for target, source in MODULES.items():
                put(stage / target, (HERE / source).read_bytes())
            for k, v in docs.items():
                put(stage / k, v)
            preflight(stage)
            if had:
                current.rename(old)
            try:
                stage.rename(current)
                preflight(current)
                # A separate process releases the Win32 DLLs before a possible rollback.
                subprocess.run(
                    [str(py), *FLAGS, str(HERE / "shared_install.py"), "--shortcut", str(desktop)],
                    check=True,
                    timeout=15,
                    creationflags=QUIET,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except BaseException:
                if current.exists():
                    current.rename(root / ("failed-" + uuid.uuid4().hex))
                if had:
                    old.rename(current)
                raise
    return "updated"


def _running_desktop(app):
    import psutil

    choices = []
    user = psutil.Process().username()
    for proc in psutil.process_iter(["name"]):
        try:
            if (
                (proc.info["name"] or "").lower() == "chatgpt.exe"
                and Path(proc.exe()) == app / "ChatGPT.exe"
                and proc.username() == user
                and not any(s.startswith("--type=") for s in proc.cmdline())
            ):
                choices.append(proc.pid)
        except psutil.Error:
            pass
    return choices[0] if len(choices) == 1 else None


def connect(current, *, provider=None, source=None):
    import time

    proc = subprocess.Popen(
        [str(Path(sys.executable).with_name("pythonw.exe")), *FLAGS, str(current / "desktop.py"), "--auto"],
        cwd=current,
        stdin=subprocess.PIPE if provider is not None else subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=QUIET,
    )
    if provider is not None:
        with proc.stdin as channel:
            channel.write(pipe_request(provider, source))
    for _ in range(105):
        code = proc.poll()
        if code is not None:
            return "pending" if code == 20 else "unavailable"
        if (current / "active.dpapi").is_file():
            return "ready"
        time.sleep(0.5)
    return "unavailable"


def main():
    check(
        sys.platform == "win32"
        and sys.flags.isolated
        and sys.dont_write_bytecode
        and sys.flags.utf8_mode
        and (sys.argv[1:] == ["--prepare"] or (len(sys.argv) == 3 and sys.argv[1] == "--shortcut"))
    )
    sys.path.insert(0, str(HERE))
    import codex_runtime
    import settings

    home = Path(os.environ["CODEX_HOME"])
    host = settings.data_root()
    check(
        home.is_absolute()
        and home.resolve(strict=True) == home
        and home.is_dir()
        and host.parent == Path(os.environ["LOCALAPPDATA"])
    )
    if sys.argv[1] == "--shortcut":
        current = host.parent / "BanziCommunityShared" / "current"
        verify_old(current)
        target = Path(sys.argv[2])
        check(target.is_dir() and target.resolve(strict=True) == target)
        use_deps(current / "deps")
        shortcut(target, current, Path(json.loads((current / "desktop.json").read_bytes())["app"]))
        return
    provider, source = read_request(sys.stdin.buffer)
    check(
        not source.is_relative_to(host)
        and (home == source or (provider is not None and home == host / ".codex-community"))
    )
    exe = codex_runtime._registered()
    check(exe and codex_runtime._intact(exe))
    app = Path(exe).parent.parent
    from ctypes import create_unicode_buffer, windll

    buf = create_unicode_buffer(32768)
    check(windll.shell32.SHGetFolderPathW(None, 16, None, 0, buf) == 0 and buf.value)
    desktop = Path(buf.value)
    check(desktop.is_dir() and desktop.resolve() == desktop)
    state = prepare(host, home, app, desktop, provider=provider, source=source)
    if state in ("installed", "updated"):
        if state == "updated":
            use_deps(host.parent / "BanziCommunityShared" / "current" / "deps")
        pid = _running_desktop(app) if state == "updated" else None
        state = connect(host.parent / "BanziCommunityShared" / "current", provider=provider, source=source)
        if pid and state == "pending":
            state = "wait:" + str(pid)
    print(state)


if __name__ == "__main__":
    main()
