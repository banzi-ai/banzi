"""Regression tests for isolated threads. No live Codex/Ego calls or DNS requests."""

import base64
import json
import os
import socket
import subprocess
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import browser_tool as pages
import isolation
import native


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "My team's 示例"
        self.uid = "1" * 64
        self.cwd = self.root / "项目" / self.uid / "helper"
        self.shared = self.root / "skills" / "brief"
        self.home = self.root / ".codex-community"
        self.file = self.root / ".private" / "banzi-pages.json"
        for p in (self.cwd, self.home, self.file.parent, self.shared):
            p.mkdir(parents=True)
        skill = self.shared / "SKILL.md"
        skill.write_text("Example", "utf8")
        self.member = dict(
            id="helper",
            name="Helper",
            space=7,
            model="demo",
            effort="medium",
            spaceName="Banzi · Helper · abcdef987654",
            business={"brief": str(skill)},
        )
        self.record = dict(url="https://reports.example.org/team", selector="#orders")
        self.file.write_text(
            json.dumps(
                {"brief": {"daily": self.record}, "other": {"secret": self.record}}
            ),
            "utf8",
        )
        self.p = isolation.profile(self.cwd, [self.shared], member=self.member)
        self.api = native._Connection(self.cwd, True, self.p)
        self.chat = dict(
            uid=self.uid,
            member="helper",
            cid=self.uid + ":helper",
            cwd=str(self.cwd),
            project=self.api.project(self.cwd.parent, "Test"),
            verifiedProfile=self.p["name"],
            thread="thread",
        )


class Isolation(Fixture):
    def test_sandbox_failure_hints_never_echo_files_or_identifiers(self):
        for message in (
            "MXC launcher: CreateProcessSecurityEnvironment failed",
            "default_permissions requires a [permissions] table",
        ):
            text = native.guest_diagnostic(message + " secret-value")
            self.assertTrue(text)
            self.assertNotIn("secret-value", text)
        self.assertIsNone(native.guest_diagnostic("unrelated"))

    def test_guest_receives_complete_named_profile_and_only_approved_mcp(self):
        with (
            patch.dict(os.environ, CODEX_HOME=str(self.home), PRIVATE_TOKEN="no"),
            patch("native.subprocess.Popen") as process,
            patch("native.threading.Thread"),
            patch("native.codex_executable", return_value="codex"),
            patch.object(self.api, "call"),
        ):
            self.api.start()
        env = process.call_args.kwargs["env"]
        self.assertNotIn("PRIVATE_TOKEN", env)
        self.assertEqual(env["CODEX_HOME"], str(self.home))
        args = process.call_args.args[0]
        cfg = tomllib.loads(
            "\n".join(args[i + 1] for i, s in enumerate(args) if s == "-c")
        )
        self.assertEqual(cfg["default_permissions"], self.p["name"])
        policy = cfg["permissions"][cfg["default_permissions"]]
        self.assertFalse(policy["network"]["enabled"])
        self.assertEqual(policy["filesystem"][str(self.cwd)], "write")
        self.assertEqual(policy["filesystem"][str(self.shared)], "read")
        self.assertEqual(policy["filesystem"][str(self.cwd / ".codex")], "none")
        self.assertEqual(policy["filesystem"][str(self.cwd / "guidance")], "read")
        self.assertEqual(list(cfg["mcp_servers"]), ["ego_browser"])
        self.assertEqual(
            cfg["mcp_servers"]["ego_browser"]["enabled_tools"], ["banzi_page"]
        )
        self.assertNotIn(self.record["url"], str(args))
        thread = self.api.config(self.member, self.chat)
        self.assertEqual(thread["permissions"], self.p["name"])
        self.assertEqual(thread["config"]["mcp_servers"], cfg["mcp_servers"])
        self.assertEqual(thread["runtimeWorkspaceRoots"], [str(self.cwd)])

    def test_stale_cli_options_paths_and_profiles_rejected(self):
        for bad in (
            dict(self.p, args=["--other"]),
            dict(self.p, cwd=str(self.home)),
            dict(self.p, name="other"),
            dict(self.p, shared=[str(self.root)]),
        ):
            with self.assertRaises(native.Rejected):
                isolation.runtime(bad, self.cwd)
        for path in (self.root, self.cwd, self.cwd.parent):
            with self.assertRaises(native.Rejected):
                isolation.profile(self.cwd, [path])

    def test_owner_reader_cannot_read_guest_and_guest_cannot_read_owner(self):
        owner = native._Connection(self.root)
        with patch.object(owner, "call") as call, self.assertRaises(native.Rejected):
            owner.read(self.chat)
        call.assert_not_called()
        with patch.object(self.api, "call") as call, self.assertRaises(native.Rejected):
            self.api.read(dict(self.chat, uid="owner", cid="owner:helper"))
        call.assert_not_called()

    def test_guest_never_uses_another_writers_queue(self):
        client = native.Native(self.cwd, True, self.p)
        writer = Mock()
        writer.send.side_effect = native.OtherWriter()
        with (
            patch.object(client, "_connect", return_value=writer),
            patch.object(client.reader, "call") as call,
            self.assertRaises(native.Busy),
        ):
            client.send(self.member, self.chat, [], "reply")
        call.assert_not_called()
        writer.close.assert_called_once()


