"""Recover an enrolled roster once per Ego process, also when Ego starts late.

Only process identity is observed while waiting for a restart. Never launch
Ego, claim a tab, replay work or rewrite a member's registered space.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

BASE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(BASE))

import space_guard as spaces  # noqa: E402 - isolated maintenance CLI
from space_guard import digest  # noqa: E402

# Keep existing receipts and installation pins valid across upgrades.
POLICY = "desktop:ego-restart:policy:v1"
REPORT = "desktop:ego-restart:report:v1"
INTENT = "desktop:ego-restart:pending:v1"
LAST = "desktop:ego-restart:processed:v1"
AGE = 120
INTERVAL = 15


class Unsafe(Exception):
    pass


def require(ok, code="unverified"):
    if not ok:
        raise Unsafe(code)


def roster(store, portable=False):
    team = store.get("team")
    members = team["members"]
    bindings = []
    legacy = []
    pattern = spaces.COMMUNITY if portable else spaces.PERSONAL
    for key, m in sorted(members.items()):
        if m.get("retired") or m.get("ready") is not True:
            continue
        name = m.get("spaceName")
        # Older desktops retained creatingSpace even after ready and a valid
        # binding were committed. Their original name is verified at enrollment.
        require(
            m.get("id") == key
            and type(m.get("space")) is int
            and 0 <= m["space"] < 2**53
            and isinstance(name, str)
            and pattern.fullmatch(name)
            and name.strip() == name,
            "invalid_binding",
        )
        # A retired or in-progress record with the same name is ambiguous too.
        require(
            sum(
                str(x.get("spaceName", "")).endswith(" · " + name.rsplit(" · ", 1)[1])
                for x in members.values()
            )
            == 1,
            "duplicate_binding",
        )
        if m.get("creatingSpace"):
            require(not portable and m["creatingSpace"] is True, "invalid_marker")
            legacy.append(digest(["legacy-v1", key, name]))
        bindings.append((key, name, m["space"]))
    require(bindings, "empty_roster")
    return bindings, legacy


def inventory(store, portable=False):
    entries, legacy = roster(store, portable)
    trusted = (store.get(POLICY) or {}).get("legacy", [])
    require(set(legacy).issubset(trusted), "unconfirmed_creation")
    return entries


def flags(args):
    # Only use profile selectors, never persist command lines, URLs or account data.
    values = {}
    for item in args:
        k, sep, value = item.partition("=")
        k = k.lower()
        require(
            k
            not in {
                "--guest",
                "--incognito",
                "--inprivate",
                "--headless",
                "--remote-debugging-port",
                "--remote-debugging-pipe",
                "--ego-server-name",
            },
            "other_instance",
        )
        if k in {"--user-data-dir", "--profile-directory"}:
            require(k not in values and sep and value.strip(), "ambiguous_profile")
            values[k] = value.casefold()
    return sorted(values.items())


def instance():
    """Match one main process to the current user's CLI installation, never a cached ID."""
    import psutil

    cli = Path(shutil.which("ego-browser.exe") or ".").resolve(strict=True)
    require(cli.is_file() and cli.name.lower() == "ego-browser.exe", "cli_unavailable")
    binary = (cli.parent.parent / "ego.exe").resolve(strict=True)
    require(binary.is_file() and binary.parent == cli.parent.parent, "other_instance")
    account = psutil.Process().username().casefold()
    mains = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != "ego.exe":
            continue
        try:
            argv = p.cmdline()
            require(argv, "unverified_instance")
            if any(x.startswith("--type=") for x in argv[1:]):
                continue
            require(
                Path(p.exe()).resolve(strict=True) == binary
                and p.username().casefold() == account,
                "other_instance",
            )
            started = p.create_time()
            key = digest(
                [
                    str(BASE).casefold(),
                    str(binary).casefold(),
                    account,
                    str(Path.home()).casefold(),
                    flags(argv[1:]),
                ]
            )
            mains.append((key, digest([key, p.pid, started]), cli, started))
        except psutil.NoSuchProcess:
            continue
    require(len(mains) == 1, "multiple_instances" if mains else "waiting_for_ego")
    return mains[0]


