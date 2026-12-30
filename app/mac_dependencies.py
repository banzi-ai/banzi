"""Optional desktop libraries for the original macOS launcher's virtualenv."""

from importlib import metadata
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile

PACKAGES = {"psutil": "7.1.3", "websockets": "15.0.1"}
# macOS wheels on PyPI, including the portable websockets wheel.
HASHES = {
    "psutil": (
        "2bdbcd0e58ca14996a42adf3621a6244f1bb2e2e528886959c72cf1e326677ab",
        "bc31fa00f1fbc3c3802141eede66f3a2d51d89716a194bf2cd6fc68310a19880",
        "0005da714eee687b4b8decd3d6cc7c6db36215c9e74e5ad2264b90c3df7d92dc",
        "19644c85dcb987e35eeeaefdc3915d059dac7bd1167cdcdbf27e0ce2df0c08c0",
        "b403da1df4d6d43973dc004d19cee3b848e998ae3154cc8097d139b77156c353",
        "ad81425efc5e75da3f39b3e636293360ad8d0b49bed7df824c79764fb4ba9b8b",
    ),
    "websockets": (
        "3e90baa811a5d73f3ca0bcbf32064d663ed81318ab225ee4f427ad4e26e5aff3",
        "592f1a9fe869c778694f0aa806ba0374e97648ab57936f092fd9d87f8bc03665",
        "0701bc3cfcb9164d04a14b149fd74be7347a530ad3bbf15ab2c678a2cd3dd9a2",
        "ee443ef070bb3b6ed74514f5efaa37a252af57c90eb33b956d35c8e9c10a1931",
        "5a939de6b7b4e18ca683218320fc67ea886038265fd1ed30173f5ce3f8e85675",
        "746ee8dba912cd6fc889a8147168991d50ed70447bf18bcda7039f7d2e3d9151",
        "f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f",
    ),
}


def _folder():
    arch = platform.machine()
    if arch not in ("arm64", "x86_64"):
        raise OSError("Unsupported Mac architecture")
    parent = Path.home() / "Library/Application Support/BanziCommunityShared"
    abi = sys.implementation.cache_tag + getattr(sys, "abiflags", "")
    return parent / "-".join(("mac", abi, arch, *PACKAGES.values()))


def _private(folder):
    info = folder.lstat()
    if (folder.resolve(strict=True) != folder or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise PermissionError("Unsafe desktop library directory")


def _installed(target=None):
    if target is None:
        try:
            return all(metadata.version(name) == version for name, version in PACKAGES.items())
        except metadata.PackageNotFoundError:
            return False
    packages = {d.name: d.version for d in metadata.distributions(path=[str(target)])}
    return packages == PACKAGES and all((target / name / "__init__.py").is_file() for name in PACKAGES)


def activate():
    """An isolated child may select a prepared directory but never runs pip."""
    if sys.platform != "darwin" or _installed():
        return True
    target = _folder()
    if not os.path.lexists(target):
        return False
    _private(target.parent)
    _private(target)
    if not _installed(target):
        raise OSError("Incomplete desktop libraries")
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))
    return True


def prepare():
    if activate():
        return True
    target = _folder()
    parent = target.parent
    parent.mkdir(mode=0o700, exist_ok=True)
    _private(parent)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        req = Path(tmp) / "desktop.txt"
        req.write_text("".join(
            f"{name}=={version}" + "".join(" --hash=sha256:" + h for h in HASHES[name]) + "\n"
            for name, version in PACKAGES.items()
        ), encoding="ascii")
        staging = Path(tmp) / "packages"
        staging.mkdir(mode=0o700)
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        env["PIP_CONFIG_FILE"] = os.devnull
        subprocess.run(
            [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "install",
             "--index-url", "https://pypi.org/simple", "--no-input", "--disable-pip-version-check",
             "--only-binary=:all:", "--no-deps", "--require-hashes", "--no-compile",
             "--target", str(staging), "-r", str(req)],
            env=env, cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=120, check=True,
        )
        _private(staging)
        if not _installed(staging):
            return False
        if not os.path.lexists(target):
            staging.rename(target)
    return activate()
