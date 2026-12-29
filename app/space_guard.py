"""Verify fixed Ego bindings and manage dedicated, service-created help spaces."""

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
HELP_ACTIVE = "ego:temporary:v1"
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
    return settings.runtime_root()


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
    # Serialize the short check/create window across the CLI, startup and on-demand recovery.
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
        # The existing enrollment pins OS user, executable and profile.
        # With -S, run the same Python with site packages for psutil.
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


def _invoke(cli, request, *, closing=False):
    prefix = b"BANZI_HELP_CLOSE=" if closing else b"BANZI_CHECK="
    script = file_ok(BASE / "space_guard.mjs")
    source = (
        ("globalThis.banziHelpClose=" if closing else "globalThis.banziSpaceCheck=")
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
        line.removeprefix(prefix)
        for line in (proc.stdout + b"\n" + proc.stderr).splitlines()
        if line.startswith(prefix)
    ]
    require(proc.returncode == 0 and len(lines) == 1 and len(lines[0]) <= 256)
    return json.loads(lines[0])


def probe(cli, name, expected=None):
    request = dict(name=name)
    if expected is not None:
        require(HEX.fullmatch(expected))
        request["expected"] = expected
    row = _invoke(cli, request)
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


def conversation_space(member, uid):
    """Stable full name for an owner, a direct contact or a room."""
    require(isinstance(member, dict) and isinstance(uid, str))
    if uid == "owner":
        name = member.get("spaceName")
        require(isinstance(name, str) and (PERSONAL.fullmatch(name) or COMMUNITY.fullmatch(name)))
        return name
    mid = member.get("id")
    require(isinstance(mid, str) and re.fullmatch(r"[a-f0-9]{32}|deputy", mid) and HEX.fullmatch(uid))
    # A room already has its own UID. No caller, member or room display
    # name enters the label, even after a rename or a change of sender.
    token = digest(["conversation-space-v1", mid, uid])
    return f"Banzi · Chat-{token[:16]} · {token[16:28]}"


def binding(store, mid):
    return _registered(store, store.get("team"), mid)


def _registered(store, team, mid):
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


def _target(store, mid, uid):
    team = store.get("team")
    registered = _registered(store, team, mid)
    name = conversation_space(team["members"][mid], uid)
    if uid == "owner":
        return name, registered, None
    cid = uid + ":" + mid
    chat = team["chats"].get(cid)
    require(
        settings.is_guest_enabled() and chat and chat.get("cid") == cid and chat.get("member") == mid
        and chat.get("uid") == uid and chat.get("thread")
        and chat.get("verifiedProfile") and uid in team.get("people", {})
        and cid not in team["revoked"] and uid not in team.get("owners", ())
    )
    # An exact match must never allow a conversation to take over a
    # registered member space, even if that space is currently missing.
    stem, suffix = name.rsplit(" · ", 1)
    for other in team["members"].values():
        label = str(other.get("spaceName", "")).casefold()
        require(not label.endswith(" · " + suffix) and not label.startswith(stem.casefold() + " · "))
    return name, registered, (chat["thread"], chat["verifiedProfile"], chat.get("project"))


def record(path, text):
    with path.open("x", encoding="ascii") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def chat_slot(mid, uid):
    return "ego:chat:v1:" + digest([mid, uid])


def help_name(token):
    require(HEX.fullmatch(token))
    return f"Banzi · Help-{token[:16]} · {token[16:28]}"


def _unregistered(store, name):
    suffix = name.rsplit(" · ", 1)[1]
    for member in store.get("team")["members"].values():
        require(not str(member.get("spaceName", "")).casefold().endswith(" · " + suffix))


def close_help(store, token, receipt, authorize, stop):
    """Consume one creation receipt before calling Ego. Never replay a lost finish."""
    require(not os.environ.get("BANZI_TEST_CODEX_OFFLINE"))
    name = help_name(token)
    with exclusive(root() / ".private"):
        active = store.get(HELP_ACTIVE) or {}
        require(active.get(token) == receipt and type(receipt["id"]) is int)
        require(not stop.is_set() and authorize())
        live = instance(store)
        require(receipt["instance"] == digest(live[:2]))
        _unregistered(store, name)
        require(not stop.is_set() and authorize())
        store.put(HELP_ACTIVE, {k: v for k, v in active.items() if k != token})
        result = _invoke(live[2], dict(name=name, id=receipt["id"]), closing=True)
        require(result["state"] in ("closed", "absent", "busy", "retained", "unverified"))
        return result["state"]


