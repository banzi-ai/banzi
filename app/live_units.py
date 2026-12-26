"""Side-by-side implementations inside a single local installation.

Only the installer can offer a verified package. There is no HTTP endpoint,
file from a conversation, or Feishu message that can select executable code.
A stable host owns the port, credentials, subprocesses, and single store.
Existing request threads hold references to their own generation.
"""

import ast
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
from types import ModuleType

import bridge
import messages
import native
import settings
import update_source


class Incompatible(ValueError):
    """Needs the regular idle upgrade, with a fresh host."""


def require(ok):
    if not ok:
        raise Incompatible("This release needs a full update")


# Only implementations behind the existing admission points may change.
# Signatures, decorators, defaults, imports, constructors, gates, data and
# control protocols must be identical. Unknown changes take the cold path.
_METHODS = {
    "site_app": {
        "App": {"handle", "conversations", "summary_users"},
        "Handler": {"log_message"},
    },
    "bridge": {
        "Bridge": set(
            "request_names sync_owner_name sync_name info dialogues reconnected "
            "_retry_media _reject_media _dispatch recover_direct _receive_group "
            "receive ack send".split()
        )
    },
    "messages": {
        "Dispatcher": {"_pump_thread", "guide", "note", "relay_question"}
    },
    "native": {
        "_Connection": {"_start_turn"}
    },
}
_FUNCTIONS = {
    "site_app": {"_skill_text", "_display_fields", "skill_hint"},
    "bridge": {"attachment_name", "receive_files", "discard_duplicates", "media_check_fields"},
    "messages": {"feishu_delivery"},
}
# Rebind these callers so they resolve generation-local helpers and VERSION.
# Their own implementations must stay identical. This keeps login, access,
# routing, queue transitions, deduplication and protocol checks in the host.
_FIXED_CALLERS = {
    "App": {"handle", "conversations", "summary_users"},
    "Bridge": {"sync_owner_name", "sync_name", "_retry_media", "_reject_media",
               "_dispatch", "recover_direct", "_receive_group", "receive", "ack", "send"},
    "Dispatcher": {"_pump_thread", "guide", "relay_question"},
    "_Connection": {"_start_turn"},
}
_ASSETS = {"index.html", "style.css", "ui.js", "chat_format.js", "i18n.js", "banzi.png"}
_SUFFIXES = {".py", ".pyw", ".js", ".cjs", ".mjs", ".json", ".cmd", ".command",
             ".ps1", ".html", ".css", ".png"}


def _read(path):
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1)
    require(path.stat().st_size <= 16 * 1024 * 1024)
    return path.read_bytes()


def _files(root):
    for path in root.iterdir():
        if path.suffix.lower() in _SUFFIXES and not path.name.startswith("test_"):
            yield path
    yield root / "requirements-macos.txt"
    yield root / "template.md"


def _surface(name, raw):
    """Compare the host code; return just the eligible, explicitly named bodies."""
    tree = ast.parse(raw, filename=name + ".py")
    methods = _METHODS[name]
    parts = {}
    for entry in tree.body:
        if isinstance(entry, ast.ClassDef) and entry.name in methods:
            parts[entry.name] = {}
            for item in entry.body:
                if isinstance(item, ast.FunctionDef) and item.name in methods[entry.name]:
                    require(item.name not in parts[entry.name])
                    parts[entry.name][item.name] = item
            require(parts[entry.name].keys() == methods[entry.name])
        elif isinstance(entry, ast.FunctionDef) and entry.name in _FUNCTIONS.get(name, ()):
            parts.setdefault("", {})[entry.name] = entry
    require(set(parts) - {""} == methods.keys())
    # Retain all the original definition metadata in the ABI comparison.
    import copy
    implementations = copy.deepcopy(parts)
    for owner, functions in parts.items():
        for item in functions.values():
            if item.name not in _FIXED_CALLERS.get(owner, ()):
                item.body = []
    return ast.dump(tree), implementations


def _module(original, methods, version):
    # Evaluate only the selected functions. Never re-run module startup, mutate
    # sys.modules, replace exception classes, or start another dispatcher.
    module = ModuleType(original.__name__)
    namespace = vars(module)
    namespace.update(vars(original))
    local_settings = ModuleType("settings")
    vars(local_settings).update(vars(settings))
    local_settings.VERSION = version
    namespace.update(settings=local_settings, VERSION=version)
    for owner, items in methods.items():
        body = list(items.values())
        if owner:
            base = getattr(original, owner)
            node = ast.parse(f"class {owner}({owner}): pass").body[0]
            node.body = body
            body = [node]
        tree = ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))
        exec(compile(tree, original.__file__, "exec", dont_inherit=True), namespace)
        if owner:
            require(issubclass(namespace[owner], base))
    return module


