"""Side-by-side implementations inside a single local installation.

Only the installer can offer a verified package. There is no HTTP endpoint,
file from a conversation, or Feishu message that can select executable code.
A stable host owns the port, credentials, subprocesses, and single store.
Existing request threads hold references to their own generation.
"""

import ast
import base64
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


# The host owns process lifetime, one durable store, locks and authenticated
# transports. Everything inside an application generation is loaded together,
# including function-local imports on the second or later poll of an old job.
_WORKERS = frozenset("""
    site_app bridge messages native team extensions dialogs help_updates deputy
    referral shared_read scoped_browser skill_api skill_clients horse_plans
    plan_reports forecast banzi_inference
""".split())

# Check the small shared protocol, not a list of patchable function bodies.
# An incompatible on-disk migration or security boundary needs a host upgrade.
_HOST = {
    "team": {"Store": None, "Team": {"__init__"}, "": {"allowed", "ensure"}},
    "site_app": {"App": {"__init__", "role", "handle"}, "Handler": {"safe", "handle_call"},
                 "_WebServer": None, "_WebUnit": None},
    "bridge": {"Pipe": None, "Bridge": {"__init__", "listener", "access", "destination",
                                       "_consume", "_room_worker", "connect"},
               "": {"_comm_entry", "permitted_sender"}},
    "messages": {"Dispatcher": {"__init__", "service", "_dispatch", "_current_task",
                                "check_access", "_pump_thread", "_index_jobs", "next_arrival"}},
    "native": {"_Connection": {"_start_turn", "__init__"}, "Native": {"__init__", "_gate"},
               "": {"key", "task_writer"}},
}
# Generation methods called by the host keep their calling conventions.
_PORTS = {"bridge": {"Bridge": {"receive", "send", "ack", "info", "_dispatch"}},
          "site_app": {"App": {"_handle_action"}},
          "messages": {"Dispatcher": {"note", "_route_pending", "_accept", "_run_batch"}},
          "team": {"Team": {"client", "get", "save"}}}
_ASSETS = {"index.html", "style.css", "ui.js", "chat_format.js", "i18n.js", "banzi.png"}
_BROWSER = "guest_browser.mjs"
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
    """Keep ingress, storage, permissions and long-lived resources host-owned."""
    tree = ast.parse(raw, filename=name + ".py")
    pinned = {}
    for owner, names in _HOST.get(name, {}).items():
        node = tree
        if owner:
            found = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
            require(len(found) == 1)
            node = found[0]
        if names is None:
            pinned[owner] = ast.dump(node)
            continue
        for method in names:
            found = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == method]
            require(len(found) == 1)
            pinned[owner, method] = ast.dump(found[0])
    for owner, names in _PORTS.get(name, {}).items():
        nodes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
        require(len(nodes) == 1)
        for method in names:
            found = [n for n in nodes[0].body if isinstance(n, ast.FunctionDef) and n.name == method]
            require(len(found) == 1)
            pinned[owner, method] = ast.dump(found[0].args)
    # No new startup actions while a candidate is being checked. Keep module
    # initialization declarative; never execute launchers or run a second main.
    require(not any(isinstance(n, (ast.Raise, ast.While, ast.With, ast.For)) for n in tree.body))
    return pinned, compile(tree, str(settings.BASE / (name + ".py")), "exec", dont_inherit=True)


class _Runtime:
    """One immutable import graph per verified bundle, without a global reload.

    The package directory can disappear immediately after prepare. Keep code in
    memory. Paths to the database, guides, MCP entry points and installed skills
    always refer to the stable installation, never the temporary extraction.
    """
    def __init__(self, code, version):
        import builtins
        self.code = dict(code)
        self.browser = self.code.pop(_BROWSER)
        self.modules = {}
        self.builtins = dict(vars(builtins), __import__=self._import)
        config = ModuleType("settings")
        vars(config).update(vars(settings))
        config.VERSION = version
        self.modules["settings"] = config
        # Load eagerly. No unvalidated file lookup on deferred imports.
        for name in ("native", "extensions", "team", *sorted(_WORKERS)):
            self.load(name)

    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if not level and (name in self.modules or name in self.code):
            return self.load(name)
        return __import__(name, globals, locals, fromlist, level)

    def load(self, name):
        if name in self.modules:
            return self.modules[name]
        module = self.modules[name] = ModuleType(name)
        module.__file__ = str(settings.BASE / (name + ".py"))
        module.__dict__["__builtins__"] = self.builtins
        exec(self.code[name], vars(module))
        if name == "native":
            # Exceptions, task-local writer and open transports cross generations.
            for key in ("Rejected", "Unknown", "Busy", "OtherWriter", "GuidePending", "_task_connection"):
                setattr(module, key, getattr(native, key))
            module._HostConnection = native._Connection
            module._Connection = type("VersionWriter", (module._Connection, native._Connection), {})
        if name == "extensions":
            module._generation_modules = self.modules
        if name == "scoped_browser":
            module._browser_module = self.browser
        if name == "team":
            import team
            module.Store = team.Store
            # Clients in the common pool are resource owners, not version views.
            module.Native = native.Native
        if name in ("shared_read", "skill_api", "scoped_browser", "banzi_inference"):
            original = __import__(name)
            for key in ("LOCK", "_CAPACITY", "_guard", "_locks", "_SLOT"):
                if hasattr(original, key):
                    setattr(module, key, getattr(original, key))
        return module