def ensure_space(
    store, mid, *, authorize, expected_name=None, stop=None, enroll_only=False, uid="owner",
    chat_binding=None, expected_live=None, temporary=None,
):
    """Accept identity from the current roster, never a caller-supplied name or ID."""
    require(not os.environ.get("BANZI_TEST_CODEX_OFFLINE"))
    private = root() / ".private"
    with exclusive(private):

        def check():
            require(stop is None or not stop.is_set())
            require(callable(authorize) and authorize() is not False)
            if temporary:
                _unregistered(store, help_name(temporary[1]))
            return _target(store, mid, uid)

        initial = check()
        name, (registered, _), _thread = initial
        if temporary:
            rid, token = temporary
            require(re.fullmatch(r"msg:[a-f0-9]{64}", rid) and not chat_binding and not enroll_only)
            name = help_name(token)
        require(expected_name is None or name == expected_name)
        live = instance(store)
        require(expected_live is None or live == expected_live)
        key, _, cli, started = live
        if temporary:
            active = store.get(HELP_ACTIVE) or {}
            receipt = dict(job=rid, instance=digest(live[:2]))
        pin = private / "ego-instance.v1"
        pending = private / ("ego-pending-" + digest([mid, name]))

        def verify():
            require(instance(store) == live and check() == initial)

        def confirmed(row):
            # Only service-verified conversations can enroll for the next
            # restart. Never persist a browser number, tab, sender or label.
            if uid != "owner" and chat_binding and callable(getattr(store, "put", None)):
                try:
                    store.put(chat_slot(mid, uid), digest([key, name, chat_binding]))
                except (OSError, sqlite3.Error, RuntimeError):
                    # A missing baseline disables only proactive restoration.
                    pass
            return row["id"]

        def pinned():
            if not settings.desktop():
                require(file_ok(pin).read_text("ascii") == key)

        if not settings.desktop():
            if not pin.exists() and (uid != "owner" or temporary):
                # Only a live, registered member binding can enroll a legacy
                # installation. A derived name cannot vouch for the instance.
                require(probe(cli, registered)["state"] == "present")
                verify()
                record(pin, key)
            if pin.exists():
                pinned()
        first = probe(cli, name)
        if first["state"] == "present":
            if temporary:
                require(active.get(token) == dict(receipt, id=first["id"]))
            verify()
            if not settings.desktop() and not pin.exists():
                # An upgrade may learn its original installation only from a
                # live unique binding, never from a partial or empty roster.
                record(pin, key)
            if pending.exists():
                require(probe(cli, name) == first)
                verify()
                file_ok(pending).unlink()
            return confirmed(first)
        require(not enroll_only and first["state"] == "missing")
        if temporary:
            require(token not in active)
        pinned()
        # The restart worker and on-demand callers share one lock. Never
        # repeat a creation whose reply was lost in the other entry point.
        require(store.get("desktop:ego-restart:pending:v1") != digest(name))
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
        if temporary:
            # Persist proof before the last job check. The request may finish
            # during creation, in which case only its cleanup remains eligible.
            require(instance(store) == live)
            store.put(HELP_ACTIVE, {**active, token: dict(receipt, id=after["id"])})
        verify()
        file_ok(pending).unlink()
        return confirmed(after)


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


def startup(team, stop, gate=None):
    """Run the same per-process guard as the existing desktop launcher."""
    if (
        settings.desktop()
        or getattr(team, "mockapi", True)
        or getattr(team, "demo", False)
        or team.root != root()
        or os.environ.get("BANZI_TEST_CODEX_OFFLINE")
    ):
        return
    import extensions

    require(team.s.root == team.root / ".private")
    recovery = extensions._adapter("ego_recovery")
    recovery.Guard(team.s, stop, portable=True).serve(gate)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--identity"]:
            print(json.dumps(_desktop_instance()))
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