class Insertion(Fixture):
    def setUp(self):
        super().setUp()
        self.api.resume = Mock()
        self.api.turn = "turn"
        self.active = dict(status=dict(type="active"), turns=[])
        self.idle = dict(
            status=dict(type="idle"), turns=[dict(id="turn", status="completed")]
        )
        self.payload = [{"type": "text", "text": "【飞书】补充"}]

    def send(self):
        return self.api.send(self.member, self.chat, self.payload, "client")

    def test_immediate_followup_during_history_lag(self):
        self.api.read = Mock(return_value=self.active)
        self.api.call = Mock(return_value={"turnId": "turn"})
        self.assertEqual(self.send(), ("turn", "插话"))
        self.api.call.assert_called_once_with(
            "turn/steer",
            expectedTurnId="turn",
            input=self.payload,
            threadId="thread",
            clientUserMessageId="client",
        )

    def test_finished_between_read_and_steer(self):
        self.api.read = Mock(side_effect=[self.active, self.idle])
        self.api.call = Mock(side_effect=[native.Busy(), dict(turn=dict(id="next"))])
        self.assertEqual(self.send(), ("next", "已提交"))
        self.assertEqual(
            [c.args[0] for c in self.api.call.call_args_list],
            ["turn/steer", "turn/start"],
        )
        self.assertTrue(
            all(
                c.kwargs["clientUserMessageId"] == "client"
                for c in self.api.call.call_args_list
            )
        )

    def test_unknown_receipt_is_not_replayed(self):
        self.api.read = Mock(return_value=self.active)
        self.api.call = Mock(side_effect=native.Unknown())
        with self.assertRaises(native.Unknown):
            self.send()
        self.api.call.assert_called_once()

    def test_no_guessing_when_writer_cannot_confirm(self):
        self.api.read = Mock(return_value=self.active)
        self.api.call = Mock()
        self.api.completed = "turn"
        with self.assertRaises(native.Busy):
            self.send()
        self.api.call.assert_not_called()