def _pin(view, **refs):
    """Data descriptors shadow references without changing the shared host dict."""
    def bound(value):
        return property(lambda _: value)
    cls = type(view)
    result = object.__new__(type(cls.__name__ + "View", (cls,),
                                 {k: bound(v) for k,v in refs.items()}))
    result.__dict__ = vars(view)
    return result


def _team_view(owner, runtime):
    import team
    if runtime is None or not isinstance(owner, team.Team):
        return owner
    impl = runtime.modules["team"].Team
    worker = runtime.modules["native"].Native

    def client_view(api):
        if type(api) is not native.Native:
            return api
        view = object.__new__(worker)
        view.__dict__ = vars(api)
        return view

    class TeamView(impl):
        @property
        def ego(self):
            return runtime.modules["team"].space if owner.ego is team.space else owner.ego

        @property
        def api(self):
            return client_view(owner.api)

        def client(self, c):
            return client_view(super().client(c))

    view = object.__new__(TeamView)
    view.__dict__ = vars(owner)
    return view


def _browser_module(raw):
    # Keep the installed Ego interface and the new adapter together after the
    # staged directory goes away. No command or URL comes from a tool caller.
    text = raw.decode("utf8")
    anchor = "from './ego.mjs'"
    require(text.count(anchor) == 1 and len(raw) <= 512 * 1024)
    url = (settings.BASE / "ego.mjs").as_uri()
    pinned = text.replace(anchor, "from " + json.dumps(url)).encode()
    return "data:text/javascript;base64," + base64.b64encode(pinned).decode("ascii")


def _contract(root, version, *, candidate=False):
    """Digest all fixed code and dependencies. Do not scan any private data."""
    fixed, methods = {}, {}
    for path in _files(root):
        raw = _read(path)
        name = path.stem
        if path.suffix == ".py" and name in _WORKERS:
            fixed[path.name], methods[name] = _surface(name, raw)
        elif path.name == _BROWSER:
            methods[_BROWSER] = _browser_module(raw)
            fixed[path.name] = "ego-adapter-1"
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
    require(methods.keys() == _WORKERS | {_BROWSER})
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
    runtime: object = None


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

    def _build(self, base, version, previous, site, comm, tasks, writer, runtime=None):
        app = self.http.app
        web = self.site.web_unit(self.http, site, base)
        channel = bridge.comm_unit(app.f, comm)
        runner = messages.task_unit(app.d, tasks)
        require(writer.WRITER_PROTOCOL == native.WRITER_PROTOCOL)
        type(runner).writer_connection = writer._Connection
        owner = _team_view(app.t, runtime)
        # Keep one queue, but give each version its own handlers and all nested
        # callbacks. In particular an old send must not re-enter current.comm.
        channel = _pin(channel, team=owner)
        runner = _pin(runner, team=owner, sender=channel.send, check=channel.access,
                      ack=channel.ack, report_bridge=channel)
        type(channel).d = property(lambda _: runner)
        helper = tasks.Collaboration(runner)
        helper.finished = app.d.help.finished
        helper.directories = app.d.help.directories
        router = tasks.dialogs.Router(runner)
        type(runner).help = property(lambda _: helper)
        type(runner).dialogs = property(lambda _: router)
        type(runner).planning = tasks.horse_plans
        web.app = _pin(web.app, t=owner, d=runner, f=channel)
        info = web.app.handle(None, "check", {})
        require(info["version"] == version and info["desktop"] == app.desktop)
        require(web.app.d.s is app.d.s and web.app.f.pipes is app.f.pipes and owner.s is app.t.s)
        require(all(web.assets.values()))
        return Generation(version, web, channel, runner, self, previous, runtime)

    def prepare(self, base: Path, version: str):
        """Prepare from a freshly verified release off the request path."""
        current = self.current
        require(update_source.higher(version, current.version))
        require(base.resolve(strict=True) == base and base.is_dir())
        try:
            contract, methods = _contract(base, version, candidate=True)
        except (FileNotFoundError, KeyError, SyntaxError) as exc:
            raise Incompatible() from exc
        require(contract == self._fixed)
        runtime = _Runtime(methods, version)
        modules = [runtime.modules[name] for name in ("site_app", "bridge", "messages", "native")]
        return self._build(base, version, current.version, *modules, runtime=runtime)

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
