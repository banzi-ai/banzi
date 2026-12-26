"""Local maintenance for an installed desktop. No HTTP endpoint or network lookup.

Only stage an explicitly reviewed official ZIP with its independently verified
SHA-256. The service reads descriptors solely from its installation directory.
"""

from contextlib import contextmanager
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import settings
import update_source as source


_BASE = Path(__file__).absolute().parent
_VERSION = settings.VERSION
_CONTROL = ".banzi-updates"
_INTERVAL = 3


def _require(ok):
    if not ok:
        raise source.UpdateError("Local update not permitted or invalid.")


def _plain(path, *, directory=False):
    """Reject links, reparse points, device paths and aliases before use."""
    _require(path.is_absolute() and not str(path).startswith(("\\\\", "//")))
    if os.name == "nt":
        _require(re.fullmatch("[A-Za-z]:", path.drive))
    for part in path.parts[1:]:
        _require(
            part not in ("", ".", "..")
            and ":" not in part
            and not part.endswith((" ", "."))
            and not Path(part).is_reserved()
        )
    for current in (*reversed(path.parents), path):
        info = current.lstat()
        _require(
            not (
                getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        )
        if current != path or directory:
            _require(stat.S_ISDIR(info.st_mode))
        else:
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    _require(path.resolve(strict=True) == path)
    return info


def _read(path, limit):
    original = _plain(path)
    _require(0 < original.st_size <= limit)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        _require(opened.st_nlink == 1 and os.path.samestat(original, opened))
        data = stream.read(limit + 1)
        _require(
            len(data) == original.st_size and os.path.samestat(opened, _plain(path))
        )
    return data


def _installed():
    _require(
        settings.desktop() and settings.BASE == _BASE and settings.VERSION == _VERSION
    )
    _plain(_BASE, directory=True)


def _home(*, create=False):
    _installed()
    home = _BASE / _CONTROL
    if create and not os.path.lexists(home):
        home.mkdir(mode=0o700)
    info = _plain(home, directory=True)
    if os.name != "nt":
        _require(info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)
    return home


@contextmanager
def _locked(home):
    """Serialize the maintenance command and the single installed worker."""
    path = home / "control.lock"
    if not os.path.lexists(path):
        try:
            with path.open("xb") as stream:
                stream.write(b"0")
        except FileExistsError:
            pass
    before = _plain(path)
    with path.open("r+b") as stream:
        _require(os.path.samestat(before, os.fstat(stream.fileno())))
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX)
        _require(os.path.samestat(before, _plain(path)))
        yield


def _replace(temp, target):
    _plain(temp)
    if os.path.lexists(target):
        _plain(target)
    os.replace(temp, target)