class Browser(Fixture):
    def setUp(self):
        super().setUp()
        self.scope = self.p["browser"]

    def test_only_granted_member_skills(self):
        self.assertEqual(self.p["pages"], ["brief.daily"])
        self.assertEqual(json.loads(pages.fetch(self.scope, {})), ["brief.daily"])
        self.assertFalse(pages.grant(self.cwd, [], self.member))
        self.assertFalse(
            pages.grant(self.cwd, [self.shared], dict(self.member, id="other"))
        )
        self.assertFalse(
            pages.grant(self.cwd, [self.shared], dict(self.member, business={}))
        )
        self.file.write_text("broken", "utf8")
        self.assertFalse(
            isolation.profile(self.cwd, [self.shared], member=self.member)["browser"]
        )

    def test_real_stdio_helper_lists_only_granted_names_without_browser(self):
        config = pages.servers(self.scope)["ego_browser"]
        requests = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18")),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/list"),
            dict(
                id=3, method="tools/call", params=dict(name="banzi_page", arguments={})
            ),
            dict(
                id=4,
                method="tools/call",
                params=dict(name="banzi_page", arguments=dict(page="other.secret")),
            ),
        ]
        proc = subprocess.run(
            [config["command"], *config["args"]],
            cwd=config["cwd"],
            capture_output=True,
            check=True,
            timeout=10,
            input=b"".join(json.dumps(r).encode() + b"\n" for r in requests),
        )
        init, tools, read, denied = [
            json.loads(line) for line in proc.stdout.splitlines()
        ]
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([t["name"] for t in tools["result"]["tools"]], ["banzi_page"])
        self.assertEqual(
            json.loads(read["result"]["content"][0]["text"]), ["brief.daily"]
        )
        self.assertTrue(denied["result"]["isError"])
        self.assertNotIn(self.record["url"].encode(), proc.stdout)

    def test_never_processes_arbitrary_browser_arguments(self):
        with patch("browser_tool.read") as read:
            for args in (
                dict(page="other.secret"),
                dict(page="brief.daily", url=self.record["url"]),
                dict(page="brief.daily", action="click"),
                dict(page="brief.daily", selector="body"),
                dict(action="evaluate"),
            ):
                with self.assertRaises(ValueError):
                    pages.fetch(self.scope, args)
            read.assert_not_called()
        query = dict(
            id=1,
            method="tools/call",
            params=dict(name="banzi_page", arguments={"page": "brief.daily"}),
        )
        with patch("browser_tool.read", side_effect=RuntimeError("hidden")):
            result = pages.respond(self.scope, query)
            self.assertTrue(result["result"]["isError"])
            self.assertNotIn("hidden", str(result))

    def test_disable_and_change_revokes_an_active_grant(self):
        def revoke(*args):
            self.file.write_text("{}", "utf8")
            return "stale result"

        with patch("browser_tool.read", side_effect=revoke) as read:
            with self.assertRaises(ValueError):
                pages.fetch(self.scope, dict(page="brief.daily"))
            edited = dict(self.record, selector="#other")
            self.file.write_text(json.dumps({"brief": {"daily": edited}}), "utf8")
            with self.assertRaises(ValueError):
                pages.fetch(self.scope, dict(page="brief.daily"))
            read.assert_called_once()

    def test_private_addresses_and_noncanonical_locations_never_reach_ego(self):
        for url in (
            "http://reports.example.org/team",
            "https://team.local/",
            "https://user:pass@reports.example.org/",
            "https://127.0.0.1/",
            "https://[::1]/",
            "https://reports.example.org:8443/",
            "https://reports.example.org/team#x",
            "https://reports.example.org/?id=1",
            "https://reports.example.org/%2e%2e/",
            "https://reports.example.org/../",
        ):
            self.assertFalse(pages.valid_url(url))
        for address in (
            "::1",
            "169.254.1.1",
            "192.168.0.1",
            "127.0.0.1",
            "10.0.0.1",
            "fc00::1",
            "224.0.0.1",
        ):
            with (
                patch.object(
                    socket,
                    "getaddrinfo",
                    return_value=[(None, None, None, None, (address, 443))],
                ),
                patch("browser_tool.subprocess.run") as run,
                self.assertRaises(ValueError),
            ):
                pages.read(self.scope, self.record)
            run.assert_not_called()

    def test_only_missing_space_invokes_host_once_without_replaying_read(self):
        for marker, expected in [(b"BANZI_PAGE_MISSING", 2), (b"busy", 1)]:
            with (
                patch.object(pages, "permitted_host", return_value=True),
                patch.object(pages.shutil, "which", return_value=str(self.root / "mock-ego")),
                patch.object(pages.subprocess, "run", side_effect=[
                    SimpleNamespace(returncode=0, stdout=b"", stderr=marker),
                    SimpleNamespace(returncode=0, stdout=b"BANZI_SPACE_VERIFIED\n"),
                ]) as run,
                self.assertRaises(pages.SpaceRestored if expected == 2 else ValueError),
            ):
                pages.fetch(self.scope, {"page": "brief.daily"})
            self.assertEqual(run.call_count, expected)
            if expected == 2:
                self.assertEqual(run.call_args.args[0][-1], "--shared")
                data = json.loads(run.call_args.kwargs["input"])
                self.assertEqual(data, [self.scope, pages.digest(self.record)])
                self.assertNotIn(self.record["url"], str(data))

    def test_ego_reply_is_scoped_and_decoded(self):
        line = b"BANZI_PAGE=" + base64.b64encode("Visible metric".encode()) + b"\n"
        with (
            patch.object(
                socket,
                "getaddrinfo",
                return_value=[(None, None, None, None, ("8.8.8.8", 443))],
            ),
            patch(
                "browser_tool.shutil.which", return_value=str(self.root / "mock-ego")
            ),
            patch(
                "browser_tool.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout=b"", stderr=line),
            ) as run,
        ):
            self.assertEqual(
                pages.fetch(self.scope, dict(page="brief.daily")), "Visible metric"
            )
            command = run.call_args.args[0]
            self.assertEqual(command[1:3], ["nodejs", "-e"])
            data = json.loads(base64.b64decode(command[3].split("'")[1]))
            self.assertEqual(
                data,
                dict(
                    id=self.member["space"],
                    name=self.member["spaceName"],
                    read=self.record,
                ),
            )
            self.assertNotIn("other", str(data))