def _contract(root, version, *, candidate=False):
    """Digest all fixed code and dependencies. Do not scan any private data."""
    fixed, methods = {}, {}
    for path in _files(root):
        raw = _read(path)
        name = path.stem
        if path.suffix == ".py" and name in _METHODS:
            fixed[path.name], methods[name] = _surface(name, raw)
        elif path.name == "settings.py":
            text = raw.decode().replace("\r\n", "\n")
            marker = f'VERSION = "{version}"'
            require(text.count(marker) == 1)
            fixed[path.name] = text.replace(marker, 'VERSION = ""')
        elif path.name in ("package.json", "package-lock.json"):
            info = json.loads(raw)
            require(info.pop("version") == version)
            if path.name == "package-lock.json":
                require(info["packages"][""].pop("version") == version)
            fixed[path.name] = info
        elif path.name not in _ASSETS:
            fixed[path.name] = sha256(raw.replace(b"\r\n", b"\n")).digest()
    require(methods.keys() == _METHODS.keys())
    # The desktop keeps private skills alongside the bundled ones. Refer only
    # to the distribution files, never enumerate installed business skills.
    bundled = {"guides/banzi-common/SKILL.md", "guides/banzi-common/牛.md",
                "guides/banzi-common/马.md", "guides/banzi-skill-management/SKILL.md",
                "guides/banzi-team-operations/SKILL.md", "guides/ego.md",
                "skills/brief/SKILL.md", "skills/content-planning/SKILL.md",
                "skills/data-analysis/SKILL.md", "skills/operations/SKILL.md"}
    if candidate:
        # Only a freshly unpacked distribution is inspected, never the
        # installed team's skills, workspaces or private extension folders.
        require({p.relative_to(root).as_posix() for name in ("guides", "skills")
                 for p in (root / name).rglob("*") if p.is_file()} == bundled)
        for p in root.iterdir():
            if p.is_dir():
                require(p.name in {"guides", "skills", "docs", "avatars",
                                   "node_modules", "__pycache__"})
            else:
                require(p.name in fixed or p.name in _ASSETS or p.name in {
                    ".gitignore", "LICENSE", "THIRD_PARTY.md", "README.md", "README.en.md"})
    for key in bundled:
        fixed[key] = sha256(_read(root / key).replace(b"\r\n", b"\n")).digest()
    return fixed, methods


@dataclass(frozen=True)
class Generation:
    version: str
    web: object
    comm: object
    tasks: object
    host: object
    previous: str


class Units:
    def __init__(self, http):
        self.http = http
        self._lock = threading.Lock()
        self.site = sys.modules[type(http).__module__]
        self._fixed, _ = _contract(settings.BASE, settings.VERSION)
        self.current = self._build(settings.BASE, settings.VERSION, "", self.site,
                                   bridge, messages, native)
        # Attach before the first HTTP request, incoming event or task scan.
        http.units = http.app.f.units = http.app.d.units = self

    def _build(self, base, version, previous, site, comm, tasks, writer):
        app = self.http.app
        web = self.site.web_unit(self.http, site, base)
        channel = bridge.comm_unit(app.f, comm)
        runner = messages.task_unit(app.d, tasks)
        require(writer.WRITER_PROTOCOL == native.WRITER_PROTOCOL)
        type(runner).writer_connection = writer._Connection
        info = web.app.handle(None, "check", {})
        require(info["version"] == version and info["desktop"] == app.desktop)
        require(web.app.d is app.d and web.app.f is app.f and web.app.t is app.t)
        require(all(web.assets.values()))
        return Generation(version, web, channel, runner, self, previous)

    def prepare(self, base: Path, version: str):
        """Prepare from a freshly verified release off the request path."""
        current = self.current
        require(update_source.higher(version, current.version))
        require(base.resolve(strict=True) == base and base.is_dir())
        try:
            contract, methods = _contract(base, version, candidate=True)
        except (FileNotFoundError, KeyError) as exc:
            raise Incompatible() from exc
        require(contract == self._fixed)
        modules = [_module(mod, methods[key], version) for key, mod in (
            ("site_app", self.site), ("bridge", bridge), ("messages", messages),
            ("native", native))]
        return self._build(base, version, current.version, *modules)

    def activate(self, candidate, persist):
        # Keep the old generation reachable until the new selection has been
        # saved. No store/HTTP lock, task cancellation, or receipt replay here.
        with self._lock:
            require(candidate.host is self and candidate.previous == self.current.version)
            require(update_source.higher(candidate.version, self.current.version))
            persist()
            self.current = candidate


def attach(http):
    """Legacy, demo and unrecognised layouts keep the ordinary restart path."""
    if getattr(type(http), "units", False) is not None or http.app.demo:
        return None
    try:
        return Units(http)
    except Exception:
        return None