def _write(path, data):
    _plain(path.parent, directory=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / "payload"
        with tmp.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        _replace(tmp, path)


def _record(release, baseline):
    root = sha256(os.fsencode(os.path.normcase(str(_BASE)))).hexdigest()
    return json.dumps(
        dict(
            root=root,
            base=baseline,
            version=release.version,
            size=release.size,
            digest=release.digest,
        ),
        sort_keys=True,
    ).encode("ascii")


def _metadata(path):
    raw = _read(path, 1024)
    data = json.loads(raw)
    data.pop("root")
    baseline = data.pop("base")
    release = source.Release(**data)
    release.validate()
    _require(
        source.higher(release.version, baseline) and _record(release, baseline) == raw
    )
    return release, baseline


@contextmanager
def _unpacked(home, release, data):
    release.validate()
    _require(len(data) == release.size and sha256(data).hexdigest() == release.digest)
    _plain(home, directory=True)
    with tempfile.TemporaryDirectory(dir=home) as temp:
        base = Path(temp)
        _plain(base, directory=True)
        source._unpack(io.BytesIO(data), base, release)
        yield base


def stage(archive, version, digest):
    """Verify, archive, then publish a request. Never import staged code here."""
    _installed()
    path = Path(archive)
    _require(
        not {_CONTROL, "工作区", "附件"}.intersection(p.casefold() for p in path.parts)
    )
    release = source.Release(version, digest.lower(), _plain(path).st_size)
    release.validate()
    _require(path.name == release.name and source.higher(version, _VERSION))
    data = _read(path, release.size)
    home = _home(create=True)
    with _locked(home):
        pending, active = home / "pending.json", home / "active.json"
        _require(not os.path.lexists(pending))
        if os.path.lexists(active):
            prior, baseline = _metadata(active)
            _require(baseline != _VERSION or source.higher(version, prior.version))
        with _unpacked(home, release, data):
            pass
        saved = home / (release.digest + ".zip")
        if not os.path.lexists(saved):
            _write(saved, data)
        _require(_read(saved, release.size) == data)
        _write(pending, _record(release, _VERSION))


def _apply(units, *, restore=False):
    home = _home()
    active = home / "active.json"
    request = active if restore else home / "pending.json"
    if not os.path.lexists(request):
        return
    with _locked(home):
        if not os.path.lexists(request):
            return
        try:
            release, baseline = _metadata(request)
            _require(
                baseline == _VERSION
                and source.higher(release.version, units.current.version)
            )
            if not restore and os.path.lexists(active):
                prior, origin = _metadata(active)
                _require(
                    origin != _VERSION or source.higher(release.version, prior.version)
                )
            saved = home / (release.digest + ".zip")
            with _unpacked(home, release, _read(saved, release.size)) as directory:
                candidate = units.prepare(directory, release.version)

            def persist():
                _require(_home() == home and _metadata(request) == (release, baseline))
                _require(
                    sha256(_read(saved, release.size)).hexdigest() == release.digest
                )
                if not restore:
                    _replace(request, active)

            units.activate(candidate, persist)
        except Exception:
            if not restore and os.path.lexists(request):
                _replace(request, home / "rejected.json")
            raise


def browser_session():
    """Pin the already activated image when a desktop MCP session starts.

    Never use pending.json, a caller-supplied path, or a live workspace.
    No extraction, writes or update locks are needed in the read-only client.
    """
    if not settings.desktop() or not os.path.lexists(_BASE / _CONTROL):
        return None
    home = _home()
    active = home / "active.json"
    if not os.path.lexists(active):
        return None
    release, baseline = _metadata(active)
    if baseline != _VERSION:
        return None
    data = _read(home / (release.digest + ".zip"), release.size)
    _require(len(data) == release.size and sha256(data).hexdigest() == release.digest)
    import zipfile
    import live_units as live

    # The host validates the *entire* image before activating its descriptor.
    # Recheck the packaged workers against the current host ABI in memory.
    code = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        prefix = release.name[:-4] + "/"
        def read(name):
            entry = archive.getinfo(prefix + name)
            _require(0 < entry.file_size <= 16 * 1024 * 1024)
            return archive.read(entry)
        for name in live._WORKERS:
            key = name + ".py"
            surface, code[name] = live._surface(name, read(key))
            _require(surface == live._surface(name, live._read(_BASE / key))[0])
        code[live._BROWSER] = live._browser_module(read(live._BROWSER))
    return live._Runtime(code, release.version).modules["extensions"].direct_ego


def start(units, stop):
    """Restore synchronously before intake. A failed update leaves the host running."""

    def attempt(restore):
        try:
            if (
                settings.desktop()
                and settings.BASE == _BASE
                and os.path.lexists(_BASE / _CONTROL)
            ):
                _apply(units, restore=restore)
        except Exception:
            # The command reports pending and rejected versions without
            # sending sensitive paths, exception text or notices to users.
            pass

    def watch():
        while not stop.wait(_INTERVAL):
            attempt(False)

    if not stop.is_set():
        attempt(True)
    worker = threading.Thread(target=watch, name="desktop-updates", daemon=True)
    worker.start()
    return worker


def status():
    _installed()
    result = {"installed": _VERSION}
    if os.path.lexists(_BASE / _CONTROL):
        home = _home()
        with _locked(home):
            for key in ("active", "pending", "rejected"):
                path = home / (key + ".json")
                if os.path.lexists(path):
                    try:
                        release, baseline = _metadata(path)
                        if baseline == _VERSION:
                            result[key] = release.version
                    except Exception:
                        result[key] = "invalid"
    if result.get("active") and result.get("rejected") == result["active"] != "invalid":
        result.pop("rejected")
    return result


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    submit = commands.add_parser("stage")
    submit.add_argument("--archive", required=True)
    submit.add_argument("--version", required=True)
    submit.add_argument("--sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "stage":
            stage(args.archive, args.version, args.sha256)
            print("Staged", args.version)
        else:
            print(json.dumps(status()))
        return 0
    except Exception:
        print("Local update unavailable or invalid.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