def query(live, names, **action):
    script = spaces.file_ok(BASE / "ego_recovery.mjs")
    spaces.file_ok(BASE / "space_guard.mjs")
    payload = json.dumps(dict(names=names, **action), ensure_ascii=True)
    source = (
        "globalThis.banziRecovery="
        + payload
        + ";await import("
        + json.dumps(script.as_uri())
        + ");"
    )
    result = subprocess.run(
        [str(live[2]), "nodejs"],
        input=source.encode("ascii"),
        cwd=BASE,
        capture_output=True,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    marker = b"BANZI_EGO_GUARD="
    output = result.stdout + b"\n" + result.stderr
    lines = [s[len(marker) :] for s in output.splitlines() if s.startswith(marker)]
    require(
        result.returncode == 0
        and len(lines) == 1
        and len(lines[0]) <= 256 + 20 * len(names),
        "no_receipt",
    )
    response = json.loads(lines[0])
    if action and response == {"error": "not_started"}:
        raise spaces.NoCreation()
    states = response.get("states")
    require(
        set(response) == {"states", "fingerprint"}
        and isinstance(states, list)
        and len(states) == len(names)
        and all(x in ("present", "missing", "conflict") for x in states)
        and spaces.HEX.fullmatch(response.get("fingerprint", "")),
        "invalid_inventory",
    )
    return response


class Guard:
    def __init__(
        self, store, stop, *, portable=False, identify=None, probe=None, now=time.time
    ):
        self.store, self.stop = store, stop
        self.portable = portable
        self.identify = identify or (
            (lambda: spaces.instance(store)) if portable else instance
        )
        self.probe, self.now = probe or query, now
        self.pin = store.root / "ego-instance.v1"
        self.observed = None

    def policy(self):
        if not self.portable:
            return self.store.get(POLICY)
        if self.pin.exists():
            key = spaces.file_ok(self.pin).read_text("ascii")
            require(spaces.HEX.fullmatch(key), "invalid_pin")
            return dict(instance=key)
        return None

    def report(self, state, **counts):
        row = dict(state=state, **counts)
        previous = self.store.get(REPORT, {})
        if row != {k: v for k, v in previous.items() if k != "at"}:
            self.store.put(REPORT, dict(row, at=int(self.now())))

    def verify(self, live, entries, policy, enrolling=None):
        require(not self.stop.is_set(), "stopped")
        require(self.policy() == policy, "policy_changed")
        if enrolling is None:
            require(inventory(self.store, self.portable) == entries, "roster_changed")
        else:
            require(roster(self.store) == (entries, enrolling), "roster_changed")
        require(self.identify() == live, "instance_changed")

    def snapshot(self, live, entries, policy, enrolling=None):
        previous = None
        names = [name for _, name, _ in entries]
        for n in range(3):
            if n:
                require(not self.stop.wait(INTERVAL), "stopped")
            self.verify(live, entries, policy, enrolling)
            row = self.probe(live, names)
            require(previous is None or previous == row, "inventory_changing")
            previous = row
        self.verify(live, entries, policy, enrolling)
        return previous

    def enroll(self):
        # An explicit local maintenance action. Never bootstrap from a partial list.
        require(not self.portable)
        policy = self.policy()
        live = self.identify()
        require(self.now() - live[3] >= AGE, "warming_up")
        entries, legacy = roster(self.store)
        snapshot = self.snapshot(live, entries, policy, enrolling=legacy)
        require(
            all(s == "present" for s in snapshot["states"]), "incomplete_enrollment"
        )
        with spaces.exclusive(self.store.root):
            self.verify(live, entries, policy, enrolling=legacy)
            self.store.put_many(
                {
                    POLICY: dict(instance=live[0], legacy=legacy),
                    LAST: live[1],
                    INTENT: None,
                    REPORT: dict(state="armed", total=len(entries), at=int(self.now())),
                }
            )

    def cycle(self):
        policy = self.policy()
        if not policy and not self.portable:
            return
        live = self.identify()
        if policy:
            require(live[0] == policy["instance"], "other_instance")
        if live[1] == self.observed or live[1] == self.store.get(LAST):
            return
        require(self.now() - live[3] >= AGE, "warming_up")
        entries = inventory(self.store, self.portable)
        # Only check a settled process once. A failure can still be checked
        # on demand, but never triggers recurring scans of the browser.
        self.observed = live[1]
        self.report("checking", total=len(entries))
        row = self.snapshot(live, entries, policy)
        with spaces.exclusive(self.store.root):
            self.verify(live, entries, policy)
            if not policy:
                # Fresh installs may enroll only from a unique, live binding.
                # A default-only inventory is never enough to pin an instance.
                require(self.portable and "present" in row["states"], "missing_pin")
                spaces.record(self.pin, live[0])
                policy = self.policy()
                require(policy["instance"] == live[0], "other_instance")
            self.recover(live, entries, policy, row)
        # The on-demand guard owns its own lock and receipt for each chat.
        # Complete the member pass first so a chat cannot enroll the instance.
        from space_service import restore_registered

        restore_registered(self.store, live, self.stop)

    def recover(self, live, entries, policy, row):
        names = [name for _, name, _ in entries]
        pending = self.store.get(INTENT)
        if pending:
            # A crash may have happened after creation but before receipt.
            # Only a verified unique match can clear that ambiguity automatically.
            require(
                any(
                    digest(name) == pending and row["states"][j] == "present"
                    for j, name in enumerate(names)
                ),
                "check_previous_creation",
            )
            self.store.put(INTENT, None)
        created = 0
        for j, (mid, name, _) in enumerate(entries):
            if row["states"][j] != "missing":
                continue
            # Do not replay an unresolved on-demand attempt after a restart.
            marker = self.store.root / ("ego-pending-" + digest([mid, name]))
            if marker.exists():
                continue
            self.verify(live, entries, policy)
            expected = list(row["states"])
            expected[j] = "present"
            self.store.put(INTENT, digest(name))
            self.verify(live, entries, policy)
            try:
                fresh = self.probe(live, names, expected=row["fingerprint"], index=j)
            except spaces.NoCreation:
                self.store.put(INTENT, None)
                raise
            require(
                fresh["states"] == expected
                and fresh["fingerprint"] != row["fingerprint"],
                "unexpected_creation",
            )
            self.verify(live, entries, policy)
            require(self.probe(live, names) == fresh, "check_previous_creation")
            self.verify(live, entries, policy)
            self.store.put(INTENT, None)
            row = fresh
            created += 1
        self.verify(live, entries, policy)
        conflicts = len(names) - row["states"].count("present")
        # Store progress separately from the enable switch. A concurrent disable
        # must never be undone by this worker.
        self.store.put_many(
            {
                REPORT: dict(
                    state="conflicts" if conflicts else "verified",
                    at=int(self.now()),
                    total=len(names),
                    created=created,
                    skipped=conflicts,
                ),
                LAST: live[1],
            }
        )

    def serve(self, gate=None):
        while not self.stop.is_set():
            if gate is not None and not gate.enter():
                # A cancelled upgrade will reopen admission without restarting.
                if self.stop.wait(1):
                    return
                continue
            try:
                self.cycle()
            except Exception as exc:
                if self.stop.is_set():
                    break
                code = str(exc) if isinstance(exc, Unsafe) else "check_failed"
                try:
                    self.report(code)
                except Exception:
                    pass
            finally:
                if gate is not None:
                    gate.leave()
            if self.stop.wait(30):
                break


def installed():
    import settings

    return (
        os.name == "nt"
        and settings.desktop()
        and settings.BASE == BASE
        and not os.environ.get("BANZI_TEST_CODEX_OFFLINE")
    )


def start(team, stop):
    if (
        not installed()
        or team.mockapi
        or getattr(team, "demo", False)
        or team.root != spaces.root()
    ):
        return
    require(team.s.root == team.root / ".private")
    worker = threading.Thread(
        target=Guard(team.s, stop).serve, name="EgoRecovery", daemon=True
    )
    worker.start()
    return worker


def main(cmd):
    require(installed(), "wrong_install")
    from team import Store

    store = Store(spaces.root() / ".private")
    try:
        if cmd == "enable":
            Guard(store, threading.Event()).enroll()
        elif cmd == "disable":
            store.put(POLICY, None)
        else:
            require(cmd == "status", "unknown_command")
        print(
            json.dumps(
                dict(
                    enabled=bool(store.get(POLICY)),
                    last=store.get(REPORT),
                    uncertain=bool(store.get(INTENT)),
                )
            )
        )
    finally:
        store.db.close()


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else "status")
    except Exception as exc:
        print(str(exc) if isinstance(exc, Unsafe) else "check_failed")
        sys.exit(1)
