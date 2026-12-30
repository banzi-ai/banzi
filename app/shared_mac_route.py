"""A macOS writer is pinned to one live desktop and one encrypted endpoint."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

import protect
import settings
from shared_install import route_id


HERE = Path(__file__).resolve(strict=True).parent
SCRIPT = HERE / "shared_transport.py"
PIN = "BANZI_MAC_ENDPOINT_ID"
ROLES = ("gateway", "backend", "desktop")


def _require(ok):
    if not ok:
        raise PermissionError("Unverified Mac desktop endpoint")


def _check(path, *, directory=False, private=False):
    info = path.lstat()
    _require(path.resolve(strict=True) == path and info.st_uid == os.getuid())
    _require(not info.st_mode & (0o077 if private else 0o022))
    _require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


def argv():
    """Use only the current interpreter. Keep its venv launcher when present."""
    exe, venv = Path(sys.executable), Path(sys.prefix)
    _require(sys.platform == "darwin" and exe.is_absolute() and exe.is_file())
    _check(HERE, directory=True)
    _check(SCRIPT)
    if sys.prefix != sys.base_prefix:
        _require(exe.parent == venv / "bin")
        for folder in (venv, exe.parent):
            _check(folder, directory=True)
    else:
        # Some earlier installations started directly under a system Python.
        # Do not switch interpreters or trust a PATH lookup for their workers.
        _require(venv.is_absolute())
        for folder in {venv, *venv.parents, *exe.parents, *exe.resolve(strict=True).parents}:
            info = folder.lstat()
            _require(stat.S_ISDIR(info.st_mode) and info.st_uid in {0, os.getuid()}
                     and not info.st_mode & 0o022)
    info = exe.stat()
    _require(info.st_uid in {0, os.getuid()} and not info.st_mode & 0o022)
    return str(exe), "-I", "-B", "-X", "utf8", str(SCRIPT)


def _program():
    import psutil

    command = argv()
    actual = Path(psutil.Process().exe()).resolve(strict=True)
    paths = {Path(command[0]).resolve(strict=True), actual, SCRIPT, HERE / "shared_gateway.py", HERE / "shared_mac_route.py"}
    # Framework launches may redirect a venv symlink to a different executable.
    return {
        "command": list(command),
        "actual": str(actual),
        "digests": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
    }


def _storage():
    host = settings.data_root()
    folder = host / ".private"
    for directory in (host, folder):
        _check(directory, directory=True, private=True)
    _check(folder / "keychain.id")
    return folder / "shared-mac.active"


def _read(path):
    info = _check(path, private=True)
    _require(0 < info.st_size < 16384)
    with path.open("rb") as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())))
        data = stream.read(16384)
    _require(len(data) == info.st_size)
    return data


def _decode(codec, data):
    state = json.loads(codec.unprotect(data))
    _require(state["format"] == "banzi.mac.desktop.v1" and state["host"] == str(settings.data_root()))
    return state


def _live(pid, birth):
    import psutil

    try:
        proc = psutil.Process(pid)
        if proc.create_time() != birth or not proc.is_running():
            return False
        _require(proc.uids().effective == os.getuid())
        return proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _active(pin=None):
    import psutil

    path = _storage()
    data = _read(path)
    identity = hashlib.sha256(data).hexdigest()
    _require(pin is None or pin == identity)
    state = _decode(protect.UserCodec(path.parent, create=False), data)
    _require(state["program"] == _program() and all(_live(*state[k]) for k in ROLES))
    gateway = psutil.Process(state["gateway"][0])
    _require(Path(gateway.exe()).resolve(strict=True) == Path(state["program"]["actual"]))
    return state, identity


def busy():
    """Non-mutating check for a live launcher, including startup and retirement."""
    path = settings.data_root() / ".private" / "shared-mac.lock"
    try:
        info = _check(path, private=True)
    except FileNotFoundError:
        return False
    import fcntl

    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())))
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def select(home, provider, *, optional=False):
    """Check the local provider before creating any writer or sending user data."""
    if optional:
        path = settings.data_root() / ".private" / "shared-mac.active"
        try:
            path.lstat()
        except FileNotFoundError:
            # A missing file alone doesn't exclude an old gateway still
            # draining work. Never fall back on an invalid published endpoint.
            _require(not busy())
            return None
    state, identity = _active()
    _require(home is not None and state["route"] == route_id(provider, home))
    _require(state.get("test_thread") is None)
    return argv(), identity


def is_live(home, provider):
    try:
        select(home, provider)
    except Exception:
        return False
    return True


def endpoint():
    # A desktop restart between preflight and the handshake must fail closed.
    return _active(os.environ[PIN])[0]


def clear_stale():
    """Only under the launch lock and before spawning a new desktop."""
    path = _storage()
    try:
        path.lstat()
    except FileNotFoundError:
        return
    prior = _read(path)
    stale = _decode(protect.UserCodec(path.parent, create=False), prior)
    _require(not any(_live(*stale[k]) for k in ROLES) and _read(path) == prior)
    path.unlink()


@contextmanager
def publish(url, ids, home, provider):
    """Only the exclusive launcher publishes, after a verified desktop handshake."""
    import psutil

    path = _storage()
    codec = protect.UserCodec(path.parent, create=False)
    _require(not os.path.lexists(path))
    _require(ids.backend.poll() is None and ids.desktop.poll() is None)
    state = {
        "format": "banzi.mac.desktop.v1", "url": url, "program": _program(),
        "host": str(settings.data_root()), "route": route_id(provider, home),
    }
    for name, pid in zip(ROLES, (os.getpid(), ids.backend.pid, ids.desktop.pid), strict=True):
        state[name] = [pid, psutil.Process(pid).create_time()]
        _require(_live(*state[name]))
    data = codec.protect(json.dumps(state).encode())
    # O_EXCL prevents overwriting an existing endpoint, including dangling symlinks.
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(data)
    try:
        _require(_read(path) == data)
        yield
    finally:
        if os.path.lexists(path) and _read(path) == data:
            path.unlink()