class WriterLifecycleTests(unittest.TestCase):
    """Drive the real watcher synchronously with a finite set of wakeups."""

    def setUp(self):
        self.client = native.Native(Path("."))
        self.chat = {"thread": "thread-1"}

    def writer(self):
        api = native._Connection(self.client.root)
        self.client.writers[self.chat["thread"]] = api
        api.resumed = self.chat["thread"]
        api.started = api.turn = "first"
        api.proc = Mock()
        api.proc.poll.return_value = None
        api.wake = Mock()
        api.close = Mock()
        api.read = Mock(return_value={"status": {"type": "active"}})
        return api

    def test_rename_only_after_verifying_original_thread_without_resume(self):
        api = self.writer()
        api.call = Mock()
        self.client.rename({"name": "New"}, self.chat)
        api.read.assert_called_once_with(self.chat, False)
        api.call.assert_called_once_with("thread/name/set", threadId="thread-1", name="New")
        api.read.side_effect = native.Rejected("wrong project")
        with self.assertRaises(native.Rejected):
            self.client.rename({"name": "Other"}, self.chat)
        api.call.assert_called_once()
        api.close.assert_not_called()

    def watch(self, api, *ticks):
        actions = iter(ticks)

        def wait(timeout=None):
            try:
                action = next(actions)
            except StopIteration:
                self.fail("Watcher exceeded the simulated wakeups")
            if action:
                action()
            return True

        api.wake.wait.side_effect = wait
        self.client._watch(self.chat, api)

    def test_current_completion_releases_without_another_read(self):
        for failure in (native.Unknown("offline"), None):
            with self.subTest(read="offline" if failure else "stale active"):
                api = self.writer()
                api.completed = api.turn
                api.read.side_effect = failure
                self.watch(api, None)
                api.read.assert_not_called()
                api.close.assert_called_once_with()
                self.assertNotIn(self.chat["thread"], self.client.writers)

    def test_only_the_current_process_thread_and_turn_can_signal_completion(self):
        api = self.writer()
        tid = self.chat["thread"]
        done = dict(
            method="turn/completed", params=dict(threadId=tid, turn=dict(id="first"))
        )
        api._notice(Mock(), done)
        api._notice(
            api.proc, dict(done, params=dict(threadId="other", turn=dict(id="first")))
        )
        api._notice(api.proc, dict(done, params=dict(threadId=tid, turn=None)))
        self.assertFalse(api.confirmed(tid))
        api._notice(api.proc, done)
        self.assertTrue(api.confirmed(tid))
        api._notice(
            api.proc,
            dict(
                method="turn/started", params=dict(threadId=tid, turn=dict(id="second"))
            ),
        )
        api._notice(api.proc, done)
        self.assertFalse(api.confirmed(tid))
        self.assertFalse(
            self.client._finished(
                api,
                dict(
                    status=dict(type="idle"),
                    turns=[dict(id="first", status="completed")],
                ),
            )
        )

    def test_missing_start_receipt_needs_this_client_or_a_new_turn_pair(self):
        api = self.writer()
        tid = self.chat["thread"]
        api.completed = "first"
        api.resume = Mock()
        snapshot = dict(
            status=dict(type="idle"),
            turns=[dict(id="first", status="completed", items=[])],
        )
        api.read.return_value = snapshot
        api.call = Mock(side_effect=native.Unknown("no receipt"))
        with self.assertRaises(native.Unknown):
            api.send(dict(model="demo", effort="low"), self.chat, [], "client")
        api.call.assert_called_once()
        api._notice(
            api.proc,
            dict(
                method="turn/completed",
                params=dict(threadId=tid, turn=dict(id="first")),
            ),
        )
        self.assertFalse(api.confirmed(tid))
        self.assertFalse(self.client._finished(api, snapshot))
        params = dict(threadId=tid, turn=dict(id="second"))
        api._notice(api.proc, dict(method="turn/started", params=params))
        self.assertFalse(api.confirmed(tid))
        snapshot["turns"].append(
            dict(
                id="second",
                status="completed",
                items=[dict(type="userMessage", clientId="client")],
            )
        )
        self.assertTrue(self.client._finished(api, snapshot))
        api._notice(api.proc, dict(method="turn/completed", params=params))
        self.assertTrue(api.confirmed(tid))

    def test_eof_only_reaps_the_original_child(self):
        for done in (True, False):
            with self.subTest(done=done):
                api = self.writer()
                p = api.proc
                p.stdout = Mock()
                p.stdout.__iter__ = Mock(return_value=iter([]))
                if done:
                    api.completed = api.turn
                    p.wait.side_effect = [subprocess.TimeoutExpired("child", 4), 0]
                api._read(p)
                self.assertIsNone(api.proc)
                p.stdin.close.assert_called_once()
                if done:
                    p.terminate.assert_called_once()
                else:
                    p.wait.assert_called_once_with()
                    p.terminate.assert_not_called()

    def test_stale_completion_cannot_close_a_new_turn(self):
        for changed in ("started", "turn"):
            with self.subTest(changed=changed):
                api = self.writer()
                api.completed = "first"
                setattr(api, changed, "second")

                def detach():
                    self.assertIs(self.client.writers.pop(self.chat["thread"]), api)

                self.watch(api, None, detach)
                api.close.assert_not_called()
                self.assertNotIn(self.chat["thread"], self.client.writers)

    def test_read_failure_during_active_turn_waits_for_completion(self):
        api = self.writer()
        active = {"status": {"type": "active"}}
        api.read.side_effect = [active, native.Unknown("offline"), active]

        def complete():
            api.close.assert_not_called()
            self.assertIs(self.client.writers[self.chat["thread"]], api)
            api.completed = api.turn

        self.watch(api, None, None, None, complete)
        self.assertEqual(api.read.call_count, 3)
        api.close.assert_called_once_with()
        self.assertNotIn(self.chat["thread"], self.client.writers)

    def test_projected_interruption_without_completion_is_not_finished(self):
        api = self.writer()
        turn = dict(id=api.turn, status="interrupted", completedAt=None, error=None)
        snapshot = {"status": {"type": "idle"}, "turns": [turn]}
        self.assertFalse(self.client._finished(api, snapshot))
        turn["completedAt"] = 123
        self.assertTrue(self.client._finished(api, snapshot))


if __name__ == "__main__":
    unittest.main()
