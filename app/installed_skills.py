"""Load only administrator-pinned Skill providers. Never discover code in chats."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import RLock
from types import ModuleType
import json
import os
import re
import sys

import settings

_BASE = Path(__file__).resolve().parent
_LOCK = RLock()
_MODULES = {}
_SLUG = re.compile(r"[a-z][a-z0-9_-]{0,79}")
_FILE = re.compile(r"[a-z][a-z0-9_-]{0,60}\.(?:py|json|mjs)")
_HASH = re.compile(r"[a-f0-9]{64}")


def _require(ok):
    if not ok:
        raise ValueError("本机技能组件未登记或校验失败")


def _raw(path, maximum):
    try:
        _require(path.resolve(strict=True) == path and path.is_file())
        info = path.stat()
        _require(info.st_nlink == 1 and 0 < info.st_size <= maximum)
        with path.open("rb") as stream:
            data = stream.read(maximum + 1)
        after = path.stat()
        _require(
            path.resolve(strict=True) == path
            and len(data) == info.st_size == after.st_size
            and os.path.samestat(info, after)
            and after.st_mtime_ns == info.st_mtime_ns
            and after.st_nlink == 1
        )
        return data
    except OSError:
        raise ValueError("本机技能组件不可用") from None


def _unique(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result))
    return result


@lru_cache(maxsize=1)
def _catalog(data):
    catalog = json.loads(data, object_pairs_hook=_unique)
    _require(
        isinstance(catalog, dict) and catalog.keys() == {"version", "files", "entries"}
    )
    _require(type(catalog["version"]) is int and catalog["version"] == 1)
    files, entries = catalog["files"], catalog["entries"]
    _require(isinstance(files, dict) and isinstance(entries, dict))
    for name, fileset in files.items():
        _require(_SLUG.fullmatch(name) and isinstance(fileset, dict) and fileset)
        for key, value in fileset.items():
            _require(
                _FILE.fullmatch(key)
                and isinstance(value, str)
                and _HASH.fullmatch(value)
            )
    for name, binding in entries.items():
        _require(
            isinstance(binding, list)
            and len(binding) == 2
            and all(isinstance(x, str) for x in binding)
        )
        source, entrypoint = binding
        _require(
            name in files
            and source in files
            and entrypoint.endswith(".py")
            and entrypoint in files[source]
        )
    return catalog


def _pinned():
    # Only the existing marked installation keeps its original pin beside the
    # application. New installations never trust pins delivered in an update.
    directory = _BASE if settings.desktop() else settings.runtime_root() / ".private"
    pinfile = directory / "installed_skills.sha256"
    if not os.path.lexists(pinfile):
        return {"files": {}, "entries": {}}
    pin = _raw(pinfile, 66).strip()
    data = _raw(Path.home() / ".codex" / "banzi-local" / "registry.json", 65536)
    _require(sha256(data).hexdigest().encode() == pin)
    return _catalog(data)


def _registry():
    try:
        return _pinned()
    except (ValueError, OSError, RecursionError):
        # A broken optional registration cannot grant access or block chat.
        return {"files": {}, "entries": {}}


def names():
    return tuple(sorted(_registry()["files"]))


def enabled():
    return bool(_registry()["files"])


def has_entry(name):
    return name in _registry()["entries"]


def registered(name):
    return name in _registry()["files"]


def has(name, filename):
    return filename in _registry()["files"].get(name, {})


def provider(filename):
    matches = [k for k, fileset in _registry()["files"].items() if filename in fileset]
    _require(len(matches) < 2)
    return matches[0] if matches else None


def _path(name, filename):
    # Called only after checking the full tuple against the pinned catalog.
    return Path.home() / ".codex" / "skills" / name / ".local-api" / filename


def read(name, filename):
    fileset = _registry()["files"].get(name, {})
    _require(filename in fileset)
    data = _raw(_path(name, filename), 2 * 1024 * 1024)
    _require(sha256(data).hexdigest() == fileset[filename])
    return data


def files(name):
    result = {}
    for filename in _registry()["files"].get(name, {}):
        read(name, filename)
        result[filename] = _path(name, filename)
    return result


def load(name, filename):
    _require(isinstance(filename, str) and filename.endswith(".py"))
    with _LOCK:
        source = read(name, filename)
        state = settings.runtime_root() / ".private"
        path = _path(name, filename)
        key = (path, state, sha256(source).hexdigest())
        if key not in _MODULES:
            internal = "_local_" + sha256(str(path).encode()).hexdigest()
            mod = ModuleType(internal)
            mod.__file__ = str(path)
            mod.STATE_ROOT = state
            sys.modules[internal] = mod
            try:
                exec(compile(source, str(path), "exec", dont_inherit=True), vars(mod))
            except BaseException:
                sys.modules.pop(internal, None)
                raise
            _MODULES[key] = mod
        return _MODULES[key]


def entry(name):
    binding = _registry()["entries"].get(name)
    return load(*binding) if binding else None
