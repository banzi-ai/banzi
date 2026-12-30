"""Side-by-side upgrades for the official standalone distribution only."""

import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

import settings
import update_source as source

SWITCH = 75
PERIOD = 6 * 3600
QUIET = 30
WORKER = "BANZI_UPDATE_WORKER"


def packaged(base):
    return (
        not settings.desktop()
        and os.environ.get("BANZI_REPOSITORY", "banzi-ai/banzi") == "banzi-ai/banzi"
        and all(
            (base / name).is_file()
            for name in ("LICENSE", "README.md", "Start-Mac.command")
        )
        and not any((base / name).exists() for name in (".git", ".安装标记", "工作区"))
    )


def private(path):
    if path.resolve() != path or path.is_symlink():
        raise RuntimeError("Linked update directory")
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def token(value):
    if not re.fullmatch("[0-9a-f]{32}", value):
        raise RuntimeError("Invalid update ID")
    return value


def save(path, value):
    tmp = path.with_name("." + uuid4().hex)
    with tmp.open("x", encoding="utf8") as out:
        json.dump(value, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


class Preference:
    """One machine-local preference shared by the launcher and the serving worker."""

    def __init__(self, home):
        self.path = home / "preferences.json"
        self.locked = os.getenv("BANZI_AUTO_UPDATE") == "0"
        self.lock = threading.Lock()

    def enabled(self):
        if self.locked:
            return False
        try:
            if self.path.is_symlink() or self.path.resolve() != self.path:
                return False
            with self.path.open("rb") as handle:
                return json.loads(handle.read(512))["autoUpdate"] is True
        except FileNotFoundError:
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def info(self):
        return dict(enabled=self.enabled(), locked=self.locked)

    def set(self, enabled):
        if type(enabled) is not bool or self.locked:
            raise ValueError("Invalid update setting")
        with self.lock:
            save(self.path, dict(autoUpdate=enabled))
            return self.info()


def state(home):
    path = home / "state.json"
    if not path.exists():
        return {}
    if path.resolve() != path or path.stat().st_nlink != 1:
        raise RuntimeError("Invalid update state")
    return json.loads(path.read_text("utf8"))


def busy(app):
    t, d, f = app.t, app.d, app.f
    if f.busy_for_update():
        return True
    with t.lock:
        if t.get()["pending"] or d.running:
            return True
        if any(lock.locked() for lock in list(d.gates.values())):
            return True
        if any(api.writers or api.reader.wait or getattr(api, "history_busy", False) is True
               for api in (t.api, *t.visitors.values())):
            return True
        return any(b["status"] in d.IN_FLIGHT for b in d.batch())


class Gate:
    """Serialize closing the admission gate with accepting any HTTP request."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.closed = False
        self.stopping = threading.Event()

    def enter(self):
        with self.lock:
            if self.closed:
                return False
            self.active += 1
            return True

    def leave(self):
        with self.lock:
            self.active -= 1

    def drain(self, app, arrival):
        with self.lock:
            if self.closed or self.active:
                return False
            self.closed = True
        done = False
        try:
            # Recheck after closing HTTP admission, so a just-saved opt-out
            # always wins over a previously staged release.
            pref = getattr(app, "update_preference", None)
            if pref and not pref.enabled():
                return False
            if busy(app) or app.d.last_arrival != arrival:
                return False
            if sys.platform == "darwin":
                from shared_mac_route import busy as desktop_busy
                if desktop_busy():
                    return False
            if not app.f.pause_for_update():
                return False
            done = not busy(app) and app.d.last_arrival == arrival
            return done
        finally:
            if not done:
                try:
                    app.f.resume_after_update()
                finally:
                    with self.lock:
                        self.closed = False


def monitor(http, control):
    app = http.app
    since = arrival = None
    while not app.update_gate.stopping.is_set():
        time.sleep(2)
        try:
            if not (control / "request").exists():
                since = None
                continue
            if getattr(http, "units", None) is not None:
                # An older launcher still compares against the initial version.
                # Do not restart into a stale release if the feed has changed.
                version = json.loads((control / "request").read_bytes())
                if not source.higher(version, http.units.current.version):
                    since = None
                    continue
            if busy(app):
                since = None
                continue
            if since is None or arrival != app.d.last_arrival:
                since, arrival = time.monotonic(), app.d.last_arrival
            elif time.monotonic() - since >= QUIET:
                if app.update_gate.drain(app, arrival):
                    http.shutdown()
                    return
                since = None
        except Exception:
            # Unknown activity can only defer a switch.
            since = None


def ready(http, worker):
    """The child holds the writer lock and the port. No jobs or HTTP yet."""
    home = settings.data_root().parent / "BanziUpdates"
    control = home / ("run-" + token(worker))
    if not control.is_dir() or control.resolve() != control:
        raise RuntimeError("Missing update supervisor")
    (control / "admission").mkdir()
    data = state(home)
    tx = data.pop("pending", None)
    if tx:
        if tx["version"] != settings.VERSION or bundle(home, tx) != settings.BASE:
            raise RuntimeError("Unexpected candidate")
        data["active"] = tx
        data.pop("blocked", None)
        data.pop("notice", None)
    http.app.update_preference = Preference(home)
    gate = http.app.update_gate = Gate()
    live = getattr(http, "units", None) is not None
    admitted = threading.Event()

    def watch():
        admitted.wait()
        if not gate.stopping.is_set():
            _retire_deferred(home)
            (live_monitor if live else monitor)(http, control)

    # Start the only fallible worker before committing the trial. Never let it
    # poll, clean up or signal an older launcher while rollback is still possible.
    threading.Thread(target=watch, daemon=True).start()
    try:
        if tx:
            # This is the commit point. After it, never restore a stale snapshot.
            save(home / "state.json", data)
    except BaseException:
        gate.stopping.set()
        raise
    finally:
        admitted.set()
    if not live:
        _announce(control)
    return gate


def cold_monitor(http, control):
    threading.Thread(target=monitor, args=(http, control), daemon=True).start()
    _announce(control)


def _announce(control):
    try:
        save(control / "ready", settings.VERSION)
    except OSError:
        # The monitor may be offline, but the web service can still run.
        pass


def _retire_deferred(home):
    """Only a later worker can retire a superseded, formerly running host."""
    try:
        data = state(home)
        stale = data.get("retiredUnits")
        if (not stale or data.get("pending") or bundle(home, stale) == settings.BASE
                or any(data.get(key, {}).get("id") == stale["id"]
                       for key in ("active", "previousUnits"))):
            return
        retire(home, stale)
        if not any(os.path.lexists(home / (prefix + stale["id"]))
                   for prefix in ("release-", "backup-")):
            data.pop("retiredUnits")
            save(home / "state.json", data)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        # Cleanup failure must not interfere with service or update polling.
        pass


def live_check(http, home):
    """Handle a compatible offer without closing any of the three services.

    No database migration or database restore is allowed here. The previous
    installation stays intact. A cold change is left to the original launcher.
    """
    from live_units import Incompatible

    app, units = http.app, http.units
    pref = app.update_preference
    before = units.current.version
    if not pref.enabled() or app.update_gate.stopping.is_set():
        return
    release = source.latest(before)
    if (not release or not source.higher(release.version, before)
            or not pref.enabled() or app.update_gate.stopping.is_set()):
        return
    data = state(home)
    if data.get("pending") or release.version == data.get("blocked"):
        return
    slot = stage(home, release)
    committed = False
    try:
        path = bundle(home, slot)
        if not packaged(path):
            raise Incompatible()
        update = units.prepare(path, release.version)
        with pref.lock:
            if (not pref.enabled() or app.update_gate.stopping.is_set()
                    or units.current.version != before or state(home) != data):
                return
            previous = data.get("active")
            new = dict(data, active=slot)
            new.pop("blocked", None)
            new.pop("notice", None)
            # Keep the prior verified code. Unlike the full restart path, the
            # in-process handoff only changes a pointer, never the workspace.
            if previous:
                new["previousUnits"] = previous
            stale = data.get("previousUnits")
            if (stale and stale != previous and stale != slot
                    and bundle(home, stale) == settings.BASE):
                new["retiredUnits"] = stale
            units.activate(update, lambda: save(home / "state.json", new))
            committed = True
        if (stale and stale != previous and stale != slot
                and bundle(home, stale) != settings.BASE):
            retire(home, stale)
    finally:
        if not committed:
            retire(home, slot)


def live_monitor(http, control):
    from live_units import Incompatible

    app = http.app
    stop = app.update_gate.stopping
    due = 0
    while not stop.is_set():
        if not app.update_preference.enabled():
            due = 0
        elif time.monotonic() >= due:
            try:
                live_check(http, control.parent)
            except Incompatible:
                # Database, permission, protocol or process-level changes
                # must go through the original snapshot and idle barrier.
                if not stop.is_set() and app.update_preference.enabled():
                    cold_monitor(http, control)
                    return
            except Exception:
                # Keep the working version. Retry silently on the next poll.
                pass
            due = time.monotonic() + PERIOD
        stop.wait(2)


def bundle(home, slot):
    path = home / ("release-" + token(slot["id"]))
    if path.resolve() != path or path.is_symlink():
        raise RuntimeError("Linked release directory")
    return path


def current(base, home, data):
    active = data.get("active")
    if active and source.higher(active["version"], settings.VERSION):
        path = bundle(home, active)
        if not packaged(path) or not (path / "launch.py").is_file():
            raise RuntimeError("Missing active version. Reinstall the current release.")
        return path, active["version"]
    return base, settings.VERSION


def stage(home, release):
    slot = dict(id=uuid4().hex, version=release.version)
    folder = bundle(home, slot)
    keep = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "PATHEXT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "LANG",
        "LC_ALL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("npm missing")
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        work = Path(tmp) / "app"
        source.fetch(release, work)
        if not all((work / n).is_file() for n in ("updater.py", "update_source.py")):
            raise RuntimeError("Update protocol not supported")
        for command in (
            [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            [sys.executable, "-B", "-X", "utf8", "launch.py", "check"],
        ):
            subprocess.run(
                command,
                cwd=work,
                env=env,
                check=True,
                timeout=240,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        work.rename(folder)
    return slot


def room_for_backup(root, home):
    # Leave breathing room for ordinary work. Check before requesting downtime.
    available = shutil.disk_usage(home).free - 128 * 1024 * 1024
    todo = [root]
    while todo:
        for path in todo.pop().iterdir():
            info = path.lstat()
            if (
                getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                return False
            if stat.S_ISDIR(info.st_mode):
                todo.append(path)
            elif stat.S_ISREG(info.st_mode):
                available -= max(4096, info.st_size)
                if available < 0:
                    return False
    return available >= 0


def snapshot(root, home, slot):
    """Cold copy under instance.lock. Never follow workspace links or include the lock."""
    target = home / ("backup-" + token(slot["id"]))

    def skip(folder, names):
        ignored = set()
        for name in names:
            path = Path(folder) / name
            if path == root / ".private" / "instance.lock":
                ignored.add(name)
                continue
            info = path.lstat()
            if stat.S_ISSOCK(info.st_mode):
                ignored.add(name)
            elif (
                getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise RuntimeError("Cannot snapshot reparse point")
        return ignored

    with tempfile.TemporaryDirectory(dir=home) as tmp:
        copy = Path(tmp) / "data"
        shutil.copytree(root, copy, ignore=skip, symlinks=True)
        db = copy / ".private" / "state.sqlite"
        if not db.is_file() or db.resolve() != db:
            raise RuntimeError("Missing database")
        conn = sqlite3.connect(db)
        try:
            if conn.execute("pragma quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("Backup verification failed")
        finally:
            conn.close()
        copy.rename(target)
    return target


def restore(root, home, data):
    """Only a pre-admission failure may reach here. Renames need no extra copy."""
    slot = data["pending"]
    ident = token(slot["id"])
    backup = home / ("backup-" + ident)
    if (
        not (backup / ".private").is_dir()
        or (backup / ".private").resolve() != backup / ".private"
    ):
        raise RuntimeError("Invalid backup")
    failed = private(home / ("failed-" + ident))
    # A crash during a rename leaves the remaining source entries in the backup.
    # The lock itself stays open at its original path throughout.
    for rel in (Path("."), Path(".private")):
        private(failed / "data" / rel)
        if not (
            failed
            / ("restoring-private" if rel == Path(".private") else "restoring-root")
        ).exists():
            for path in list((root / rel).iterdir()):
                if (rel == Path(".") and path.name == ".private") or (
                    rel == Path(".private") and path.name == "instance.lock"
                ):
                    continue
                path.rename(failed / "data" / rel / path.name)
            (
                failed
                / ("restoring-private" if rel == Path(".private") else "restoring-root")
            ).touch()
        for entry in list((backup / rel).iterdir()):
            if entry.name == ".private" and rel == Path("."):
                continue
            if rel == Path(".private") and entry.name == "instance.lock":
                raise RuntimeError("Unexpected lock")
            path = root / rel / entry.name
            if os.path.lexists(path):
                raise RuntimeError("Unexpected data during recovery")
            entry.rename(path)
    data.pop("pending")
    data["blocked"] = slot["version"]
    data.pop("notice", None)
    save(home / "state.json", data)


def retire(home, previous):
    # Only remove a superseded snapshot and cached code created by this updater.
    # Never touch the user's original installation or a failed trial's records.
    if previous:
        ident = token(previous["id"])
        for prefix in ("backup-", "release-"):
            path = home / (prefix + ident)
            if (
                path != settings.BASE
                and path.is_dir()
                and path.resolve() == path
                and not path.is_symlink()
            ):
                shutil.rmtree(path, ignore_errors=True)


def spawn(base, args, control):
    return subprocess.Popen(
        [sys.executable, "-u", "-B", "-X", "utf8", str(base / "launch.py"), *args],
        cwd=base,
        env=dict(os.environ, **{WORKER: control.name[4:]}),
    )


def _running_version(version, data):
    active = data.get("active")
    if active and source.higher(active["version"], version):
        return active["version"]
    return version


def wait_worker(child, home, control, version, enabled, trial, due=0):
    candidate = None
    pref = Preference(home)
    deadline = time.monotonic() + 300
    while child.poll() is None:
        if trial and time.monotonic() >= deadline:
            # Only a candidate still behind the admission barrier can be stopped.
            if not (control / "ready").exists() and state(home).get("pending"):
                try:
                    (control / "admission").mkdir()
                except FileExistsError:
                    pass
                else:
                    child.kill()
                    child.wait()
                    break
            trial = False
        allowed = enabled and pref.enabled()
        expired = False
        if candidate and allowed:
            try:
                version = _running_version(version, state(home))
                expired = not source.higher(candidate["version"], version)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, source.UpdateError):
                pass  # An unreadable state is not evidence that a slot is stale.
        if not allowed or expired:
            due = time.monotonic() + PERIOD if expired else 0
            if candidate:
                try:
                    (control / "request").unlink(missing_ok=True)
                except OSError:
                    pass  # The gated worker also checks the saved preference.
                retire(home, candidate)
                candidate = None
        if (
            allowed
            and not candidate
            and time.monotonic() >= due
            and (control / "ready").exists()
        ):
            due = time.monotonic() + PERIOD
            try:
                version = _running_version(version, state(home))
                release = source.latest(version)
                if (
                    release
                    and pref.enabled()
                    and source.higher(release.version, version)
                    and release.version != state(home).get("blocked")
                ):
                    slot = stage(home, release)
                    try:
                        if not room_for_backup(settings.data_root(), home):
                            raise RuntimeError("Snapshot unavailable")
                        version = _running_version(version, state(home))
                        if (child.poll() is None and pref.enabled()
                                and source.higher(slot["version"], version)):
                            save(control / "request", slot["version"])
                            candidate = slot
                    finally:
                        if not candidate:
                            retire(home, slot)
            except Exception:
                # Keep serving and retry at the next scheduled check.
                due = time.monotonic() + PERIOD
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            continue
    return child.returncode, candidate


def supervise(base, args, restart, writer):
    root = settings.data_root()
    root.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    home = private(root.parent / "BanziUpdates")
    private(home / ".private")
    private(root)
    private(root / ".private")
    enabled = os.getenv("BANZI_AUTO_UPDATE") != "0"
    due = 0
    with writer(home):
        with writer(root):
            data = state(home)
            if data.get("pending"):
                restore(root, home, data)
        while True:
            old = data.get("active")
            path, version = current(base, home, data)
            tx = data.get("pending")
            if tx:
                path, version = bundle(home, tx), tx["version"]
            control = home / ("run-" + uuid4().hex)
            control.mkdir(mode=0o700)
            try:
                try:
                    child = spawn(path, args, control)
                except OSError:
                    if not tx:
                        raise
                    code, candidate = 1, None
                else:
                    code, candidate = wait_worker(
                        child, home, control, version, enabled, tx, due
                    )
                    due = 0
            finally:
                shutil.rmtree(control, ignore_errors=True)
            with writer(root):
                data = state(home)
                if tx and data.get("pending"):
                    restore(root, home, data)
                    args = restart
                    continue
                if tx and old and old["id"] != tx["id"]:
                    retire(home, old)
                if code != SWITCH or not candidate:
                    if candidate:
                        retire(home, candidate)
                    return code
                args = restart
                try:
                    version = _running_version(version, data)
                    if not source.higher(candidate["version"], version):
                        retire(home, candidate)
                        continue
                    snapshot(root, home, candidate)
                    data.update(pending=dict(candidate, previous=version))
                    save(home / "state.json", data)
                except Exception:
                    # No new code has run. Reopen the existing workspace as-is.
                    data = state(home)
                    if data.get("pending"):
                        raise
                    retire(home, candidate)
                    due = time.monotonic() + PERIOD
