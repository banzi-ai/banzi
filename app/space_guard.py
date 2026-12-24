"""One-shot checks for existing Ego bindings. No browser launch, claim or navigation."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(BASE))
import settings  # noqa: E402 - isolated CLI needs the installed directory first

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HEX = re.compile("[0-9a-f]{64}")
PERSONAL = re.compile(r"[^\x00-\x1f\x7f]{1,50} · [0-9a-f]{6}")
COMMUNITY = re.compile(r"Banzi · [^\x00-\x1f\x7f]{1,50} · [0-9a-f]{12}")


def require(ok):
    if not ok:
        raise RuntimeError("Space not verified")


class NoCreation(RuntimeError):
    """The inventory changed before Ego received a creation request."""


class LockNotOpened(PermissionError):
    """The OS denied the guard lock before any browser call or creation intent."""


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=True).encode()).hexdigest()


def file_ok(path):
    require(
        path.resolve(strict=True) == path
        and path.is_file()
        and path.stat().st_nlink == 1
    )
    return path


def root():
    return BASE / "工作区" if settings.desktop() else settings.data_root()


@contextmanager
def snapshot_store():
    # In particular, never initialize a workspace from a CLI invocation.
    from protect import UserCodec

    private = root() / ".private"
    db = file_ok(private / "state.sqlite")
    connection = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("pragma query_only=on")
        codec = UserCodec(private)

        class Reader:
            def get(self, key):
                row = connection.execute(
                    "select v from kv where k=?", (key,)
                ).fetchone()
                return json.loads(codec.unprotect(row[0])) if row else None

        yield Reader()
    finally:
        connection.close()


@contextmanager
def exclusive(private):
    # Serialize the short check/create window across CLI, startup and MCP.
    # A crash releases the OS lock, but deliberately leaves the intent file.
    require(private.resolve(strict=True) == private)
    path = private / "ego-check.lock"
    try:
        lock = path.open("a+b")
    except PermissionError as exc:
        # Later permission failures may occur after Ego has created a space.
        # Only this specific failure is safe to take through command review.
        raise LockNotOpened() from exc
    with lock as handle:
        file_ok(path)
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            def acquire():
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        # A busy worker never bypasses the lock or starts another creation.
        # Keep a deadline even when the original browser command hangs.
        from time import monotonic, sleep

        deadline = monotonic() + 20
        while True:
            try:
                acquire()
                break
            except (BlockingIOError, PermissionError):
                require(monotonic() < deadline)
                sleep(0.15)
        yield


def _desktop_instance():
    import extensions

    adapter = extensions._adapter("ego_recovery")
    require(adapter.installed())
    key, generation, cli, started = adapter.instance()
    return key, generation, str(cli), started


def community_process():
    """Identify one default-profile main process. No process data is persisted."""
    if sys.platform == "win32":
        # No additional Python packages are needed on a clean Windows install.
        shell = (
            Path(os.environ["SystemRoot"])
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        script = """
        $ErrorActionPreference = 'Stop'
        $p = @(Get-CimInstance Win32_Process -Filter "Name='ego.exe'" |
          Where-Object { $_.SessionId -eq (Get-Process -Id $PID).SessionId -and
                        $_.CommandLine -notmatch '--type=' })
        if ($p.Count -ne 1 -or !$p[0].CommandLine -or !$p[0].ExecutablePath -or
            $p[0].CommandLine -match '--(user-data-dir|profile-directory|guest|incognito|inprivate|headless|ego-server-name|remote-debugging)') {exit 1}
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        @($p[0].ExecutablePath,$p[0].ProcessId,([DateTimeOffset]$p[0].CreationDate).ToUnixTimeSeconds()) | ConvertTo-Json -Compress
        """
        raw = subprocess.check_output(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=HIDDEN,
        )
        binary, pid, started = json.loads(raw)
        return str(Path(binary).resolve(strict=True)), pid, started
    require(sys.platform == "darwin")
    # Query only the user's Ego main process, never helpers or other browsers.
    ids = subprocess.check_output(
        ["/usr/bin/pgrep", "-ix", "-u", str(os.getuid()), "ego( lite)?"],
        timeout=5,
        stderr=subprocess.DEVNULL,
    ).split()
    require(len(ids) == 1 and ids[0].isdigit())

    def field(fmt):
        return (
            subprocess.check_output(
                ["/bin/ps", "-ww", "-p", ids[0].decode(), "-o", fmt + "="],
                timeout=5,
                stderr=subprocess.DEVNULL,
                env={"LC_ALL": "C"},
            )
            .decode()
            .strip()
        )

    binary = field("comm")
    args = field("command")
    require(
        binary
        and args
        and not re.search(
            r"--(type=|user-data-dir|profile-directory|guest|incognito|inprivate|headless|ego-server-name|remote-debugging)",
            args,
            re.I,
        )
    )
    return (
        binary,
        int(ids[0]),
        time.mktime(time.strptime(field("lstart"), "%a %b %d %H:%M:%S %Y")),
    )


def instance(store):
    if settings.desktop():
        # The existing enrollment pins OS user, executable and profile. An
        # isolated MCP has no site packages, so use the same Python for psutil.
        if sys.flags.no_site:
            raw = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(file_ok(BASE / "space_guard.py")),
                    "--identity",
                ],
                cwd=BASE,
                timeout=10,
                stderr=subprocess.DEVNULL,
                creationflags=HIDDEN,
            )
            key, generation, cli, started = json.loads(raw)
        else:
            key, generation, cli, started = _desktop_instance()
        policy = store.get("desktop:ego-restart:policy:v1") or {}
        require(
            policy.get("instance") == key
            and store.get("desktop:ego-restart:processed:v1") == generation
        )
        require(
            not store.get("desktop:ego-restart:pending:v1")
            and time.time() - started >= 120
        )
        return key, generation, cli, started
    exe = shutil.which("ego-browser")
    require(exe and Path(exe).is_absolute())
    binary, pid, started = community_process()
    key = digest([str(root()), str(Path.home()), str(Path(exe).parent), binary])
    return key, digest([key, pid, started]), exe, started


def probe(cli, name, expected=None):
    request = dict(name=name)
    if expected is not None:
        require(HEX.fullmatch(expected))
        request["expected"] = expected
    script = file_ok(BASE / "space_guard.mjs")
    source = (
        "globalThis.banziSpaceCheck="
        + json.dumps(request, ensure_ascii=True)
        + ";await import("
        + json.dumps(script.as_uri())
        + ");"
    )
    proc = subprocess.run(
        [cli, "nodejs", "-e", source],
        cwd=BASE,
        capture_output=True,
        timeout=18,
        creationflags=HIDDEN,
    )
    lines = [
        line.removeprefix(b"BANZI_CHECK=")
        for line in (proc.stdout + b"\n" + proc.stderr).splitlines()
        if line.startswith(b"BANZI_CHECK=")
    ]
    require(proc.returncode == 0 and len(lines) == 1 and len(lines[0]) <= 256)
    row = json.loads(lines[0])
    if expected is not None and row == {"error": "not_started"}:
        raise NoCreation()
    require(
        set(row) == {"state", "fingerprint", "id"} and HEX.fullmatch(row["fingerprint"])
    )
    require(row["state"] in ("present", "missing", "conflict"))
    if row["state"] == "present":
        require(type(row["id"]) is int and 0 <= row["id"] < 2**53)
    else:
        require(row["id"] is None)
    return row


def binding(store, mid):
    team = store.get("team")
    member = team["members"][mid]
    name = member["spaceName"]
    require(
        member["id"] == mid
        and member.get("ready") is True
        and not member.get("retired")
    )
    require(type(member["space"]) is int and 0 <= member["space"] < 2**53)
    require((PERSONAL if settings.desktop() else COMMUNITY).fullmatch(name))
    if member.get("creatingSpace"):
        policy = store.get("desktop:ego-restart:policy:v1") or {}
        require(
            settings.desktop()
            and member["creatingSpace"] is True
            and digest(["legacy-v1", mid, name]) in policy.get("legacy", [])
        )
    suffix = name.rsplit(" · ", 1)[1]
    for key, other in team["members"].items():
        if key != mid:
            require(not str(other.get("spaceName", "")).endswith(" · " + suffix))
    return name, member["space"]


def record(path, text):
    with path.open("x", encoding="ascii") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def ensure_space(
    store, mid, *, authorize, expected_name=None, stop=None, enroll_only=False
):
    """Accept identity from the current roster, never a caller-supplied name or ID."""
    require(not os.environ.get("BANZI_TEST_CODEX_OFFLINE"))
    private = root() / ".private"
    with exclusive(private):

        def check():
            require(stop is None or not stop.is_set())
            authorize()
            return binding(store, mid)

        initial = check()
        name, _ = initial
        require(expected_name is None or name == expected_name)
        live = instance(store)
        key, _, cli, started = live
        pin = private / "ego-instance.v1"
        pending = private / ("ego-pending-" + digest([mid, name]))

        def verify():
            require(instance(store) == live and check() == initial)

        def pinned():
            if not settings.desktop():
                require(file_ok(pin).read_text("ascii") == key)

        if not settings.desktop() and pin.exists():
            pinned()
        first = probe(cli, name)
        if first["state"] == "present":
            verify()
            if not settings.desktop() and not pin.exists():
                # An upgrade may learn its original installation only from a
                # live unique binding, never from a partial or empty roster.
                record(pin, key)
            if pending.exists():
                require(probe(cli, name) == first)
                verify()
                file_ok(pending).unlink()
            return first["id"]
        require(not enroll_only and first["state"] == "missing")
        pinned()
        require(time.time() - started >= 120 and not pending.exists())
        for _ in range(2):
            if stop is not None:
                require(not stop.wait(1))
            else:
                time.sleep(1)
            require(probe(cli, name) == first)
        verify()
        pinned()
        record(pending, key)
        # Any exception after this point leaves an uncertain intent. Do not
        # repeat a create until a present, unique binding is observed.
        try:
            after = probe(cli, name, first["fingerprint"])
        except NoCreation:
            file_ok(pending).unlink()
            raise
        require(
            after["state"] == "present" and after["fingerprint"] != first["fingerprint"]
        )
        require(probe(cli, name) == after)
        verify()
        file_ok(pending).unlink()
        return after["id"]


def owner(store):
    cwd = Path.cwd().resolve()
    mid = cwd.name
    require(cwd == root() / "项目" / "班长" / mid)
    cid = "owner:" + mid
    original = store.get("team")["chats"][cid]
    identity = original.get("thread"), original.get("project")

    def authorize():
        team = store.get("team")
        c = team["chats"][cid]
        require(
            cid not in team["revoked"]
            and c["uid"] == "owner"
            and c["member"] == mid
            and c["cid"] == cid
            and c.get("thread") and (c["thread"], c.get("project")) == identity
            and Path(c["cwd"]) == cwd
        )

    authorize()
    name, _ = binding(store, mid)
    return ensure_space(store, mid, authorize=authorize, expected_name=name)


def remember_new(team, mid):
    """Pin the default instance while a newly hired member is still present."""
    if (
        settings.desktop()
        or team.mockapi
        or team.root != root()
        or getattr(team, "demo", False)
        or os.environ.get("BANZI_TEST_CODEX_OFFLINE")
    ):
        return
    try:
        if not (team.root / ".private/ego-instance.v1").exists():
            ensure_space(team.s, mid, authorize=lambda: None, enroll_only=True)
    except Exception:
        # Hiring and chat stay available if Ego is no longer reachable.
        return


def shared(store, scope, record_hash):
    from browser_tool import grant

    require(not settings.desktop() and settings.is_guest_enabled())
    cid = scope["cid"]
    uid, mid = cid.split(":")
    require(HEX.fullmatch(uid) and HEX.fullmatch(record_hash))
    cwd = root() / "项目" / uid / mid

    def authorize():
        team = store.get("team")
        c = team["chats"][cid]
        profile = store.get("isolate:" + cid)
        require(
            c["cid"] == cid
            and c["uid"] == uid
            and c["member"] == mid
            and cid not in team["revoked"]
            and c.get("thread")
            and c["verifiedProfile"] == profile["name"]
            and profile["browser"] == scope
            and Path(c["cwd"])
            == Path(profile["cwd"])
            == cwd.resolve(strict=True)
            == cwd
        )
        current = grant(cwd, profile["shared"], team["members"][mid])
        require(current == scope and record_hash in current["hashes"].values())

    return ensure_space(store, mid, authorize=authorize, expected_name=scope["name"])


def startup(team, stop):
    """Standalone launch only. One pass, no recurring inventory polling."""
    if (
        settings.desktop()
        or getattr(team, "mockapi", True)
        or getattr(team, "demo", False)
        or team.root != root()
        or os.environ.get("BANZI_TEST_CODEX_OFFLINE")
    ):
        return
    try:
        with snapshot_store() as store:
            members = store.get("team")["members"]
            mids = [
                mid
                for mid, m in members.items()
                if m.get("ready") and not m.get("retired")
            ]
            if not mids:
                return
            live = instance(store)
            if not (team.root / ".private/ego-instance.v1").exists():
                for mid in mids:
                    if stop.is_set():
                        return
                    try:
                        ensure_space(
                            store,
                            mid,
                            authorize=lambda: None,
                            stop=stop,
                            enroll_only=True,
                        )
                        break
                    except Exception:
                        continue
                else:
                    return
            delay = 120 - (time.time() - live[3])
            if delay > 0 and stop.wait(delay):
                return
            for mid in mids:
                if stop.is_set():
                    return
                try:
                    ensure_space(store, mid, authorize=lambda: None, stop=stop)
                except Exception:
                    continue
    except Exception:
        # Offline, wrong instance, or no verified baseline. Retry on use only.
        return


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--identity"]:
            print(json.dumps(_desktop_instance()))
        elif sys.argv[1:] == ["--shared"]:
            scope, record_hash = json.loads(sys.stdin.buffer.read(65537))
            with snapshot_store() as reader:
                shared(reader, scope, record_hash)
            print("BANZI_SPACE_VERIFIED")
        else:
            require(len(sys.argv) == 1)
            with snapshot_store() as reader:
                print("BANZI_SPACE=" + str(owner(reader)))
    except LockNotOpened:
        print("BANZI_SPACE_LOCK_DENIED_NOT_STARTED")
        sys.exit(1)
    except PermissionError:
        print("BANZI_SPACE_PERMISSION_DENIED")
        sys.exit(1)
    except Exception:
        print("BANZI_SPACE_UNVERIFIED")
        sys.exit(1)
