"""Regression tests for isolated threads. No live Codex/Ego calls or DNS requests."""

import json
import os
import subprocess
import threading
import tomllib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import extensions
import guest_config
import isolation
import messages
import native
import provider_config
import settings
import team


class DesktopResume(unittest.TestCase):
    """A second Codex process does not see the launcher's temporary -c options."""

    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = path / "Banzi's 项目"
        self.home = path / "local"
        self.home.mkdir()
        self.config = self.home / "config.toml"
        self.original = b'model = "sample"\r\n[mcp_servers.personal]\r\ncommand = "private-program"'
        self.config.write_bytes(self.original)
        self.enterContext(patch.object(settings, "_standalone", True))
        self.enterContext(patch.object(settings, "runtime_root", return_value=self.root))
        self.enterContext(patch.dict(os.environ, BANZI_ALLOW_GUESTS="1"))
        self.enterContext(patch.object(provider_config, "_local", (
            self.root / ".codex-community", self.home)))
        self.mid = "b" * 32
        self.skill = self.root / "skills" / "sample"
        (self.skill / ".local-api").mkdir(parents=True)
        self.member = dict(id=self.mid, ready=True,
                           business={"sample": str(self.skill / "SKILL.md")})
        self.state = dict(chats={}, owners=[], people={}, revoked=[],
                          apps={self.mid: {"version": "active"}}, members={self.mid: self.member})
        self.records = {}
        self.t = team.Team.__new__(team.Team)
        self.t.mockapi = None
        self.t.root, self.t.lock = self.root, threading.RLock()
        self.t.s = SimpleNamespace(get=self.records.get)
        self.t.get = lambda: self.state

    def make(self, group=False):
        uid = team.group_uid(self.mid, "active", "oc_example") if group else "a" * 64
        self.state["people"][uid] = (
            dict(group=True, member=self.mid, binding="active", room="oc_example")
            if group else {self.mid: "sender"})
        cwd = self.root / "项目" / uid / self.mid
        cwd.mkdir(parents=True)
        p = isolation.profile(cwd, [team.GUIDES / "banzi-common", self.skill])
        cid = uid + ":" + self.mid
        c = dict(cid=cid, uid=uid, member=self.mid, group=group, cwd=str(cwd),
                 project="local-" + native.key(str(cwd.parent)), verifiedProfile=p["name"],
                 thread="thread-" + uid[:6])
        self.records["isolate:" + cid] = p
        self.state["chats"][cid] = c
        return c, cwd / ".codex" / "config.toml"

    def test_group_and_dm_open_with_the_original_profile_and_no_global_default(self):
        dm, one = self.make()
        group, two = self.make(group=True)
        for c, path in ((dm, one), (group, two)):
            self.assertTrue(extensions.sync_local_guest(self.t, c))
            cfg = tomllib.loads(path.read_text(encoding="utf8"))
            self.assertNotIn(b"private-program", path.read_bytes())
            self.assertNotIn("mcp_servers", cfg)
            self.assertNotIn("features", cfg)
            self.assertNotIn("notify", cfg)
            self.assertEqual(cfg["memories"], {"use_memories": False, "generate_memories": False})
            self.assertEqual(cfg["default_permissions"], ":workspace")
            self.assertNotIn("permissions", cfg)
            self.assertNotIn("windows", cfg)
            self.assertNotIn("shell_environment_policy", cfg)
            self.assertEqual(cfg["approval_policy"], native.thread_permissions(c, True)["approvalPolicy"])
            with patch("guest_config._replace", side_effect=AssertionError("duplicate write")):
                self.assertTrue(extensions.sync_local_guest(self.t, dict(c)))
        self.assertNotEqual(dm["verifiedProfile"], group["verifiedProfile"])
        self.assertTrue(self.config.read_bytes().startswith(self.original))
        user = tomllib.loads(self.config.read_text(encoding="utf8"))
        self.assertNotIn("default_permissions", user)
        self.assertEqual(set(user["projects"]), {dm["cwd"], group["cwd"]})
        self.state["revoked"].append(dm["cid"])
        self.assertFalse(extensions.sync_local_guest(self.t, dm))
        self.assertFalse(one.exists())
        self.assertTrue(two.is_file())
        self.state["apps"][self.mid]["version"] = "replaced"
        self.assertFalse(extensions.sync_local_guest(self.t, group))
        self.assertFalse(two.exists())
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_upgrade_managed_dm_and_group_keeps_identity_without_legacy_browser(self):
        for group in (False, True):
            c, path = self.make(group=group)
            saved = self.records["isolate:" + c["cid"]]
            old = str(self.skill / ".local-api")
            self.assertNotIn(old, saved["files"])
            files = {}
            for key, value in saved["files"].items():
                files[key] = value
                if key == str(self.skill):
                    files[old] = "none"
            saved["files"] = files
            saved["args"] = isolation._legacy_args(saved)
            if group:
                del saved["files"]
            else:
                del saved["args"]
            self.assertNotIn(old, isolation.runtime(saved, Path(c["cwd"])))
            saved["browser"] = {"root": str(self.root), "hashes": {"old": "old"}}
            original = dict(c)
            raw = ('default_permissions = "' + c["verifiedProfile"] + '"\n'
                   '[windows]\nsandbox = "mxc"\n'
                   '[mcp_servers.ego_browser]\ncommand = "old"\n'
                   '[mcp_servers.personal]\nenabled = false\n'
                   '[mcp_servers.retired]\ncommand = "removed"\ntools.query.approval_mode = "approve"\n').encode()
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(guest_config._LOCAL + guest_config._digest(raw).encode() + b"\n" + raw)
            self.assertTrue(extensions.sync_local_guest(self.t, c))
            self.assertEqual(c, original)
            config = tomllib.loads(path.read_text("utf8"))
            self.assertEqual(config["default_permissions"], ":workspace")
            self.assertEqual(config["approval_policy"], "on-request")
            self.assertNotIn("mcp_servers", config)
            self.assertNotIn("windows", config)
            self.assertNotIn("approve", path.read_text("utf8"))
            self.assertTrue(self.config.read_bytes().startswith(self.original))
            with patch("guest_config._replace", side_effect=AssertionError("replayed migration")):
                self.assertTrue(extensions.sync_local_guest(self.t, c))

    def test_manual_settings_foreign_home_and_conflicting_grants_stay_untouched(self):
        c, path = self.make()
        with patch.object(provider_config, "_local", None):
            self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertFalse(extensions.sync_local_guest(self.t, dict(c, cwd=str(self.home))))
        for key in [c["cwd"], str(path.parents[2])]:
            denied = ('[projects.' + json.dumps(key, ensure_ascii=False)
                      + ']\ntrust_level="untrusted"\n').encode()
            self.config.write_bytes(denied)
            self.assertFalse(extensions.sync_local_guest(self.t, c))
            self.assertFalse(path.exists())
            self.assertEqual(self.config.read_bytes(), denied)
        self.config.write_bytes(self.original)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'model="custom"')
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertEqual(path.read_bytes(), b'model="custom"')
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_recheck_skill_changes_and_never_restore_saved_argv(self):
        c, path = self.make()
        key = "isolate:" + c["cid"]
        self.assertTrue(extensions.sync_local_guest(self.t, c))
        self.member["business"] = {}
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.records[key] = isolation.profile(Path(c["cwd"]), [team.GUIDES / "banzi-common"])
        self.assertTrue(extensions.sync_local_guest(self.t, c))
        self.assertNotIn(str(self.skill), path.read_text("utf8"))
        self.records[key]["args"] = ["-c", "features.hooks=true"]
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_legacy_saved_tools_never_override_personal_tools(self):
        c, path = self.make(group=True)
        personal = self.original + b'\n[mcp_servers.ego_browser]\ncommand="other"'
        self.config.write_bytes(personal)
        self.records["isolate:" + c["cid"]]["desktopTools"] = {"rogue": {"command": "untrusted"}}
        self.assertTrue(extensions.sync_local_guest(self.t, c))
        self.assertNotIn("mcp_servers", tomllib.loads(path.read_text("utf8")))
        self.assertTrue(self.config.read_bytes().startswith(personal))
        self.assertNotIn(b"untrusted", path.read_bytes())
        self.state["revoked"].append(c["cid"])
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertEqual(self.config.read_bytes(), personal)

    def test_edited_file_and_user_permissions_take_precedence(self):
        c, path = self.make()
        collision = self.original + ("\n[permissions." + c["verifiedProfile"]
                                     + "]\nnetwork.enabled=false\n").encode()
        self.config.write_bytes(collision)
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertEqual(self.config.read_bytes(), collision)
        self.config.write_bytes(self.original)
        self.assertTrue(extensions.sync_local_guest(self.t, c))
        custom = path.read_bytes() + b"# edited by user\n"
        path.write_bytes(custom)
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertEqual(path.read_bytes(), custom)

    def test_existing_trust_survives_revoke_and_partial_write_rolls_back(self):
        c, path = self.make(group=True)
        real = guest_config._replace

        def broken(file, old, new):
            if file == self.config:
                raise OSError
            return real(file, old, new)

        with patch.object(guest_config, "_replace", side_effect=broken):
            self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertEqual(self.config.read_bytes(), self.original)
        original = self.original + ('\n[projects.' + json.dumps(c["cwd"], ensure_ascii=False)
                                    + ']\ntrust_level="trusted"\n').encode()
        self.config.write_bytes(original)
        self.assertTrue(extensions.sync_local_guest(self.t, c))
        self.member["retired"] = True
        self.assertFalse(extensions.sync_local_guest(self.t, c))
        self.assertFalse(path.exists())
        self.assertEqual(self.config.read_bytes(), original)


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "My team's 示例"
        # Never discover a real shared launcher from the account running these offline tests.
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root.parent)))
        self.uid = "1" * 64
        self.cwd = self.root / "项目" / self.uid / "helper"
        self.shared = self.root / "skills" / "brief"
        self.home = self.root / ".codex-community"
        for p in (self.cwd, self.home, self.shared):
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
        self.p = isolation.profile(self.cwd, [self.shared])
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

    def test_guest_receives_owner_workspace_and_no_browser_wrapper(self):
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
        self.assertNotIn("default_permissions", cfg)
        self.assertNotIn("windows", cfg)
        self.assertNotIn("mcp_servers", cfg)
        self.assertNotIn(str(self.shared), str(args))
        thread = self.api.config(self.member, self.chat)
        self.assertEqual(thread["permissions"], ":workspace")
        self.assertNotIn("mcp_servers", thread["config"])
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

    def test_old_skill_exclusions_are_inert_and_must_match_exactly(self):
        old = str(self.shared / ".local-api")
        files = {}
        for key, value in self.p["files"].items():
            files[key] = value
            if key == str(self.shared):
                files[old] = "none"
        saved = dict(self.p, files=files)
        saved["args"] = isolation._legacy_args(saved)
        self.assertEqual(isolation.runtime(saved, self.cwd), self.p["files"])
        for changed in (
            {**files, old: "read"},
            {**files, str(self.home / ".local-api"): "none"},
            {**files, str(self.cwd): "read"},
        ):
            bad = dict(saved, files=changed)
            bad["args"] = isolation._legacy_args(bad)
            with self.assertRaises(native.Rejected):
                isolation.runtime(bad, self.cwd)
        with self.assertRaises(native.Rejected):
            isolation.runtime(dict(saved, files=self.p["files"]), self.cwd)
        with self.assertRaises(native.Rejected):
            isolation.runtime(dict(saved, args=saved["args"] + ["-c", "features.hooks=true"]), self.cwd)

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


class QueueConflict(Fixture):
    """An isolated standalone owner and mock app-server. No real desktop calls."""

    def setUp(self):
        self.enterContext(patch.object(settings, "_standalone", True))
        super().setUp()
        cwd = self.root / "项目" / "班长" / "helper"
        cwd.mkdir(parents=True)
        self.api = native.Native(self.root)
        self.owner = dict(uid="owner", cid="owner:helper", member="helper", thread="t",
                          cwd=str(cwd), project=self.api.project(cwd.parent, "Owner"))
        self.turn = dict(id="active", status="inProgress")
        self.payload = [dict(type="text", text="【飞书】test", text_elements=[])]
        self.item = dict(id="q", clientUserMessageId="client", input=self.payload)
        self.api.reader.read = Mock(return_value=dict(name="Helper", turns=[self.turn]))
        self.api.reader.rows = Mock(return_value=[self.item])
        self.api.reader.call = Mock(return_value=dict(queuedSubmission=self.item))
        self.writer = Mock(resumed=None)
        self.api._connect = Mock(return_value=self.writer)
        self.run = self.enterContext(patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=b"invoked")
        ))

    def test_queue_unknown_response_never_tries_a_second_add(self):
        for result in (native.Busy(), native.OtherWriter("thread/resume"), OSError(),
                       native.Unknown(), None, {}, dict(queuedSubmission=None),
                       *(dict(queuedSubmission=dict(self.item, **bad)) for bad in (
                           dict(id=" "), dict(id=1), dict(clientUserMessageId="other"),
                           dict(input=None), dict(input=[]),
                           dict(input=[dict(self.payload[0], text="【飞书】different")]),
                       ))):
            with self.subTest(result=result):
                self.writer.send.side_effect = native.OtherWriter("thread/resume")
                self.api.reader.call = Mock(side_effect=[result])
                with self.assertRaises(native.Unknown):
                    self.api.send(self.member, self.owner, self.payload, "client")
                self.api.reader.call.assert_called_once_with(
                    "thread/queue/add", threadId="t", input=self.payload, clientUserMessageId="client"
                )
        self.api.reader.call.reset_mock()
        with self.assertRaises(native.Rejected):
            self.api._enqueue(self.owner, self.payload, " ")
        self.api.reader.call.assert_not_called()

    def test_resume_conflict_callback_precedes_the_single_queue_attempt(self):
        events = []
        pin = Mock(side_effect=lambda turn: events.append(turn))
        pin.on_conflict.side_effect = lambda: events.append("conflict")
        self.writer.send.side_effect = native.OtherWriter("thread/resume")

        def rpc(method, **params):
            events.append(method)
            if method == "thread/turns/list":
                return dict(data=[self.turn])
            return dict(queuedSubmission=self.item)

        self.api.reader.call.side_effect = rpc
        self.assertEqual(self.api.send_channel(self.member, self.owner, self.payload, "client", pin),
                         ("q", "已入原队列"))
        self.assertEqual(events, ["conflict", "thread/turns/list", "active", "thread/queue/add"])
        self.writer.close.assert_called_once()

    def test_handoff_preempts_queue_only_on_proven_pre_resume_conflict(self):
        class Handoff(Exception):
            pass

        pin = Mock()
        pin.on_conflict.side_effect = Handoff()
        self.writer.send.side_effect = native.OtherWriter("thread/resume")
        with self.assertRaises(Handoff):
            self.api.send_channel(self.member, self.owner, self.payload, "client", pin)
        self.writer.close.assert_called_once()
        self.writer.send.side_effect = native.OtherWriter("turn/start")
        with self.assertRaises(native.OtherWriter):
            self.api.send_channel(self.member, self.owner, self.payload, "client", pin)
        self.writer.send.side_effect = native.OtherWriter("thread/resume")
        self.writer.resumed = "t"
        with patch.object(native, "threading", wraps=threading, Thread=Mock()), self.assertRaises(native.Unknown):
            self.api.send_channel(self.member, self.owner, self.payload, "client", pin)
        pin.on_conflict.assert_called_once_with()
        pin.assert_not_called()
        self.api.reader.call.assert_not_called()

    def test_standalone_guide_checks_owner_workspace_and_exact_turn(self):
        dispatcher = Mock()
        dispatcher.note.return_value = self.payload[0]["text"]
        dispatcher.valid.return_value = dispatcher.check_access.return_value = True
        job = dict(client="client", queue_id="q", via="飞书", status="核实中",
                   targetTurn="active", thread="t", cid="owner:helper")

        def guide(chat, item):
            messages.Dispatcher.guide(dispatcher, self.api, chat, self.member, item, [item], [self.turn])

        with (patch.object(native.os, "name", "nt"), patch.object(native, "Path", type(self.root)),
              patch.object(messages.dialogs, "codex_name", return_value="Helper")):
            guide(self.owner, dict(job, targetTurn="earlier"))
            dispatcher.change.assert_not_called()
            # A guest is eligible, but never on the owner's reader.
            guide(self.chat, dict(job, cid=self.chat["cid"], thread=self.chat["thread"]))
            guide(dict(self.owner, project="elsewhere"), job)
            guide(self.owner, dict(job, queue_id="other"))
            self.run.assert_not_called()
            guide(self.owner, job)
        self.run.assert_called_once()
        self.assertTrue(dispatcher.change.call_args.kwargs["guideRequested"])
        self.api.reader.call.assert_not_called()

    def test_standalone_dm_and_room_can_guide_only_their_original_workspace(self):
        for group in (False, True):
            with self.subTest(group=group):
                client = native.Native(self.cwd, True, self.p)
                c = dict(self.chat, group=group)
                thread = dict(name="Helper", id=c["thread"], cwd=c["cwd"], turns=[self.turn])
                client.reader.call = Mock(return_value=dict(thread=thread))
                client.reader.rows = Mock(return_value=[self.item])
                args = ("Helper", "q", "client", "active", [self.payload[0]["text"]])
                self.run.reset_mock()
                with patch.object(native.os, "name", "nt"), patch.object(native, "Path", type(self.root)):
                    for changed in (dict(project="wrong"), dict(cwd=self.owner["cwd"]),
                                    dict(cid=self.owner["cid"])):
                        self.assertFalse(client.desktop_steer(dict(c, **changed), *args))
                    client.reader.call.assert_not_called()
                    self.run.assert_not_called()
                    self.assertTrue(client.desktop_steer(c, *args))
                    self.run.assert_called_once()
                    thread["id"] = "other"
                    with self.assertRaises(native.Rejected):
                        client.desktop_steer(c, *args)
                    self.run.assert_called_once()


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

    def test_unconfirmed_steer_does_not_reassign_feedback(self):
        self.api._input_client = "before"
        self.api.read = Mock(return_value=self.active)
        self.api.call = Mock(return_value=dict(turnId="turn", clientUserMessageId="other"))
        with self.assertRaises(native.Unknown):
            self.send()
        self.assertEqual(self.api._input_client, "before")
        self.api.call = Mock(side_effect=native.Busy)
        with self.assertRaises(native.Busy):
            self.send()
        self.assertEqual(self.api._input_client, "before")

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


class Collaboration(Fixture):
    """A fake app-server, including the original workspace and approval checks."""

    def setUp(self):
        super().setUp()
        self.member["ready"] = True
        self.payload = [dict(type="text", text="Question")]
        self.watcher = Mock()
        self.enterContext(patch.object(native, "threading", wraps=threading, Thread=self.watcher))
        self.desktop = self.enterContext(patch.object(native.settings, "desktop", return_value=False))
        self.target()

    def target(self, *, guest=True, desktop=False):
        self.desktop.return_value = desktop
        if guest:
            self.client = native.Native(self.cwd, True, self.p)
            self.c = dict(self.chat)
        else:
            self.client = native.Native(self.root)
            cwd = self.root / "项目" / "班长" / self.member["id"]
            cwd.mkdir(parents=True, exist_ok=True)
            self.c = dict(uid="owner", member="helper", cid="owner:helper",
                          cwd=str(cwd), thread="thread",
                          project="desktop-project" if desktop else self.client.project(cwd.parent, "Test"))
        self.api = self.client._connect()
        self.api.close = Mock()
        self.api.call = Mock(side_effect=self.rpc)
        self.client._connect = Mock(return_value=self.api)
        self.client.reader.call = Mock(side_effect=AssertionError("no desktop queue fallback"))
        self.client._enqueue = Mock(side_effect=AssertionError("no queue fallback"))
        self.pre = dict(id="thread", cwd=self.c["cwd"], projectId=self.c["project"],
                        status=dict(type="notLoaded"))
        self.post = dict(self.pre, status=dict(type="idle"),
                         turns=[dict(id="old", status="completed", items=[])])
        self.queue = [dict(data=[]), dict(data=[])]
        self.receipt = dict(turn=dict(id="new"))
        self.resume = dict(
            thread=self.pre, cwd=self.c["cwd"], approvalsReviewer="auto_review",
            approvalPolicy=native.thread_permissions(self.c, guest)["approvalPolicy"],
            activePermissionProfile=dict(id=":workspace"),
            runtimeWorkspaceRoots=[self.c["cwd"]],
            sandbox=dict(type="workspaceWrite", networkAccess=False,
                         writableRoots=[self.c["cwd"]], excludeTmpdirEnvVar=guest,
                         excludeSlashTmp=guest),
        )

    def rpc(self, method, **params):
        self.assertEqual(params["threadId"], self.c["thread"])
        if method == "thread/read":
            return dict(thread=self.post if params["includeTurns"] else self.pre)
        if method == "thread/queue/list":
            return self.queue.pop(0)
        if method == "thread/resume":
            if isinstance(self.resume, Exception):
                raise self.resume
            return self.resume
        if method == "turn/start":
            if isinstance(self.receipt, Exception):
                raise self.receipt
            return self.receipt
        if method == "turn/steer":
            if isinstance(self.steer_receipt, Exception):
                raise self.steer_receipt
            return self.steer_receipt
        self.fail(method)

    def send(self):
        return self.client.send_collaboration(self.member, self.c, self.payload, "client")

    def methods(self):
        return [c.args[0] for c in self.api.call.call_args_list]

    def submit_fresh(self):
        return self.client.send_fresh(self.member, self.c, self.payload, "client")

    def test_fresh_submission_keeps_normal_writer_feedback_and_approvals(self):
        for desktop in (False, True):
            for guest in (False, True):
                with self.subTest(guest=guest, desktop=desktop):
                    self.target(guest=guest, desktop=desktop)
                    self.post["turns"] = []
                    self.client.report_bridge = Mock()
                    self.assertEqual(self.submit_fresh(), ("new", "已提交"))
                    self.assertEqual(self.methods(), [
                        "thread/read", "thread/queue/list", "thread/resume",
                        "thread/read", "thread/queue/list", "turn/start",
                    ])
                    self.api.call.assert_called_with(
                        "turn/start", threadId="thread", input=self.payload,
                        clientUserMessageId="client", model="demo", effort="medium",
                    )
                    self.assertIs(self.client.writers["thread"], self.api)
                    self.assertIs(self.api._feedback, self.client._feedback)
                    self.assertIs(self.api._approvals.bridge, self.client.report_bridge)
                    self.assertFalse(self.api._approvals.starting)
                    self.assertEqual(self.api._input_client, "client")
                    self.assertIsNone(self.api.collaboration)
                    with self.assertRaises(native.Rejected):
                        self.submit_fresh()
                    self.assertEqual(self.methods().count("turn/start"), 1)
                    self.client._enqueue.assert_not_called()

    def test_fresh_submission_uses_task_transport_from_older_generation(self):
        self.target()
        self.post["turns"] = []

        class Previous(native._Connection):
            send_fresh = None
            send = Mock(side_effect=AssertionError("unsafe send"))
            call = self.api.call

        with native.task_writer(Previous):
            self.assertEqual(self.submit_fresh(), ("new", "已提交"))
        writer = self.client.writers["thread"]
        self.assertIs(type(writer), Previous)
        self.assertIsNone(writer.collaboration)
        self.client._connect.assert_not_called()
        Previous.send.assert_not_called()

    def test_fresh_submission_rejects_activity_without_steering_queueing_or_forking(self):
        for case in ("old", "fork", "attached", "before", "after", "unread", "queued",
                     "cursor", "locked", "disconnected", "started", "profile", "wrong-project"):
            with self.subTest(case=case):
                self.target(desktop=True)
                if case != "old":
                    self.post["turns"] = []
                if case == "fork":
                    self.post["forkedFromId"] = "unexpected"
                if case == "attached":
                    self.post["attachedToThreadId"] = "unexpected"
                if case == "before":
                    self.pre["status"] = dict(type="active")
                if case == "after":
                    self.post["status"] = dict(type="active")
                if case == "unread":
                    self.post.pop("turns")
                if case == "queued":
                    self.queue[1]["data"] = [dict(id="already-queued")]
                if case == "cursor":
                    self.queue[0]["nextCursor"] = "more"
                if case == "locked":
                    self.resume = native.OtherWriter("thread/resume")
                if case == "disconnected":
                    self.resume = native.Unknown("connection")
                if case == "started":
                    self.api.started = "active"
                if case == "profile":
                    self.resume["activePermissionProfile"]["id"] = "unexpected"
                if case == "wrong-project":
                    self.post["projectId"] = "other"
                with self.assertRaises(native.Rejected):
                    self.submit_fresh()
                self.assertTrue(set(self.methods()) <= {"thread/read", "thread/resume", "thread/queue/list"})
                self.client._enqueue.assert_not_called()
                self.api.close.assert_called_once()

    def test_fresh_submission_never_replays_uncertain_or_conflicting_receipts(self):
        for receipt in (native.Unknown(), OSError(), None, dict(turn=dict(id="")),
                        dict(threadId="another", turn=dict(id="new")),
                        dict(turn=dict(id="new", clientUserMessageId="another")),
                        native.Busy(), native.OtherWriter()):
            with self.subTest(receipt=receipt):
                self.target()
                self.post["turns"] = []
                self.receipt = receipt
                rejected = isinstance(receipt, native.Rejected)
                with self.assertRaises(native.Rejected if rejected else native.Unknown):
                    self.submit_fresh()
                if rejected:
                    self.api.close.assert_called_once()
                else:
                    self.assertIs(self.client.writers["thread"], self.api)
                    self.assertEqual(self.api.pending_client, "client")
                    with self.assertRaises(native.Rejected):
                        self.submit_fresh()
                self.assertIsNone(self.api.collaboration)
                self.assertEqual(self.methods().count("turn/start"), 1)
                self.client._enqueue.assert_not_called()

    def active_collaboration(self, lost=False):
        self.api.proc = Mock()
        self.api.proc.poll.return_value = None
        if lost:
            self.receipt = native.Unknown()
            with self.assertRaises(native.Unknown):
                self.send()
        else:
            self.assertEqual(self.send(), ("new", "已提交"))
        self.api.call.reset_mock()
        self.client._connect.reset_mock()
        self.pre["status"] = self.post["status"] = dict(type="active")
        self.post["turns"].append(dict(id="new", status="inProgress", items=[
            dict(type="userMessage", clientId="client", content=self.payload)
        ]))
        self.steer_receipt = dict(turnId="new")
        self.follow = [dict(type="text", text="【协作补充】减少数量", text_elements=[])]

    def correct(self, client="follow", turn="new"):
        return self.client.steer_collaboration(self.member, self.c, self.follow, client, turn)

    def test_new_generation_cannot_take_an_active_collaboration(self):
        self.active_collaboration()

        class Updated(native._Connection):
            send_collaboration = Mock(return_value=("second", "已提交"))

        def submit():
            return self.client.send_collaboration(self.member, self.c, self.payload, "next")

        with native.task_writer(Updated):
            with self.assertRaises(native.Busy):
                submit()
            self.assertEqual(self.correct(), ("new", "插话"))
            self.api.close.assert_not_called()
            self.assertIs(self.client.writers["thread"], self.api)
            Updated.send_collaboration.assert_not_called()
            self.post["status"] = dict(type="idle")
            self.post["turns"][-1]["status"] = "completed"
            self.assertEqual(submit(), ("second", "已提交"))
        self.api.close.assert_called_once_with()
        self.assertIs(type(self.client.writers["thread"]), Updated)
        Updated.send_collaboration.assert_called_once_with(self.member, self.c, self.payload, "next")
        self.client._connect.assert_not_called()

    def test_generation_change_keeps_an_unconfirmed_collaboration(self):
        self.active_collaboration(lost=True)
        self.post["status"] = dict(type="idle")
        self.post["turns"].pop()
        with native.task_writer(type("Updated", (native._Connection,), {})):
            with self.assertRaises(native.Busy):
                self.client.send_collaboration(self.member, self.c, self.payload, "next")
        self.assertIs(self.client.writers["thread"], self.api)
        self.assertEqual(self.api.pending_client, "client")
        self.api.close.assert_not_called()
        self.assertEqual(self.methods(), ["thread/read"])

    def test_follow_up_uses_only_existing_writer_and_exact_turn(self):
        for guest in (True, False):
            for desktop in (True, False):
                with self.subTest(guest=guest, desktop=desktop):
                    self.target(guest=guest, desktop=desktop)
                    self.active_collaboration()
                    for client in ("first", "second"):
                        self.assertEqual(self.correct(client), ("new", "插话"))
                        self.api.call.assert_called_with(
                            "turn/steer", threadId="thread", expectedTurnId="new",
                            input=self.follow, clientUserMessageId=client)
                    for duplicate in ("client", "first", "second"):
                        with self.assertRaises(native.Unknown):
                            self.correct(duplicate)
                    self.assertEqual(self.methods(), ["thread/read", "turn/steer"] * 2)
                    self.assertFalse(self.api.call.call_args_list[0].kwargs["includeTurns"])
                    self.assertIs(self.client.writers["thread"], self.api)
                    self.client._connect.assert_not_called()
                    self.api.close.assert_not_called()

    def test_follow_up_rechecks_identity_scope_and_text(self):
        self.target(desktop=True)
        self.active_collaboration()
        for change in (dict(uid="owner"), dict(member="other"), dict(cid="other:helper"),
                       dict(verifiedProfile="other"), dict(cwd=str(self.root))):
            with self.subTest(change=change), self.assertRaises(native.Rejected):
                self.client.steer_collaboration(self.member, dict(self.c, **change),
                                                self.follow, "follow", "new")
        for payload in ([], self.payload, self.follow * 2, [dict(type="image")],
                        [dict(type="text", text="【协作补充】 ")]):
            with self.subTest(payload=payload), self.assertRaises(native.Rejected):
                self.client.steer_collaboration(self.member, self.c, payload, "follow", "new")
        with self.assertRaises(native.Rejected):
            self.correct(turn="")
        with self.assertRaises(native.Rejected):
            self.correct(client="")
        self.api.call.assert_not_called()
        self.pre["projectId"] = "elsewhere"
        with self.assertRaises(native.Rejected):
            self.correct()
        self.assertEqual(self.methods(), ["thread/read"])

    def test_missing_stale_or_unrelated_writer_never_starts_or_queues(self):
        self.follow = [dict(type="text", text="【协作补充】减少数量")]
        with self.assertRaises(native.Busy):
            self.correct()
        self.client._connect.assert_not_called()
        self.client.reader.call.assert_not_called()
        self.active_collaboration()
        with self.assertRaises(native.Busy):
            self.correct(turn="other")
        with patch.multiple(self.api, started="other", turn="other"), self.assertRaises(native.Busy):
            self.correct(turn="other")
        for change in (dict(started="other"), dict(completed="new"), dict(turn="other"),
                       dict(proc=Mock()), dict(resumed="other"), dict(collaboration=None)):
            with self.subTest(change=change), patch.multiple(self.api, **change), self.assertRaises(native.Busy):
                self.correct()
        self.api.call.assert_not_called()
        self.pre["status"] = dict(type="idle")
        with self.assertRaises(native.Busy):
            self.correct()
        self.assertEqual(self.methods(), ["thread/read"])
        self.client._connect.assert_not_called()
        self.client._enqueue.assert_not_called()

    def test_follow_up_lost_start_receipt_needs_original_client_on_active_turn(self):
        self.active_collaboration(lost=True)
        self.post["turns"][-1]["items"][0]["clientId"] = "other"
        with self.assertRaises(native.Busy):
            self.correct()
        self.post["turns"][-1]["items"][0]["clientId"] = "client"
        self.assertEqual(self.correct(), ("new", "插话"))
        self.assertEqual(self.methods(), ["thread/read", "thread/read", "turn/steer"])
        self.assertTrue(self.api.call.call_args_list[0].kwargs["includeTurns"])

    def test_follow_up_preflight_and_explicit_busy_can_wait_without_restart(self):
        self.active_collaboration()
        self.api.call.side_effect = native.Unknown()
        with self.assertRaises(native.Busy):
            self.correct()
        self.api.call.side_effect = self.rpc
        self.steer_receipt = native.Busy()
        with self.assertRaises(native.Busy):
            self.correct()
        self.assertEqual(self.methods(), ["thread/read", "thread/read", "turn/steer"])
        self.assertNotIn("follow", self.api.steer_clients)

    def test_uncertain_follow_up_cannot_replay(self):
        self.active_collaboration()
        for index, reply in enumerate((native.Unknown(), OSError(), None, {}, dict(turnId="other"),
                                       dict(turnId="new", threadId="other"),
                                       dict(turnId="new", clientUserMessageId="other"))):
            self.steer_receipt = reply
            self.api.call.reset_mock()
            for attempt in (1, 2):
                with self.subTest(reply=reply, attempt=attempt), self.assertRaises(native.Unknown):
                    self.correct(str(index))
            self.assertEqual(self.methods(), ["thread/read", "turn/steer"])

    def test_concurrent_corrections_with_same_client_are_sent_once(self):
        self.active_collaboration()
        entering = threading.Barrier(2, timeout=3)

        def submit():
            entering.wait()
            try:
                return self.correct()
            except native.Unknown:
                return "reconcile"

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(submit) for _ in range(2)]
            self.assertCountEqual([j.result() for j in jobs], [("new", "插话"), "reconcile"])
        self.assertEqual(self.methods(), ["thread/read", "turn/steer"])

    def test_follow_up_pins_process_and_rechecks_completion_after_read(self):
        for race in ("complete", "replace", "none"):
            with self.subTest(race=race):
                self.target()
                self.active_collaboration()
                del self.api.call
                self.api.start = Mock(side_effect=AssertionError("must not start"))
                methods = []

                def write(proc, request):
                    methods.append(request["method"])
                    reply = self.rpc(request["method"], **request["params"])
                    self.api.wait[request["id"]].put(dict(result=reply))
                    if race == "complete":
                        self.api.completed = "new"
                    if race == "replace":
                        self.api.proc = Mock()

                self.api._write = write
                if race == "none":
                    self.assertEqual(self.correct(), ("new", "插话"))
                    self.assertEqual(methods, ["thread/read", "turn/steer"])
                else:
                    with self.assertRaises(native.Busy):
                        self.correct()
                    self.assertEqual(methods, ["thread/read"])
                self.api.start.assert_not_called()

    def test_owner_and_isolated_guest_only_start_new_turn_with_original_permissions(self):
        for desktop in (False, True):
            for guest in (False, True):
                with self.subTest(guest=guest, desktop=desktop):
                    self.target(guest=guest, desktop=desktop)
                    self.watcher.reset_mock()
                    self.assertEqual(self.send(), ("new", "已提交"))
                    self.assertEqual(self.methods(), [
                        "thread/read", "thread/queue/list", "thread/resume",
                        "thread/read", "thread/queue/list", "turn/start",
                    ])
                    resume = self.api.call.call_args_list[2].kwargs
                    for k, v in native.thread_permissions(self.c, guest).items():
                        self.assertEqual(resume[k], v)
                    self.api.call.assert_called_with(
                        "turn/start", threadId="thread", input=self.payload,
                        clientUserMessageId="client", model="demo", effort="medium",
                    )
                    self.watcher.assert_called_once_with(
                        target=self.client._watch, args=(self.c, self.api), daemon=True
                    )
                    self.watcher.return_value.start.assert_called_once()
                    self.assertIs(self.client.writers["thread"], self.api)
                    self.api.close.assert_not_called()
                    self.client.read(self.c)  # An older completed turn cannot release this writer.
                    self.api.close.assert_not_called()
                    self.post["turns"].append(dict(id="new", status="completed", items=[]))
                    self.client.read(self.c)
                    self.api.close.assert_called_once()
                    self.assertFalse(self.client.writers)

    def test_mismatched_chat_member_profile_and_workspace_fail_before_read(self):
        self.target(desktop=True)
        for change in (dict(uid="owner", cid="owner:helper"), dict(member="other"),
                       dict(cid="other:helper"), dict(cwd=str(self.root)),
                       dict(verifiedProfile="wrong"), dict(thread=""), dict(creating=True, thread=None)):
            with self.subTest(change=change), self.assertRaises(native.Rejected):
                self.client.send_collaboration(self.member, dict(self.c, **change), self.payload, "c")
        with self.assertRaises(native.Rejected):
            self.client.send_collaboration(self.member, self.c, self.payload, "")
        for change in (dict(id="other"), dict(ready=False), dict(retired=True)):
            with self.assertRaises(native.Rejected):
                self.client.send_collaboration(dict(self.member, **change), self.c, self.payload, "c")
        self.api.call.assert_not_called()

    def test_legacy_creating_marker_needs_the_verified_original_thread(self):
        for guest in (False, True):
            with self.subTest(guest=guest):
                self.target(guest=guest, desktop=True)
                self.c["creating"] = True
                self.pre["id"] = "unrelated"
                with self.assertRaises(native.Rejected):
                    self.send()
                self.assertEqual(self.methods(), ["thread/read"])
                self.target(guest=guest, desktop=True)
                self.c["creating"] = True
                self.assertEqual(self.send(), ("new", "已提交"))
                self.assertNotIn("thread/start", self.methods())
                self.assertTrue(self.c["creating"])

    def test_wrong_thread_project_and_unverified_resume_are_rejected(self):
        for key in ("id", "projectId", "cwd", "approvalPolicy"):
            with self.subTest(key=key):
                self.target(desktop=True)
                (self.resume if key == "approvalPolicy" else self.pre)[key] = "other"
                with self.assertRaises(native.Rejected):
                    self.send()
                self.assertNotIn("turn/start", self.methods())
                self.api.close.assert_called_once()

    def test_existing_writer_and_desktop_writer_are_busy_without_steer_or_enqueue(self):
        live = self.client.writers["thread"] = Mock()
        with self.assertRaises(native.Busy):
            self.send()
        live.close.assert_not_called()
        live.send.assert_not_called()
        self.client._connect.assert_not_called()
        self.target(guest=False, desktop=True)
        self.resume = native.OtherWriter()
        with self.assertRaises(native.Busy):
            self.send()
        self.client._enqueue.assert_not_called()
        self.client.reader.call.assert_not_called()
        self.assertNotIn("turn/start", self.methods())
        self.api.close.assert_called_once()

    def test_queue_must_be_proven_empty_before_and_after_resume(self):
        for index in (0, 1):
            for page in (dict(data=[dict(id="other")]), dict(data=[], nextCursor="more"), {}):
                with self.subTest(index=index, page=page):
                    self.target()
                    self.queue[index] = page
                    with self.assertRaises(native.Busy):
                        self.send()
                    self.assertNotIn("turn/start", self.methods())
                    self.assertEqual(self.methods().count("thread/resume"), index)
                    self.client._enqueue.assert_not_called()

    def held_desktop(self, *, guest=False):
        self.target(guest=guest, desktop=True)
        if guest:
            self.c["verifiedProfile"] = settings.profile_name(self.cwd)
            self.client.profile = dict(self.p, name=self.c["verifiedProfile"])
            self.api.profile = self.client.profile
        self.resume = native.OtherWriter("thread/resume")
        self.payload = [dict(type="text", text="【协作】Original", text_elements=[])]
        home = self.root / "home"
        file = home / ".codex/sessions/one-thread.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
        cwd = self.c["cwd"]
        self.saved = dict(model="demo", reasoning_effort="medium", cwd=cwd,
                          approval_policy="on-request", approvals_reviewer="auto_review",
                          active_permission_profile=dict(id=":workspace"), runtime_workspace_roots=[cwd],
                          permission_profile=dict(network="restricted", file_system=dict(type="restricted",
                              entries=[dict(path=dict(type="path", path=cwd), access="write")])))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(native, "latest_desktop_settings", return_value=self.saved))
        for view in (self.pre, self.post):
            view.update(path=str(file), updatedAt=9)
        self.post["turns"][0].update(completedAt=9)
        self.queued = dict(id="entry", clientUserMessageId="client", input=self.payload)

        def rpc(method, **params):
            if method == "thread/queue/add":
                self.assertEqual(params, dict(threadId="thread", input=self.payload,
                                              clientUserMessageId="client"))
                if isinstance(self.queued, Exception):
                    raise self.queued
                return dict(queuedSubmission=self.queued)
            return self.rpc(method, **params)
        self.api.call.side_effect = rpc

    def test_only_confirmed_idle_owner_handoff(self):
        self.held_desktop()
        self.assertEqual(self.send(), ("entry", "已入原队列"))
        self.assertEqual(self.methods(), ["thread/read", "thread/queue/list", "thread/resume",
                                         "thread/read", "thread/read", "thread/queue/list", "thread/queue/add"])
        self.api.close.assert_called_once()
        self.watcher.assert_not_called()

    def test_handoff_fails_closed(self):
        for case in ("active","incomplete","changed","pending","permission","network","root","wrong","already"):
            with self.subTest(case=case):
                self.held_desktop()
                if case == "active":
                    self.post["turns"][-1].update(status="inProgress")
                if case == "incomplete":
                    self.post["turns"][-1].pop("completedAt")
                if case == "changed":
                    self.post["updatedAt"] = 8
                if case == "pending":
                    self.queue[-1] = dict(data=[dict(id="other")])
                if case == "permission":
                    self.saved["approval_policy"] = "never"
                if case == "network":
                    self.saved["permission_profile"]["network"] = "enabled"
                if case == "root":
                    self.saved["runtime_workspace_roots"].append(str(self.root))
                if case == "wrong":
                    self.pre["projectId"] = "other"
                if case == "already":
                    self.post["turns"][0]["items"] = [dict(type="userMessage", content=self.payload)]
                with self.assertRaises(native.Unknown if case == "already" else native.Rejected):
                    self.send()
                self.assertNotIn("thread/queue/add", self.methods())

    def test_handoff_never_replays_missing_or_changed_receipts(self):
        for receipt in (native.Busy(), {}, dict(id="item", clientUserMessageId="other"),
                        dict(id="item", clientUserMessageId="client", input=[])):
            with self.subTest(receipt=receipt):
                self.held_desktop()
                self.queued = receipt
                with self.assertRaises(native.Unknown):
                    self.send()
                self.assertEqual(self.methods().count("thread/queue/add"), 1)

    def test_lost_queue_receipt_requires_unique_client(self):
        self.held_desktop()
        self.client._queue_target = Mock()
        self.client.reader.rows = Mock()
        for ids, expected in ((["one"],"one"), (["one","two"],None), ([" "],None), ([],None)):
            self.client.reader.rows.return_value = [
                dict(clientUserMessageId="client", id=q) for q in ids
            ]
            self.assertEqual(self.client.queued(self.c, "client"), expected)

    def test_handoff_unknown_before_queue_can_wait(self):
        self.held_desktop()
        self.queue[-1] = None
        with self.assertRaises(native.Busy):
            self.send()
        self.assertNotIn("thread/queue/add", self.methods())

    def test_idle_handoff_uses_the_same_checks_for_dm_and_group_help(self):
        for group in (False, True):
            with self.subTest(group=group):
                self.held_desktop(guest=True)
                self.c["group"] = group
                self.assertEqual(self.send(), ("entry", "已入原队列"))
                self.assertEqual(self.methods(), ["thread/read", "thread/queue/list", "thread/resume",
                                                 "thread/read", "thread/read", "thread/queue/list", "thread/queue/add"])
                self.held_desktop(guest=True)
                self.c["group"] = group
                self.client.profile["desktopProof"] = "workspace:different"
                with self.assertRaises(native.Busy):
                    self.send()
                self.assertNotIn("thread/queue/add", self.methods())

    def test_handoff_rejects_unverified_policy_or_non_desktop(self):
        self.payload = [dict(type="text", text="【协作】Original")]
        for guest, desktop in ((True,True), (True,False), (False,False)):
            self.target(guest=guest, desktop=desktop)
            self.resume = native.OtherWriter("thread/resume")
            with self.assertRaises(native.Busy):
                self.send()
            self.assertEqual(self.methods(), ["thread/read","thread/queue/list","thread/resume"]
                             + (["thread/read"] if desktop else []))

    def test_unknown_preflight_is_safe_to_wait_but_does_not_submit(self):
        self.resume = native.Unknown()
        with self.assertRaises(native.Busy):
            self.send()
        self.assertNotIn("turn/start", self.methods())
        self.assertNotIn("turn/steer", self.methods())

    def test_concurrent_calls_start_one_turn_and_lock_only_the_target(self):
        entering = threading.Barrier(2, timeout=3)
        first = threading.Event()
        release = threading.Event()

        def submit():
            entering.wait()
            try:
                return self.send()
            except native.Busy:
                return "busy"

        def block(method, **params):
            if method == "turn/start":
                first.set()
                self.assertTrue(release.wait(3))
            return self.rpc(method, **params)

        self.api.call.side_effect = block
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(submit) for _ in range(2)]
            try:
                self.assertTrue(first.wait(3))
                self.assertFalse(self.client._gate("thread").acquire(blocking=False))
                with self.client._gate("another"):
                    self.assertFalse(self.client.writers)
            finally:
                release.set()
            self.assertCountEqual([t.result() for t in tasks], [("new", "已提交"), "busy"])
        self.assertEqual(self.methods().count("turn/start"), 1)
        self.client._connect.assert_called_once()

    def test_replaced_process_after_queue_check_never_receives_turn_start(self):
        del self.api.call
        self.api.proc = Mock()
        self.api.start = Mock()
        methods = []

        def write(proc, request):
            methods.append(request["method"])
            reply = self.rpc(request["method"], **request["params"])
            self.api.wait[request["id"]].put(dict(result=reply))
            if not self.queue:
                self.api.proc = Mock()

        self.api._write = write
        with self.assertRaises(native.Unknown):
            self.send()
        self.assertEqual(methods[-1], "thread/queue/list")
        self.assertNotIn("turn/start", methods)
        self.api.start.assert_called_once()

    def test_activity_after_resume_never_steered_or_closed(self):
        self.pre["status"] = dict(type="active")
        with self.assertRaises(native.Busy):
            self.send()
        self.assertEqual(self.methods(), ["thread/read"])
        for update in (dict(status=dict(type="active")),
                       dict(turns=[dict(id="current", status="inProgress")]),
                       dict(turns=[dict(id="current", status="interrupted", completedAt=None)])):
            with self.subTest(update=update):
                self.target()
                self.post.update(update)
                with self.assertRaises(native.Busy):
                    self.send()
                self.assertNotIn("turn/start", self.methods())
                self.assertNotIn("turn/steer", self.methods())
                self.assertIs(self.client.writers["thread"], self.api)
                self.api.close.assert_not_called()

    def test_missing_or_stale_receipt_keeps_client_for_reconciliation_only(self):
        for receipt in (native.Unknown(), OSError(), None, {}, dict(turn=dict(id="old")),
                        dict(turn=dict(id="new", clientUserMessageId="other")),
                        dict(turn=dict(id="")), dict(turn=dict(id="new"), threadId="other")):
            with self.subTest(receipt=receipt):
                self.target()
                self.receipt = receipt
                with self.assertRaises(native.Unknown):
                    self.send()
                self.assertIsNone(self.api.turn)
                self.assertEqual(self.api.pending_client, "client")
                with self.assertRaises(native.Busy):
                    self.send()
                self.assertEqual(self.methods().count("turn/start"), 1)
                self.client._enqueue.assert_not_called()
                self.client.read(self.c)
                self.api.close.assert_not_called()
                self.post["turns"].append(dict(id="new", status="completed", items=[
                    dict(type="userMessage", clientId="client")
                ]))
                self.client.read(self.c)
                self.api.close.assert_called_once()

    def test_recovered_client_is_never_submitted_twice(self):
        self.post["turns"][0]["items"] = [dict(type="userMessage", clientId="client")]
        with self.assertRaises(native.Unknown):
            self.send()
        self.assertNotIn("turn/start", self.methods())


class HistoryReaders(unittest.TestCase):
    def setUp(self):
        self.client = native.Native(Path("."))
        self.addCleanup(self.client.close)
        self.chat = dict(thread="chat", project="project", cwd=str(Path(".").resolve()))
        self.meta = dict(id="chat", projectId="project", cwd=self.chat["cwd"],
                         updatedAt=5, status=dict(type="notLoaded"))
        self.head = dict(id="new", status="completed", items=[])
        self.page = dict(data=[self.head], itemsRevision="full", nextCursor="next")
        self.stamp = dict(data=[dict(self.head, itemsView="notLoaded")], itemsRevision="meta")

    def test_head_checks_scope_once_and_probes_once_on_hot_process(self):
        api = self.client._connect()
        api.close = Mock()
        api.call = Mock(side_effect=[
            dict(thread=self.meta), self.stamp, self.page,
            dict(thread=self.meta), self.stamp,
        ])
        with patch.object(native.settings, "desktop", return_value=True), \
                patch.object(self.client, "_connect", return_value=api) as connect, \
                patch.object(self.client.reader, "call") as general:
            page = self.client.history_head(self.chat, limit=6)
            self.assertEqual(page["revision"], native.key("meta", 5, self.stamp["data"]))
            self.assertEqual(self.client.history_revision(self.chat), page["revision"])
            self.assertEqual(page["nextCursor"], "next")
            self.assertNotIn("revision", self.page)
            general.assert_not_called()
            connect.assert_called_once()
            self.assertEqual([x.args[0] for x in api.call.call_args_list], [
                "thread/read", "thread/turns/list", "thread/turns/list",
                "thread/read", "thread/turns/list",
            ])
            self.assertFalse(api.call.call_args_list[0].kwargs["includeTurns"])
            self.assertEqual(api.call.call_args_list[1].kwargs,
                             dict(threadId="chat", itemsView="notLoaded", limit=1, sortDirection="desc"))
            self.assertEqual(api.call.call_args_list[2].kwargs,
                             dict(threadId="chat", itemsView="full", limit=6, cursor=None, sortDirection="desc"))
        self.assertFalse(self.client.history_busy)
        self.client.close()
        api.close.assert_called_once()
        with self.assertRaises(native.Unknown):
            self.client.history_head(self.chat)

    def test_head_rejects_unverified_scope_and_never_caches_a_changed_head(self):
        api = self.client._connect()
        api.call = Mock(side_effect=[
            dict(thread=dict(self.meta, projectId="other")),
            dict(thread=dict(self.meta, cwd="elsewhere")),
            dict(thread=dict(self.meta, id="other")),
            dict(thread=self.meta), self.stamp, dict(data=[dict(self.head, id="changed")]),
            dict(thread=self.meta), native.Rejected("unsupported"), self.page,
        ])
        with patch.object(native.settings, "desktop", return_value=True), \
                patch.object(self.client, "_connect", return_value=api):
            for _ in range(3):
                with self.assertRaises(native.Rejected):
                    self.client.history_head(self.chat)
            self.assertEqual(api.call.call_count, 3)
            self.assertIsNone(self.client.history_head(self.chat)["revision"])
            self.assertIsNone(self.client.history_head(self.chat)["revision"])

    def test_process_replaced_after_scope_check_never_receives_page_rpc(self):
        api = self.client._connect()
        api.start = Mock()
        api.close = Mock()
        api.proc = Mock()

        def write(proc, req):
            api.wait[req["id"]].put(dict(result=dict(thread=self.meta)))
            api.proc = Mock()

        api._write = Mock(side_effect=write)
        with patch.object(native.settings, "desktop", return_value=True), \
                patch.object(self.client, "_connect", return_value=api):
            with self.assertRaises(native.Unknown):
                self.client.history_head(self.chat)
        api._write.assert_called_once()
        api.start.assert_called_once()
        self.assertFalse(self.client.history_busy)
        self.assertFalse(hasattr(api._history, "process"))

    def test_history_contains_only_checks_ids_in_verified_metadata_pages(self):
        api = self.client._connect()
        api.call = Mock(side_effect=[
            dict(thread=self.meta),
            dict(data=[dict(id="a", itemsView="notLoaded", items=[])], nextCursor="older"),
            dict(data=[dict(id="b")]),
            dict(thread=dict(self.meta, projectId="wrong")),
        ])
        with patch.object(native.settings, "desktop", return_value=True), \
                patch.object(self.client, "_connect", return_value=api):
            self.assertTrue(self.client.history_contains(self.chat, ["a", "b", "a"]))
            with self.assertRaises(native.Rejected):
                self.client.history_contains(self.chat, ["a"])
        self.assertEqual(api.call.call_count, 4)
        for i, cursor in enumerate([None, "older"], start=1):
            call = api.call.call_args_list[i]
            self.assertEqual(call.args, ("thread/turns/list",))
            self.assertEqual(call.kwargs, dict(threadId="chat", cursor=cursor,
                             itemsView="notLoaded", sortDirection="desc", limit=100))

    def test_history_contains_requires_complete_proof_within_five_pages(self):
        api = self.client.reader = Mock()
        for ids in ([], [None], [""], "a", (str(i) for i in range(501))):
            self.assertFalse(self.client.history_contains(self.chat, ids))
        api.read.assert_not_called()
        for replies in (
            [native.Rejected("unsupported")],
            [dict(data=[dict(id="a")])],
            [dict(data=[dict(id="a"), dict(id="b", itemsView="full")])],
            [dict(data=[dict(id="a"), {}])],
            [dict(data=[dict(id="a")], nextCursor="loop")] * 2,
            [dict(data=[dict(id=str(i))], nextCursor=str(i)) for i in range(5)],
        ):
            api.call.reset_mock()
            api.call.side_effect = replies
            self.assertFalse(self.client.history_contains(self.chat, ["a", "b"]))
            self.assertEqual(api.call.call_count, len(replies))
        api.read.assert_called_with(self.chat, False)

    def test_parallel_reads_are_bounded_independent_and_closed(self):
        release = threading.Event()
        entered = [threading.Event(), threading.Event()]
        readers = []

        def connect():
            api = native._Connection(self.client.root)
            index = len(readers)
            readers.append(api)

            def read(c, full):
                self.assertFalse(full)
                entered[index].set()
                self.assertTrue(release.wait(5))
                return self.meta

            api.read = read
            api.call = Mock(return_value=self.stamp)
            api.close = Mock()
            return api

        with patch.object(self.client, "_connect", side_effect=connect), \
                ThreadPoolExecutor(max_workers=3) as pool:
            a = pool.submit(self.client.history_revision, self.chat)
            try:
                self.assertTrue(entered[0].wait(2))
                b = pool.submit(self.client.history_revision, dict(self.chat, thread="b"))
                self.assertTrue(entered[1].wait(2))
                self.assertTrue(self.client.history_busy)
                c = pool.submit(self.client.history_revision, dict(self.chat, thread="c"))
            finally:
                release.set()
            self.assertTrue(a.result() and b.result() and c.result())
        self.assertFalse(self.client.history_busy)
        self.assertEqual(len(readers), 2)
        self.client.close()
        for api in readers:
            api.close.assert_called_once()

    def test_delivery_short_page_needs_exact_turn_ids_in_time_order(self):
        old = dict(self.head, id="old")
        latest = dict(self.head, status="interrupted", completedAt=None)
        api = self.client.reader
        api.read = Mock(return_value=self.meta)
        api.call = Mock(return_value=dict(data=[latest, old]))
        jobs = [dict(turn="old"), dict(turn="new")]
        self.assertEqual(self.client.delivery_turns(self.chat, jobs), [old, latest])
        api.read.assert_called_once_with(self.chat, False)
        api.call.assert_called_once_with("thread/turns/list", threadId="chat", cursor=None,
                                         limit=3, sortDirection="desc", itemsView="full")

    def test_shutdown_drains_active_read_and_rejects_new_leases(self):
        api = self.client._connect()
        entered, release = threading.Event(), threading.Event()

        def read(c, full):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.meta

        api.read = read
        api.call = Mock(return_value=self.stamp)
        api.close = Mock()
        with patch.object(self.client, "_connect", return_value=api), \
                ThreadPoolExecutor(max_workers=2) as pool:
            current = pool.submit(self.client.history_revision, self.chat)
            try:
                self.assertTrue(entered.wait(2))
                closing = pool.submit(self.client.close)
                with self.client._history_gate:
                    self.assertTrue(self.client._history_gate.wait_for(
                        lambda: self.client._history_closed, timeout=2))
                self.assertFalse(closing.done())
                with self.assertRaises(native.Unknown):
                    self.client.history_revision(dict(self.chat, thread="other"))
                api.close.assert_not_called()
            finally:
                release.set()
            self.assertTrue(current.result())
            closing.result()
        api.close.assert_called_once()

    def test_delivery_falls_back_on_unknown_job_missing_turn_or_stale_status(self):
        api = self.client.reader
        full = [dict(self.head, id="full")]
        api.read = Mock(side_effect=lambda c, all=True: dict(turns=full) if all else
                        dict(status=dict(type="idle")))
        api.call = Mock()
        for jobs in ([], [dict(client="client")], [dict(turn="new"), dict(client="missing")],
                     [dict(turn=str(i)) for i in range(6)]):
            self.assertEqual(self.client.delivery_turns(self.chat, jobs), full)
        api.call.assert_not_called()
        for page in (
            dict(data=[]), dict(data=[dict(self.head, id="other")]),
            dict(data=[self.head, self.head]), dict(data=[dict(self.head, status="inProgress")]),
            dict(data=[dict(self.head, itemsView="notLoaded")]), native.Rejected("unsupported"),
        ):
            api.call.side_effect = [page]
            self.assertEqual(self.client.delivery_turns(self.chat, [dict(turn="new")]), full)
        api.read.side_effect = native.Rejected("wrong scope")
        with self.assertRaises(native.Rejected):
            self.client.delivery_turns(self.chat, [dict(turn="new")])

    def test_active_writer_never_released_by_page_or_cached_as_idle(self):
        writer = self.client._connect()
        self.client.writers["chat"] = writer
        writer.read = Mock(return_value=dict(status=dict(type="active")))
        writer.close = Mock()
        turn = dict(self.head, status="inProgress")
        writer.call = Mock(return_value=dict(data=[turn]))
        self.assertIsNone(self.client.history_head(self.chat)["revision"])
        self.assertEqual(self.client.delivery_turns(self.chat, [dict(turn="new")]), [turn])
        writer.close.assert_not_called()
        self.assertEqual(writer.call.call_count, 2)
        writer.turn = "different"
        writer.read.return_value = dict(status=dict(type="active"), turns=[self.head, turn])
        self.assertEqual(self.client.delivery_turns(self.chat, [dict(turn="new")]), [self.head, turn])
        writer.close.assert_not_called()
        writer.turn = "new"
        writer.read.return_value = dict(status=dict(type="idle"), turns=[self.head])
        self.assertEqual(self.client.delivery_turns(self.chat, [dict(turn="new")]), [self.head])
        writer.read.assert_called_with(self.chat, True)
        writer.close.assert_called_once()
        self.assertNotIn("chat", self.client.writers)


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

    def test_headless_client_never_decides_server_approvals_or_logs_arguments(self):
        api = self.writer()
        proc = api.proc
        self.client._bind_feedback(api)
        params = dict(threadId=api.resumed, turnId=api.turn, conversationId=api.resumed,
                      command="private-command", grantRoot="private-root", reason="private-reason")
        methods = [
            "item/commandExecution/requestApproval", "item/fileChange/requestApproval",
            "item/permissions/requestApproval", "mcpServer/elicitation/request",
            "applyPatchApproval", "execCommandApproval", "account/chatgptAuthTokens/refresh",
            "item/tool/call", "unknown",
        ]
        proc.stdout.__iter__ = Mock(return_value=iter([
            json.dumps(dict(id=i, method=method, params=params)) for i, method in enumerate(methods)
        ]))
        api._read(proc)
        replies = [json.loads(call.args[0]) for call in proc.stdin.write.call_args_list]
        self.assertEqual([x["id"] for x in replies], list(range(len(methods))))
        for r in replies:
            self.assertEqual(set(r), {"id", "error"})
            self.assertEqual(r["error"], dict(code=-32601, message="Unsupported Codex server request"))
        self.assertEqual(self.client._feedback.read("thread-1", "first"), ([
            "command:interactive", "file:interactive", "permissions:interactive", "tool:interactive"], []))
        self.assertNotIn("private-", str(replies) + str(self.client._feedback.rows))

    def test_unsupported_prompt_preserves_codex_review_and_following_rpc(self):
        api = self.writer()
        proc = api.proc
        self.client._bind_feedback(api)
        params = dict(threadId=api.resumed, turnId=api.turn)
        reply = Mock()
        api.wait[71] = reply
        messages = [
            dict(method="item/autoApprovalReview/completed", params=dict(
                params, action=dict(type="command"), review=dict(status="approved"))),
            dict(id="prompt", method="item/commandExecution/requestApproval", params=dict(
                params, kind="humanCommand", networkApprovalContext=dict(host="private-host"))),
            dict(method="item/autoApprovalReview/completed", params=dict(
                params, action=dict(type="applyPatch"), review=dict(status="denied"))),
            dict(id=71, result=dict(ok=True)),
        ]
        proc.stdout.__iter__ = Mock(return_value=map(json.dumps, messages))
        api._read(proc)
        proc.stdin.write.assert_called_once()
        response = json.loads(proc.stdin.write.call_args.args[0])
        self.assertEqual(response["id"], "prompt")
        self.assertNotIn("result", response)
        self.assertEqual(response["error"]["code"], -32601)
        reply.put.assert_any_call(messages[-1])
        self.assertEqual(self.client._feedback.read("thread-1", "first"),
                         (["file:denied", "network:interactive"], []))
        self.assertNotIn("private-host", str(response) + str(self.client._feedback.rows))

    def test_auto_review_keeps_only_correct_writer_and_turn(self):
        api = self.writer()
        self.client._bind_feedback(api)
        def notify(p, state, **kw):
            data = dict(threadId=api.resumed, turnId=api.turn, action=dict(type="networkAccess"),
                        review=dict(status=state, rationale="private-review"))
            api._notice(p, dict(method="item/autoApprovalReview/completed", params={**data, **kw}))
        notify(Mock(), "denied")
        notify(api.proc, "denied", turnId="earlier")
        notify(api.proc, "denied", threadId="other")
        notify(api.proc, "approved")
        self.assertFalse(api._feedback.rows)
        for state in ("denied", "timedOut", "aborted", "denied"):
            notify(api.proc, state)
        self.assertEqual(api._feedback.read(api.resumed, api.turn)[0],
                         ["network:aborted", "network:denied", "network:timedOut"])
        self.assertNotIn("private-review", str(api._feedback.rows))

    def test_no_implicit_answer_or_secret_question_in_feedback(self):
        api = self.writer()
        self.client._bind_feedback(api)
        api._input_client = "first-client"
        for n in ("q1", "q2", "q2"):
            req = dict(method="item/tool/requestUserInput", id=n,
                       params=dict(threadId=api.resumed, turnId=api.turn, itemId=n,
                                   questions=[dict(question="Continue?", options=[dict(label="Later")])]))
            self.assertEqual(api._respond(api.proc, req), dict(id=n, result=dict(answers={})))
        _, rows = api._feedback.read(api.resumed, api.turn)
        self.assertEqual([(c, q["id"]) for c, q in rows], [("first-client", "q1"), ("first-client", "q2")])
        req["params"]["questions"].append(dict(isSecret=True, question="private-code"))
        api._respond(api.proc, req)
        self.assertEqual(api._feedback.read(api.resumed, api.turn), (["input:private"], []))
        self.assertNotIn("private-code", str(api._feedback.rows))

    def test_completed_writer_handoff_tracks_each_task_generation(self):
        original = self.writer()
        with patch.object(native, "threading", wraps=threading, Thread=Mock()):
            prior = original
            for number in range(2):
                prior.close = Mock()
                prior.read = Mock(return_value=dict(status=dict(type="idle"), turns=[
                    dict(id=prior.turn, status="completed", items=[])]))
                current = type("Updated", (type(prior),), {
                    "send": Mock(return_value=("next", "已提交"))})
                client = f"client-{number}"
                with native.task_writer(current):
                    self.assertEqual(self.client.send({}, self.chat, [], client), ("next", "已提交"))
                prior.close.assert_called_once_with()
                prior.read.assert_called_once_with(self.chat)
                current.send.assert_called_once_with({}, self.chat, [], client)
                prior = self.client.writers[self.chat["thread"]]
                self.assertIs(type(prior), current)
                prior.turn = "next"
        self.assertIsNone(native._task_connection.get())

    def test_active_writer_keeps_follow_up_and_read_failure_never_replays(self):
        api = self.writer()
        api.send = Mock(return_value=("first", "插话"))
        with native.task_writer(type("Updated", (native._Connection,), {})):
            self.assertEqual(self.client.send({}, self.chat, [], "follow"), ("first", "插话"))
            api.read.side_effect = native.Unknown("no proof")
            with self.assertRaises(native.Busy):
                self.client.send({}, self.chat, [], "retry")
        api.send.assert_called_once_with({}, self.chat, [], "follow")
        api.close.assert_not_called()
        self.assertIs(self.client.writers[self.chat["thread"]], api)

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

    def test_completed_writer_yields_before_next_send_even_on_same_version(self):
        api = self.writer()
        api.completed = api.turn
        api.send = Mock()
        receipt = ("q", "已入原队列")
        def handoff(*args):
            api.close.assert_called_once()
            self.assertNotIn(self.chat["thread"], self.client.writers)
            return receipt
        with patch.object(self.client, "_new_writer", side_effect=handoff) as send:
            self.assertEqual(self.client.send({}, self.chat, [], "next"), receipt)
            send.assert_called_once_with({}, self.chat, [], "next")
        api.send.assert_not_called()
        api.read.assert_not_called()

    def test_completed_writer_releases_before_slow_delivery_read(self):
        api = self.writer()
        api.completed = api.turn
        api.call = Mock(side_effect=AssertionError("completed writer was reused"))
        row = dict(id=api.turn, status="completed", items=[])
        def read(*args):
            api.close.assert_called_once()
            return dict(status=dict(type="notLoaded"))
        self.client.reader.read = Mock(side_effect=read)
        self.client.reader.call = Mock(return_value=dict(data=[row]))
        self.assertEqual(self.client.delivery_turns(self.chat, iter([dict(turn=api.turn)])), [row])
        api.read.assert_not_called()
        api.close.assert_called_once()

    def test_completion_unblocks_only_pinned_history_reads_and_rechecks_scope(self):
        tid = self.chat["thread"]
        for page in (True, False):
            with self.subTest(page=page):
                api = self.writer()
                api.wait["submit"] = submit = native.Queue()
                api.start = Mock()
                api.read.side_effect = lambda *args: (
                    dict(status=dict(type="active")) if page else api.call("thread/read", threadId=tid)
                )
                def write(p, request):
                    waiter = api.wait[request["id"]]
                    for turn in ("older", api.turn):
                        self.assertTrue(waiter.empty())
                        api._notice(p, dict(method="turn/completed",
                                            params=dict(threadId=tid, turn=dict(id=turn))))
                    self.assertFalse(waiter.empty())
                    self.assertTrue(submit.empty())
                api._write = Mock(side_effect=write)
                self.client.reader.read = Mock(side_effect=native.Rejected("wrong project"))
                with self.assertRaisesRegex(native.Rejected, "wrong project"):
                    if page:
                        self.client.delivery_turns(self.chat, iter([dict(turn=api.turn)]))
                    else:
                        self.client.read(self.chat)
                self.client.reader.read.assert_called_once_with(self.chat, not page)
                api.close.assert_called_once()
                self.assertNotIn(tid, self.client.writers)
                self.assertEqual(list(api.wait), ["submit"])

    def test_idle_notification_wakes_but_never_proves_completion(self):
        api = self.writer()
        tid = self.chat["thread"]
        for process, thread, status in (
            (Mock(), tid, "idle"), (api.proc, "other", "idle"),
            (api.proc, tid, "active"), (api.proc, tid, "unknown"),
        ):
            api._notice(process, dict(method="thread/status/changed",
                                      params=dict(threadId=thread, status=dict(type=status))))
        api.wake.set.assert_not_called()
        api._notice(api.proc, dict(method="thread/status/changed",
                                   params=dict(threadId=tid, status=dict(type="idle"))))
        api.wake.set.assert_called_once()
        self.assertFalse(api.confirmed(tid))
        self.watch(api, None, lambda: self.client.writers.pop(tid))
        api.close.assert_not_called()

    def test_matching_completion_wakes_only_the_watcher_read(self):
        api = self.writer()
        del api.read
        api.start = Mock()
        tid = self.chat["thread"]
        api.wait["send"] = submit = native.Queue()

        def write(p, request):
            self.assertEqual(request["method"], "thread/read")
            waiter = api.wait[request["id"]]
            for turn in ("older", "first"):
                self.assertTrue(waiter.empty())
                api._notice(p, dict(method="turn/completed",
                                    params=dict(threadId=tid, turn=dict(id=turn))))
            # No RPC response arrives. Do not block for the transport timeout.
            self.assertFalse(waiter.empty())
            self.assertTrue(submit.empty())

        api._write = Mock(side_effect=write)
        with patch.object(native.settings, "desktop", return_value=True):
            self.watch(api, None, None)
        api.start.assert_not_called()
        api.close.assert_called_once_with()
        self.assertEqual(list(api.wait), ["send"])

    def test_lost_completion_on_long_history_uses_verified_headers(self):
        api = self.writer()
        idle = dict(status=dict(type="idle"), updatedAt=61)
        api.read.side_effect = lambda c, full=True: (
            self.fail("Full history unavailable") if full else idle
        )
        header = dict(id="first", status="completed", completedAt=61,
                      itemsView="notLoaded", items=[])
        api.call = Mock(side_effect=[
            dict(itemsRevision="rev", data=[header], nextCursor="next"),
            dict(itemsRevision="rev", data=[dict(header, id="older")], nextCursor=None),
        ])
        self.watch(api, None)
        api.close.assert_called_once_with()
        self.assertEqual(len(api.read.call_args_list), 2)
        self.assertEqual(len(api.call.call_args_list), 2)
        for call, cursor in zip(api.call.call_args_list, [None, "next"]):
            self.assertEqual(call.args, ("thread/turns/list",))
            self.assertEqual(call.kwargs, dict(threadId="thread-1", itemsView="notLoaded",
                             sortDirection="desc", cursor=cursor, limit=100))

    def test_incomplete_or_conflicting_headers_cannot_release_writer(self):
        header = dict(id="first", status="completed", completedAt=61,
                      itemsView="notLoaded", items=[])
        page = dict(itemsRevision="r", data=[header], nextCursor=None)
        idle = dict(status=dict(type="idle"), updatedAt=61)
        for responses, after in (
            ([dict(page, data=[dict(header, id="older")])], idle),
            ([dict(page, data=[dict(header, status="inProgress")])], idle),
            ([dict(page, data=[dict(header, completedAt=None)])], idle),
            ([dict(page, nextCursor="a"), dict(page, itemsRevision="new")], idle),
            ([dict(page, nextCursor="a"), native.Unknown()], idle),
            ([page], dict(idle, updatedAt=62)),
            ([page], dict(idle, status=dict(type="active"))),
        ):
            with self.subTest(responses=responses, after=after):
                api = self.writer()
                replies = iter([idle, after])

                def read(c, full=True):
                    if full:
                        raise native.Unknown()
                    return next(replies)

                api.read.side_effect = read
                api.call = Mock(side_effect=responses)
                self.watch(api, None, lambda: self.client.writers.pop("thread-1"))
                api.close.assert_not_called()

    def test_old_server_and_unconfirmed_start_still_need_full_history(self):
        for pending in (True, False):
            with self.subTest(pending=pending):
                api = self.writer()
                if pending:
                    api.turn = None
                    api.pending_client = "client"
                api.call = Mock(side_effect=native.Rejected("unsupported"))
                idle = dict(status=dict(type="idle"), updatedAt=62)
                turn = dict(id="first", status="completed", completedAt=61,
                            items=[dict(type="userMessage", clientId="client")])
                api.read.side_effect = [idle, dict(idle, turns=[turn])]
                self.watch(api, None)
                self.assertEqual(api.call.call_count, int(not pending))
                api.read.assert_called_with(self.chat)
                api.close.assert_called_once_with()

    def test_probe_cannot_reconnect_after_scope_check(self):
        api = self.writer()
        api.start = Mock()

        def changed(*args):
            api.proc = Mock()
            api.proc.poll.return_value = None
            return dict(status=dict(type="idle"), updatedAt=61)

        api.read.side_effect = changed
        api._write = Mock()
        self.watch(api, None, lambda: self.client.writers.pop("thread-1"))
        api.start.assert_not_called()
        api._write.assert_not_called()
        api.close.assert_not_called()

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
        api._notice(api.proc, dict(done, params=dict(
            threadId=tid, turn=dict(id="first", status="inProgress")
        )))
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


class ChannelContinuation(Fixture):
    """Exercise the real workspace, sandbox and history checks with an offline RPC."""

    def setUp(self):
        self.enterContext(patch.object(settings, "_standalone", True))
        super().setUp()
        self.member["ready"] = True
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected launch")))
        self.target()

    def target(self, guest=False):
        self.client = native.Native(self.cwd, True, self.p) if guest else native.Native(self.root)
        if guest:
            self.c = dict(self.chat)
        else:
            path = self.root / "项目" / "班长" / "helper"
            path.mkdir(parents=True, exist_ok=True)
            self.c = dict(uid="owner", cid="owner:helper", member="helper", thread="thread",
                          cwd=str(path), project=self.client.project(path.parent, "Owner"))
        self.writer = self.client._connect()
        self.writer.close = Mock()
        self.writer.call = Mock(side_effect=self.rpc)
        self.client._connect = Mock(return_value=self.writer)
        self.client.reader.call = Mock(side_effect=AssertionError("unexpected shared reader"))
        self.client._enqueue = Mock(side_effect=AssertionError("unexpected enqueue"))
        self.step = None
        self.calls = []
        self.old = dict(
            id="thread", status={"type": "notLoaded"}, cwd=self.c["cwd"], projectId="visible",
            updatedAt=10, turns=[dict(id="previous", status="completed", completedAt=9, items=[
                dict(type="userMessage", clientId="first", content=[dict(type="text", text="Question")]),
                dict(type="agentMessage", id="answer", text="Answer"),
            ])],
        )
        self.child = dict(self.old, id="child", forkedFromId="thread")
        policy = native.thread_permissions(self.c, guest)
        self.receipt = dict(
            thread=self.child, cwd=self.c["cwd"], approvalPolicy=policy["approvalPolicy"],
            approvalsReviewer="auto_review", activePermissionProfile={"id": policy["permissions"]},
            runtimeWorkspaceRoots=[self.c["cwd"]],
            sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=[self.c["cwd"]],
                         excludeTmpdirEnvVar=True, excludeSlashTmp=True),
        )

    def rpc(self, method, **params):
        from copy import deepcopy

        tid = params["threadId"]
        self.calls.append((method, tid))
        if method == "thread/read":
            self.assertIn(tid, ("thread", "child"))
            result = dict(thread=self.old if tid == "thread" else self.child)
        elif method == "thread/queue/list":
            result = dict(data=[], nextCursor=None)
        elif method == "thread/fork":
            self.assertEqual(tid, "thread")
            self.assertTrue(params["deferGoalContinuation"])
            self.assertFalse(params["ephemeral"])
            self.assertNotIn("input", params)
            self.assertEqual(params["lastTurnId"], "previous")
            self.assertEqual(params["permissions"], self.receipt["activePermissionProfile"]["id"])
            result = self.receipt
        elif method == "thread/name/set":
            self.assertEqual(tid, "child")
            result = {}
        elif method == "turn/steer":
            self.assertIs(self.writer._history.process, self.writer.proc)
            result = dict(turnId="running", threadId=tid, clientUserMessageId=params["clientUserMessageId"])
        else:
            self.fail(method)
        result = deepcopy(result)
        if self.step:
            self.step(method, tid, result)
        return result

    def fork(self):
        return self.client.fork_idle(self.member, self.c, "fresh")

    def failed_source(self, guest=False, *, desktop=False, paged=True):
        from copy import deepcopy

        self.target(guest)
        if desktop:
            self.c["project"] = "visible"
        else:
            self.old["projectId"] = None
        self.failed = dict(id="failed", status="failed", completedAt=42, items=[
            dict(type="userMessage", clientId="original", content=[dict(type="text", text="Request")]),
        ], error=dict(codexErrorInfo="contextWindowExceeded"))
        self.expected = deepcopy(self.failed)
        self.old["turns"].append(self.failed)
        self.child.update(turns=[], forkedFromId=None, projectId=self.old["projectId"])

        def rpc(method, **params):
            if method == "thread/start":
                self.calls.append((method, None))
                self.assertEqual(params["cwd"], self.c["cwd"])
                self.assertNotIn("threadId", params)
                self.assertNotIn("input", params)
                self.assertFalse(params["ephemeral"])
                self.assertFalse(params["allowProviderModelFallback"])
                self.assertEqual(params["model"], self.member["model"])
                self.assertEqual(params["config"]["model_reasoning_effort"], self.member["effort"])
                self.assertEqual(params.get("projectId"), self.old["projectId"])
                self.assertEqual(params["permissions"], ":workspace")
                if guest:
                    self.assertIs(params["config"]["features.memories"], False)
                result = deepcopy(self.receipt)
                if self.step:
                    self.step(method, None, result)
                return result
            tid = params["threadId"]
            if method == "thread/turns/list":
                self.assertEqual(tid, "thread")
                if not paged:
                    raise native.Rejected()
                rows = list(reversed(self.old["turns"]))
                if params["itemsView"] == "notLoaded":
                    rows = [dict(t, itemsView="notLoaded", items=[]) for t in rows]
                return dict(itemsRevision="rev", data=deepcopy(rows[:params["limit"]]),
                            nextCursor="older" if params["limit"] < len(rows) else None)
            if method == "thread/read" and paged and tid == "thread":
                self.assertFalse(params["includeTurns"], "must not read previous media")
                r = self.rpc(method, **params)
                r["thread"]["turns"] = []
                return r
            if method == "thread/name/set":
                self.child["name"] = params["name"]
            if method == "thread/settings/update":
                self.assertEqual(params, dict(threadId="child", model="demo", effort="medium"))
                return {}
            return self.rpc(method, **params)

        self.writer.call = Mock(side_effect=rpc)

    def fresh(self):
        return self.client.start_fresh(self.member, self.c, "original", "failed", expected_turn=self.expected)

    def test_media_profile_counts_only_current_images_and_audio(self):
        import json
        path = self.root / "synthetic.jsonl"
        rows = []
        def record(kind, data):
            rows.append(json.dumps(dict(type=kind, payload=data)) + "\n")
        img = dict(image_url="data:image/png;base64," + "a"*400)
        audio = dict(audio_url="data:audio/wav;base64," + "x"*800000)
        record("response_item", img)
        record("compacted", {})
        record("event_msg", audio)
        record("response_item", dict(pad="z"*262080, content=[img, audio, img]))
        record("response_item", dict(type="message", role="assistant",
                                     content=[dict(type="output_text", text="final")]))
        path.write_bytes("".join(rows).encode())
        self.assertEqual(native._media_profile(path), (600600, "final"))
        self.assertEqual(path.read_bytes(), "".join(rows).encode())

    def test_retry_event_uses_only_current_writer_and_turn(self):
        w = self.writer
        w.proc = p = object()
        w.turn = w.started = "current"
        w.resumed = "thread"
        params = dict(turnId="current", threadId="thread", willRetry=True, error={"message": "private"})
        self.client.writers["thread"] = w
        for bad in (dict(turnId="old"), dict(threadId="other"), dict(willRetry=False)):
            w._notice(p, dict(method="error", params={**params, **bad}))
        w._notice(object(), dict(method="error", params=params))
        self.assertIsNone(self.client.transport(self.c, "current"))
        for _ in range(3):
            w._notice(p, dict(method="error", params=params))
        result = self.client.transport(self.c, "current")
        self.assertEqual((result["phase"], result["retries"]), ("retrying", 3))
        self.assertNotIn("private", str(result))
        w._notice(p, dict(method="item/started", params=dict(params, item=dict(type="commandExecution"))))
        self.assertEqual(self.client.transport(self.c, "current")["phase"], "running")
        self.assertIsNone(self.client.transport(self.c, "wrong"))

    def media_source(self, failed=False, mutate=None):
        self.failed_source(guest=True)
        self.c["group"] = True
        self.old["projectId"] = self.child["projectId"] = "same-project"
        self.failed["error"] = dict(codexErrorInfo="other", message=(
            "stream disconnected before completion: stream closed before response.completed"))
        self.old["turns"] = [dict(id=str(n), items=[], status="completed", completedAt=n+1)
                             for n in range(6 if failed else 14)] + [self.old["turns"][-1 if failed else 0]]
        original = self.writer.call.side_effect
        self.views = []

        def rpc(method, **kw):
            result = original(method, **kw)
            if method == "thread/turns/list":
                result["itemsRevision"] = None
                self.views.append(kw["itemsView"])
                if kw["itemsView"] == "full":
                    self.assertTrue(failed)
                    self.assertEqual(kw["limit"], 1)
                    result["data"][0]["itemsView"] = "full"
                if mutate:
                    mutate(result, len(self.views))
            return result

        self.writer.call.side_effect = rpc
        history = dict(stamp="stamp", size=int((62.59 if failed else 22.73)*1024**2))
        if failed:
            history["failedInput"] = ("original", native.key("Request"))
        return history

    def media_start(self, history, stamps=None, path="file"):
        with patch.object(native, "_history_file", return_value=(path, "stamp"), side_effect=stamps):
            return self.client.start_fresh(self.member, self.c, "new", self.old["turns"][-1]["id"],
                                           history=history)

    def test_interrupted_history_receipts(self):
        for case in ("dm", "absent", "before", "missing", "latest", "error", "change"):
            with self.subTest(case=case):
                history = self.media_source()
                self.c["group"] = False
                history["size"] = round(20.1 * 1024**2)
                turns = self.old["turns"]
                turns[4].update(status="interrupted", completedAt=None)
                history["confirmedTurns"] = [turns[-1]["id"]]
                if case == "absent": history["confirmedTurns"] = []
                if case == "before": history["confirmedTurns"] = [turns[2]["id"]]
                if case == "missing": del turns[4]["completedAt"]
                if case == "latest": turns[-1].update(status="interrupted", completedAt=None)
                if case == "error": turns[-1]["error"] = dict(message="uncertain")
                if case == "change":
                    def after(method, tid, result):
                        if method == "thread/start":
                            turns[4]["completedAt"] = 12
                    self.step = after
                if case == "dm":
                    self.assertEqual(self.media_start(history), "child")
                    self.assertEqual(self.views, ["notLoaded"] * 4)
                else:
                    with self.assertRaises((native.Busy, native.Unknown)):
                        self.media_start(history)
                self.assertEqual(self.calls.count(("thread/start", None)), int(case in ("dm", "change")))

    def test_steer_input_proof(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path = folder / "synthetic.jsonl"
        for case in ("queued", "same", "unknown", "no-target-receipt", "other", "duplicate", "absent",
                     "changed", "action", "retry", "wrong-text", "incomplete"):
            with self.subTest(case=case):
                history = self.media_source(True)
                turns = self.old["turns"]
                turns[1].update(status="interrupted", completedAt=None)
                history.update(confirmedTurns=["5"], steer=dict(target="5"))
                if case == "same": history["steer"]["target"] = "failed"
                if case == "unknown": history["steer"]["target"] = "unrelated"
                if case == "no-target-receipt": history["confirmedTurns"] = ["4"]
                if case == "action": self.failed["items"].append(dict(type="mcpToolCall"))
                if case == "retry": self.failed["willRetry"] = True
                item = dict(type="UserMessage", client_id="original",
                            content=[dict(type="text", text="changed" if case == "wrong-text" else "Request")])
                def event(turn):
                    return json.dumps(dict(type="event_msg", payload=dict(type="item_completed", item=item,
                                      turn_id=turn, thread_id="thread"))).encode() + b"\n"
                data = event("failed")
                if case == "other": data = event("5")
                if case == "duplicate": data += event("5")
                if case == "absent": data = b""
                if case == "incomplete": data = data[:-1]
                if case == "changed":
                    def after(method, tid, result):
                        if method == "thread/start":
                            path.write_bytes(data + event("5"))
                    self.step = after
                path.write_bytes(b"x" * 300000 + b"\n" + data)
                if case in ("queued", "same"):
                    self.assertEqual(self.media_start(history, path=path), "child")
                    self.assertEqual(history["steer"]["number"], 7 if case == "same" else 6)
                    self.assertEqual(self.views.count("full"), 2)
                else:
                    with self.assertRaises((native.Busy, native.Unknown)):
                        self.media_start(history, path=path)
                    if case == "action":
                        self.assertEqual(history["steer"]["issue"], "action")
                self.assertEqual(self.calls.count(("thread/start", None)), int(case in ("queued", "same", "changed")))

    def test_unversioned_single_page_handoff_pins_all_headers_and_last_input(self):
        for failed in (False, True):
            for explicit in (False, True):
                with self.subTest(failed=failed, explicit=explicit):
                    history = self.media_source(failed)
                    self.assertEqual(self.media_start(dict(history, explicit=explicit)), "child")
                    self.assertEqual(self.calls.count(("thread/start", None)), 1)
                    self.assertEqual(self.calls.count(("thread/queue/list", "thread")), 2)
                    self.assertEqual(self.views.count("notLoaded"), 4)
                    self.assertEqual(self.views.count("full"), 2 if failed else 0)
                    self.assertIsNone(self.client._writer_headers(self.writer, "thread"))

    def test_unversioned_handoff_refuses_partial_changed_or_queued_history(self):
        for case in ("cursor", "missing", "empty", "duplicate", "open", "undated", "retry", "malformed",
                     "last", "during", "earlier", "token", "stamp", "queue", "project", "access"):
            with self.subTest(case=case):
                def change(page, read):
                    rows = page["data"]
                    if case == "cursor": page["nextCursor"] = "more"
                    if case == "missing": del page["nextCursor"]
                    if case == "empty": page["itemsRevision"] = ""
                    if case == "duplicate": rows[2]["id"] = rows[1]["id"]
                    if case == "open": rows[4]["status"] = "inProgress"
                    if case == "undated": rows[5]["completedAt"] = None
                    if case == "retry": rows[0]["willRetry"] = True
                    if case == "malformed": rows[1]["items"] = [None]
                    if case == "last": rows[0]["id"] = "other"
                    if case == "during" and read == 2: rows.pop()
                    if case == "earlier" and read >= 3: rows[9]["metadata"] = {"changed": True}
                    if case == "token" and read >= 3: page["itemsRevision"] = "different"

                history = self.media_source(mutate=change)
                def after(method, tid, result):
                    if ("thread/start", None) not in self.calls or tid != "thread":
                        return
                    if case == "queue" and method == "thread/queue/list":
                        result["data"].append(dict(id="new"))
                    if method == "thread/read":
                        if case == "project": result["thread"]["projectId"] = "other"
                        if case == "access": result["thread"]["canAcceptDirectInput"] = False
                self.step = after
                stamps = [("file", "stamp"), ("file", "changed")] if case == "stamp" else None
                with self.assertRaises((native.Unknown, native.Busy)):
                    self.media_start(history, stamps)
                late = case in ("earlier", "token", "stamp", "queue", "project", "access")
                self.assertEqual(self.calls.count(("thread/start", None)), int(late))
                self.assertFalse(any(op in ("turn/start", "turn/steer", "thread/queue/add") for op, _ in self.calls))

    def test_disconnected_handoff_requires_exact_input_and_no_effects(self):
        for case in ("tool", "reply", "reasoning", "client", "digest", "unknown", "retry", "extra", "late"):
            with self.subTest(case=case):
                history = self.media_source(True)
                items = self.failed["items"]
                if case == "tool": items.append(dict(type="commandExecution"))
                if case == "reply": items.append(dict(type="agentMessage"))
                if case == "reasoning": items.append(dict(type="reasoning"))
                if case == "client": items[0]["clientId"] = "different"
                if case == "digest": items[0]["content"][0]["text"] = "changed"
                if case == "unknown": self.failed["error"]["message"] = "unknown"
                if case == "retry": self.failed["error"]["willRetry"] = True
                if case == "extra": items.append(items[0])
                if case == "late":
                    def after(method, tid, result):
                        if method == "thread/start":
                            items.append(dict(type="mcpToolCall"))
                    self.step = after
                with self.assertRaises((native.Busy, native.Unknown)):
                    self.media_start(dict(history, explicit=True))
                self.assertEqual(self.calls.count(("thread/start", None)), int(case == "late"))

    def test_explicit_summary_after_failure_rejects_retry_and_tool_effects(self):
        for case in ("safe", "retry", "automatic", "tool"):
            with self.subTest(case=case):
                self.failed_source()
                if case == "retry":
                    self.failed["error"]["willRetry"] = True
                elif case == "tool":
                    self.failed["items"].append(dict(type="commandExecution"))
                with patch.object(native, "_history_file", return_value=("path", "old")):
                    def start():
                        return self.client.start_fresh(self.member, self.c, "new", "failed",
                            history=dict(stamp="old", explicit=case != "automatic"))
                    if case == "safe":
                        self.assertEqual(start(), "child")
                    else:
                        with self.assertRaises(native.Busy):
                            start()

    def test_history_file_requires_verified_session_root_id_and_workspace(self):
        import uuid
        chat = dict(self.c, thread=str(uuid.uuid4()))
        root = self.root / "sessions"
        root.mkdir(exist_ok=True)
        path = root / ("rollout-" + chat["thread"] + ".jsonl")
        path.write_bytes(b"")
        (root / "elsewhere.jsonl").write_bytes(b"")
        (self.root / path.name).write_bytes(b"")
        meta = dict(id=chat["thread"], cwd=chat["cwd"], path=str(path))
        with patch.object(native, "_sessions", return_value=root):
            self.assertEqual(native._history_file(self.writer, chat, meta)[0], path)
            for wrong in (dict(id="foreign"), dict(cwd=str(root)), dict(path=str(root / "elsewhere.jsonl")),
                          dict(path=str(self.root / path.name))):
                with self.assertRaises((native.Rejected, ValueError)):
                    native._history_file(self.writer, chat, {**meta, **wrong})

    def test_standalone_fresh_uses_the_original_server_project(self):
        for kind in ("owner", "dm", "group"):
            for summary in (True, False):
                with self.subTest(kind=kind, summary=summary):
                    self.failed_source(guest=kind != "owner")
                    self.c["group"] = kind == "group"
                    self.old["projectId"] = self.child["projectId"] = "original-server-project"
                    self.assertNotEqual(self.c["project"], self.old["projectId"])
                    if summary:
                        self.old["turns"].pop()
                        with patch.object(native, "_history_file", return_value=("path", "stamp")):
                            tid = self.client.start_fresh(self.member, self.c, "new", "previous",
                                                          history=dict(stamp="stamp"))
                    else:
                        tid = self.fresh()
                    self.assertEqual(tid, "child")
                    self.assertEqual(self.calls.count(("thread/start", None)), 1)
                    self.assertFalse(any(method in ("thread/metadata/update", "turn/start", "thread/fork")
                                         for method, _ in self.calls))

    def test_standalone_wrong_project_receipt_never_gets_input_or_metadata(self):
        self.failed_source(guest=True)
        self.old["projectId"] = "original-server-project"
        self.child["projectId"] = "another-project"
        with self.assertRaises(native.Unknown):
            self.fresh()
        self.assertEqual(self.calls.count(("thread/start", None)), 1)
        self.assertFalse(any(method in ("thread/metadata/update", "thread/name/set",
                                        "thread/settings/update", "turn/start") for method, _ in self.calls))

    def test_light_handoff_does_not_read_media_or_cross_a_live_writer(self):
        for case in ("ok", "live", "changed", "queue", "interrupted", "wrong"):
            with self.subTest(case=case):
                self.failed_source()
                self.old["turns"].pop()
                if case == "interrupted":
                    self.old["turns"][0].update(status="interrupted", completedAt=None)
                if case == "live":
                    self.client.writers["thread"] = object()
                if case == "queue":
                    def busy(method, tid, result):
                        if method == "thread/queue/list":
                            result["data"].append(dict(id="queued"))
                    self.step = busy
                proof = [("path", "old"), ("path", "other" if case == "changed" else "old")]
                with patch.object(native, "_history_file", side_effect=proof):
                    def start():
                        return self.client.start_fresh(self.member, self.c, "new",
                                "other" if case == "wrong" else "previous", history=dict(stamp="old"))
                    if case == "ok":
                        self.assertEqual(start(), "child")
                    else:
                        with self.assertRaises((native.Unknown, native.Rejected)):
                            start()
                self.assertFalse(any(method in ("thread/resume", "thread/fork", "turn/start") for method, _ in self.calls))

    def test_fresh_after_delivery_releases_failed_writer(self):
        for confirmed in (False, True):
            for paged in (False, True):
                with self.subTest(confirmed=confirmed, paged=paged):
                    self.failed_source(paged=paged)
                    if not paged:
                        self.old["turns"][0].update(status="interrupted", completedAt=None)
                    self.old["status"] = {"type": "idle"}
                    prior = native._Connection(self.root)
                    prior.resumed = "thread"
                    prior.turn = prior.started = "failed"
                    prior.completed = "failed" if confirmed else None
                    prior.close = Mock()
                    prior.call = Mock(side_effect=self.rpc)
                    self.client.writers["thread"] = prior
                    self.client.reader.call = self.writer.call
                    turns = (self.client.delivery_turns(self.c, [dict(turn="failed")]) if paged
                             else self.client.read(self.c)["turns"])
                    self.assertEqual(turns[-1], self.failed)
                    self.assertNotIn("thread", self.client.writers)
                    prior.close.assert_called_once()
                    self.expected = dict(turns[-1], durationMs=77, itemsView="full")
                    self.assertEqual(self.fresh(), "child")
                    self.assertEqual(self.calls.count(("thread/start", None)), 1)

    def test_fresh_owner_dm_group_retain_scope_but_no_history_or_turn(self):
        for desktop in (False, True):
            for kind in ("owner", "dm", "group"):
                with self.subTest(desktop=desktop, kind=kind):
                    self.failed_source(kind != "owner", desktop=desktop, paged=kind != "dm")
                    self.c["group"] = kind == "group"
                    with patch.object(settings, "desktop", return_value=desktop), \
                         patch("native.desktop_proof", return_value="workspace:verified"), \
                         patch("native.desktop_handoff_policy", return_value=True):
                        self.assertEqual(self.fresh(), "child")
                    self.assertEqual(self.calls.count(("thread/start", None)), 1)
                    self.assertNotIn(("thread/fork", "thread"), self.calls)
                    self.assertEqual(self.child["turns"], [])
                    self.assertTrue(self.child["name"].endswith("child"))
                    self.assertEqual(self.c["thread"], "thread")
                    self.assertEqual(self.failed, self.expected)
                    self.client._enqueue.assert_not_called()
                    self.writer.close.assert_called_once()

    def test_fresh_refuses_active_unrelated_partial_or_changed_source(self):
        for case in ("writer", "unfinished", "other-client", "wrong-turn", "queued", "cursor",
                     "different-error", "other-item", "incomplete", "partial", "active", "previous",
                     "will-retry", "more-input"):
            with self.subTest(case=case):
                self.failed_source()
                if case == "writer":
                    self.client.writers["thread"] = object()
                if case == "unfinished":
                    self.failed["completedAt"] = None
                if case == "other-client":
                    self.failed["items"][0]["clientId"] = "someone-else"
                if case == "wrong-turn":
                    self.failed["id"] = "another"
                if case == "different-error":
                    self.failed["error"]["codexErrorInfo"] = "usageLimitExceeded"
                if case == "will-retry":
                    self.failed["error"]["willRetry"] = True
                if case == "more-input":
                    self.failed["items"].insert(0, dict(type="userMessage", clientId="other"))
                    self.expected = self.failed
                if case == "other-item":
                    self.failed["items"].append(dict(type="commandExecution", status="completed"))
                if case == "incomplete":
                    self.failed["status"] = "inProgress"
                if case == "partial":
                    self.failed["itemsView"] = "notLoaded"
                if case == "active":
                    self.old["status"] = dict(type="active")
                if case == "previous":
                    self.old["turns"][0]["status"] = "inProgress"

                def change(method, tid, result):
                    if method == "thread/queue/list":
                        if case == "queued":
                            result["data"] = [{"id": "queued"}]
                        if case == "cursor":
                            result["nextCursor"] = "next"
                self.step = change
                with self.assertRaises((native.Busy, native.Rejected)):
                    self.fresh()
                self.assertNotIn(("thread/start", None), self.calls)

    def test_fresh_rechecks_both_threads_and_never_retries_an_uncertain_start(self):
        for case in ("name", "project", "permission", "fork", "active-child", "lost", "same-id",
                     "child-history", "child-queue", "late-work", "source-revision", "source-queue"):
            with self.subTest(case=case):
                self.failed_source(guest=True)

                def change(method, tid, result):
                    if method == "thread/start":
                        if case == "lost":
                            raise native.Unknown()
                        if case == "same-id":
                            result["thread"]["id"] = self.c["thread"]
                        if case == "permission":
                            result["activePermissionProfile"]["id"] = "wrong"
                        if case == "fork":
                            result["thread"]["forkedFromId"] = "other"
                    if method == "thread/name/set":
                        if case == "name":
                            self.child["name"] = "wrong"
                        if case == "project":
                            self.child["projectId"] = "wrong"
                        if case == "active-child":
                            self.child["status"] = dict(type="active")
                        if case == "child-history":
                            self.child["turns"].append(self.failed)
                        if case == "late-work":
                            self.failed["items"].append(dict(type="commandExecution", status="completed"))
                        if case == "source-revision":
                            self.old["updatedAt"] += 1
                    if method == "thread/queue/list" and "name" in self.child and (
                            (tid == "thread" and case == "source-queue") or (tid == "child" and case == "child-queue")):
                        result["data"] = [dict(id="later")]
                self.step = change
                with self.assertRaises(native.Unknown):
                    self.fresh()
                self.assertEqual(self.calls.count(("thread/start", None)), 1)
                self.client._enqueue.assert_not_called()

    def test_idle_owner_group_and_dm_keep_history_and_permissions(self):
        for kind in ("owner", "group", "dm"):
            with self.subTest(kind=kind):
                self.target(guest=kind != "owner")
                self.c["group"] = kind == "group"
                self.assertEqual(self.fork(), "child")
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)
                self.assertEqual([tid for op, tid in self.calls if op == "thread/queue/list"],
                                 ["thread", "child", "thread"])
                self.assertEqual(self.c["thread"], "thread")
                self.writer.close.assert_called_once()

    def desktop_queue(self, guest=False):
        from copy import deepcopy

        self.target(guest)
        self.running = dict(id="live", status="interrupted", completedAt=None, items=[])
        self.child.update(turns=deepcopy(self.old["turns"]), status=dict(type="idle"))
        self.old["turns"].append(self.running)
        self.original = [dict(type="text", text="【飞书】photo\n附件原件 img.png", text_elements=[])]
        self.item = dict(id="queued", clientUserMessageId="fresh", input=deepcopy(self.original))
        self.page = dict(data=[self.item], nextCursor=None)
        self.after_delete = None

        def reader(method, **params):
            self.assertEqual(params["threadId"], "thread")
            self.calls.append((method, "thread"))
            if method == "thread/read":
                return dict(thread=deepcopy(self.old))
            if method == "thread/turns/list":
                return dict(data=[deepcopy(self.running)])
            if method == "thread/queue/list":
                return deepcopy(self.page)
            if method == "thread/queue/delete":
                self.assertEqual(params, dict(threadId="thread", queuedSubmissionId="queued"))
                self.page["data"] = []
                if self.after_delete:
                    return self.after_delete()
                return dict(deleted=True)
            self.fail(method)

        def writer(method, **params):
            if method in ("thread/fork", "thread/start"):
                self.calls.append((method, "thread"))
                self.assertNotIn("input", params)
                self.assertEqual(params["cwd"], self.c["cwd"])
                self.assertEqual(params["permissions"], ":workspace")
                if method == "thread/fork":
                    self.assertEqual(params["threadId"], "thread")
                    self.assertEqual(params["beforeTurnId"], "live")
                    self.assertNotIn("lastTurnId", params)
                    self.assertTrue(params["deferGoalContinuation"])
                else:
                    self.assertNotIn("threadId", params)
                    self.assertFalse(params["allowProviderModelFallback"])
                return deepcopy(self.receipt)
            if method == "thread/name/set":
                self.child["name"] = params["name"]
            return self.rpc(method, **params)

        self.client.reader.call = Mock(side_effect=reader)
        self.writer.call = Mock(side_effect=writer)

    def take(self):
        return self.client.take_queued(self.member, self.c, "queued", "fresh", self.original, "live")

    def continuation(self):
        return self.client.start_continuation(self.member, self.c, "fresh", "live")

    def test_withdraw_one_matching_item_and_copy_only_committed_history(self):
        for kind in ("owner", "group", "dm"):
            with self.subTest(kind=kind):
                self.desktop_queue(guest=kind != "owner")
                self.c["group"] = kind == "group"
                if kind == "owner":
                    self.running["status"] = "inProgress"
                    self.old["status"]["type"] = "active"
                self.assertIs(self.take(), True)
                self.assertIs(self.take(), False)
                self.assertEqual(self.continuation(), "child")
                self.assertEqual(self.calls.count(("thread/queue/delete", "thread")), 1)
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)
                self.assertEqual(self.calls.count(("thread/read", "child")), 2)
                self.assertTrue(self.child["name"].endswith("child"))
                self.assertEqual(self.c["thread"], "thread")
                self.client._enqueue.assert_not_called()

    def test_queue_withdrawal_rejects_mismatches_and_uncertain_ownership(self):
        for case in ("writer", "wrong-profile", "text", "web", "other-client", "other-id", "duplicate",
                     "cursor", "consumed", "other-turn", "ended", "changed-header", "wrong-cwd"):
            with self.subTest(case=case):
                self.desktop_queue(guest=True)
                if case == "writer":
                    self.client.writers["thread"] = Mock()
                if case == "wrong-profile":
                    self.c["verifiedProfile"] = "other"
                if case == "text":
                    self.item["input"][0]["text"] += "!"
                if case == "web":
                    self.item["input"][0]["text"] = self.original[0]["text"] = "【web】photo"
                if case == "other-client":
                    self.item["clientUserMessageId"] = "other"
                if case == "other-id":
                    self.item["id"] = "other"
                if case == "duplicate":
                    self.page["data"].append(dict(self.item, id="another"))
                if case == "cursor":
                    self.page["nextCursor"] = "more"
                if case == "consumed":
                    self.old["turns"][0]["items"][0]["clientId"] = "fresh"
                if case == "other-turn":
                    self.running["id"] = "different"
                if case == "ended":
                    self.running.update(status="completed", completedAt=20)
                if case == "changed-header":
                    self.running = dict(self.running, id="new")
                if case == "wrong-cwd":
                    self.old["cwd"] = str(self.root)
                if case in ("wrong-profile", "web", "wrong-cwd"):
                    with self.assertRaises(native.Rejected):
                        self.take()
                else:
                    self.assertIs(self.take(), False)
                self.assertNotIn(("thread/queue/delete", "thread"), self.calls)
                self.client._connect.assert_not_called()

    def test_uncertain_withdrawal_never_reports_success_or_retries(self):
        for case in ("lost", "false", "missing", "mismatch", "truthy", "queue", "consumed", "profile"):
            with self.subTest(case=case):
                self.desktop_queue(guest=True)

                def after_delete():
                    if case == "lost":
                        raise native.Unknown()
                    if case == "false":
                        return dict(deleted=False)
                    if case == "missing":
                        return {}
                    if case == "mismatch":
                        return dict(deleted=True, queuedSubmissionId="other")
                    if case == "truthy":
                        return dict(deleted=1)
                    if case == "queue":
                        self.page["data"].append(self.item)
                    if case == "consumed":
                        self.running["items"].append(dict(type="userMessage", clientId="fresh"))
                    if case == "profile":
                        self.c["verifiedProfile"] = "changed"
                    return dict(deleted=True)

                self.after_delete = after_delete
                if case == "false":
                    self.assertIs(self.take(), False)
                else:
                    with self.assertRaises(native.Unknown):
                        self.take()
                self.assertEqual(self.calls.count(("thread/queue/delete", "thread")), 1)
                self.client._connect.assert_not_called()

    def test_preceding_history_only_even_for_first_turn_or_completion_race(self):
        for finished in (False, True):
            with self.subTest(finished=finished):
                self.desktop_queue()
                self.page["data"] = []
                if finished:
                    self.running.update(status="completed", completedAt=11)
                else:
                    self.old["turns"] = [self.running]
                    self.child.update(turns=[])
                self.assertEqual(self.continuation(), "child")
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)
                self.assertNotIn(("thread/start", "thread"), self.calls)

    def test_desktop_withdrawal_rechecks_owner_policy_and_guest_proof(self):
        for guest in (False, True):
            for change in ("before", "after", "never"):
                with self.subTest(guest=guest, change=change):
                    self.desktop_queue(guest=guest)
                    self.c["project"] = "visible"
                    good = "workspace:verified" if guest else True
                    values = [None if change == "before" else good,
                              ("workspace:different" if guest else False) if change == "after" else good]
                    check = "native.desktop_proof" if guest else "native.desktop_handoff_policy"
                    with patch.object(settings, "desktop", return_value=True), patch(check, side_effect=values):
                        if guest:
                            self.c["verifiedProfile"] = settings.profile_name(self.c["cwd"])
                            self.client.profile = dict(self.p, name=self.c["verifiedProfile"])
                        if change == "after":
                            with self.assertRaises(native.Unknown):
                                self.take()
                        else:
                            self.assertIs(self.take(), change == "never")
                    self.assertEqual(self.calls.count(("thread/queue/delete", "thread")), int(change != "before"))

    def test_unconfirmed_creation_cannot_fall_back_to_another_successor(self):
        for first in (True, False):
            with self.subTest(first=first):
                self.desktop_queue()
                self.page["data"] = []
                if first:
                    self.old["turns"] = [self.running]
                self.writer.call.side_effect = native.Unknown()
                with self.assertRaises(native.Unknown):
                    self.continuation()
                self.assertEqual(self.writer.call.call_count, 1)
                self.assertEqual(self.writer.call.call_args.args, ("thread/fork",))
                self.client._enqueue.assert_not_called()

    def test_continuation_rechecks_before_and_after_creation_without_replaying(self):
        for case in ("queued", "client", "wrong-source", "parent", "same-id", "project", "profile",
                     "history", "active", "child-queue", "lost-name", "name", "source-changed"):
            with self.subTest(case=case):
                self.desktop_queue()
                if case != "queued":
                    self.page["data"] = []
                if case == "client":
                    self.running["items"].append(dict(type="userMessage", clientId="fresh"))
                if case == "wrong-source":
                    self.running["id"] = "other"
                if case == "parent":
                    self.child["forkedFromId"] = "other"
                if case == "same-id":
                    self.child["id"] = "thread"
                if case == "project":
                    self.child["projectId"] = "other"
                if case == "profile":
                    self.receipt["activePermissionProfile"]["id"] = "other"
                if case == "history":
                    self.child["turns"][0]["items"][1]["text"] += "!"
                if case == "active":
                    self.child["turns"].append(self.running)

                def change(method, tid, result):
                    if method == "thread/queue/list" and case == "child-queue":
                        result["data"] = [self.item]
                    if method == "thread/name/set":
                        if case == "lost-name":
                            raise native.Unknown()
                        if case == "name":
                            self.child["name"] = "other"
                        if case == "source-changed":
                            self.running["items"].append(dict(type="userMessage", clientId="fresh"))

                self.step = change
                before = case in ("queued", "client", "wrong-source")
                with self.assertRaises(native.Busy if before else native.Unknown):
                    self.continuation()
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 0 if before else 1)
                self.assertNotIn(("thread/start", "thread"), self.calls)
                self.client._enqueue.assert_not_called()

    def test_committed_turn_supersedes_undated_interruptions_for_idle_fork(self):
        for status in ("completed", "failed", "interrupted"):
            with self.subTest(status=status):
                self.target()
                self.old["turns"][0]["status"] = status
                self.old["turns"][:0] = [
                    dict(id="old", status="interrupted", items=[]),
                    dict(id="later", status="interrupted", completedAt=None, items=[]),
                ]
                self.assertEqual(self.fork(), "child")
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)

    def test_superseded_interruptions_still_detect_delivered_input(self):
        data = [dict(type="text", text="【飞书】hello")]
        item = dict(id="q", clientUserMessageId="fresh", input=data)
        args = self.member, self.c, "q", "fresh", data
        self.client.reader.rows = Mock(return_value=[item])
        self.client.reader.read = Mock(return_value=self.old)
        self.writer.resume = Mock()
        message = dict(type="userMessage", clientId="fresh", content=data)
        self.old["turns"].insert(0, dict(id="old", status="interrupted", completedAt=None, items=[message]))
        with patch("native.threading.Thread"):
            self.client.resume_queued(*args)
            self.client._connect.assert_not_called()
            with self.assertRaises(native.Unknown):
                self.fork()
            self.assertNotIn(("thread/fork", "thread"), self.calls)
            message["clientId"] = "other"
            self.client.resume_queued(*args)
            self.client.resume_queued(*args)
        self.writer.resume.assert_called_once_with(self.member, self.c)
        self.client._enqueue.assert_not_called()

    def test_unconfirmed_history_blocks_both_idle_recovery_paths(self):
        for index, changes in (
            (0, dict(status="inProgress")), (0, dict(status="unknown")),
            (0, dict(status="completed")), (0, dict(status="failed")),
            (0, dict(id="previous")), (0, dict(completedAt=0)),
            (-1, dict(status="interrupted", completedAt=None)),
            (-1, dict(status="completed", completedAt=None)),
            (-1, dict(status="failed", completedAt=None)),
            (-1, dict(status="inProgress")), (-1, dict(status="unknown")),
        ):
            with self.subTest(index=index, changes=changes):
                self.target()
                self.old["turns"].insert(0, dict(id="old", status="interrupted", items=[]))
                self.old["turns"][index].update(changes)
                data = [dict(type="text", text="【飞书】hello")]
                item = dict(id="q", clientUserMessageId="fresh", input=data)
                self.client.reader.rows = Mock(return_value=[item])
                self.client.reader.read = Mock(return_value=self.old)
                self.client.resume_queued(self.member, self.c, "q", "fresh", data)
                self.client._connect.assert_not_called()
                with self.assertRaises(native.Busy):
                    self.fork()
                self.assertNotIn(("thread/fork", "thread"), self.calls)

    def test_busy_history_incomplete_projection_and_existing_queue_never_fork(self):
        for case in ("active", "interrupted", "queued", "cursor", "duplicate", "wrong-cwd"):
            with self.subTest(case=case):
                self.target()
                if case == "active":
                    self.old["status"] = dict(type="active")
                elif case == "interrupted":
                    self.old["turns"][0].update(status="interrupted", completedAt=None, error=None)
                elif case == "duplicate":
                    self.old["turns"][0]["items"][0]["clientId"] = "fresh"
                elif case == "wrong-cwd":
                    self.old["cwd"] = str(self.cwd)
                else:
                    def queue(op, tid, result):
                        if op == "thread/queue/list":
                            result.update(dict(data=[{"id": "q"}]) if case == "queued" else dict(nextCursor="more"))
                    self.step = queue
                with self.assertRaises(native.Unknown if case == "duplicate" else native.Rejected):
                    self.fork()
                self.assertNotIn(("thread/fork", "thread"), self.calls)

    def test_unverified_fork_or_changed_history_does_not_return_a_target(self):
        for case in ("same-id", "parent", "cwd", "profile", "project", "user", "answer", "source", "updated"):
            with self.subTest(case=case):
                self.target()

                def change(op, tid, result):
                    if op == "thread/fork":
                        if case == "same-id":
                            result["thread"]["id"] = "thread"
                        if case == "parent":
                            result["thread"]["forkedFromId"] = "other"
                        if case == "cwd":
                            result["thread"]["cwd"] = str(self.cwd)
                        if case == "profile":
                            result["activePermissionProfile"]["id"] = ":danger-full-access"
                    if op != "thread/read":
                        return
                    row = result["thread"]
                    if tid == "child":
                        if case == "project":
                            row["projectId"] = "other"
                        if case == "user":
                            row["turns"][0]["items"][0]["content"][0]["text"] = "Changed"
                        if case == "answer":
                            row["turns"][0]["items"][1]["text"] = "Changed"
                    elif self.calls.count((op, tid)) == 2:
                        if case == "source":
                            row["turns"][0]["id"] = "different"
                        if case == "updated":
                            row["updatedAt"] += 1

                self.step = change
                with self.assertRaises(native.Rejected):
                    self.fork()
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)
                self.writer.close.assert_called_once()

    def test_busy_after_fork_never_becomes_a_retryable_conflict(self):
        for operation in ("thread/fork", "thread/queue/list", "thread/name/set", "thread/read"):
            with self.subTest(operation=operation):
                self.target()

                def busy(op, tid, result):
                    if (op == operation and ("thread/fork", "thread") in self.calls
                            and (op != "thread/read" or tid == "thread")):
                        raise native.Busy()

                self.step = busy
                with self.assertRaises(native.Rejected) as caught:
                    self.fork()
                self.assertNotIsInstance(caught.exception, native.Busy)
                self.assertEqual(self.calls.count(("thread/fork", "thread")), 1)

    def active(self):
        self.writer.proc = Mock()
        self.writer.proc.poll.return_value = None
        self.writer.resumed = "thread"
        self.writer.turn = "running"
        self.client.writers["thread"] = self.writer
        self.old["status"] = dict(type="active")
        self.payload = [dict(type="text", text="【Codex补充】Add detail", text_elements=[])]

    def steer(self, turn="running"):
        return self.client.steer_channel(self.member, self.c, self.payload, "fresh", turn)

    def test_only_current_owner_turn_can_accept_the_note_once(self):
        self.active()
        with self.assertRaises(native.Busy):
            self.steer("earlier")
        with self.assertRaises(native.Rejected):
            self.client.steer_channel(self.member, self.c, [dict(type="text", text="other")], "fresh", "running")
        self.assertEqual(self.steer(), ("running", "插话"))
        self.writer.call.assert_called_with("turn/steer", threadId="thread", expectedTurnId="running",
                                            clientUserMessageId="fresh", input=self.payload)
        with self.assertRaises(native.Unknown):
            self.steer()
        self.assertEqual(self.calls.count(("turn/steer", "thread")), 1)
        self.client._connect.assert_not_called()

    def test_dm_and_group_steer_only_their_original_running_writer(self):
        for group in (False, True):
            with self.subTest(group=group):
                self.target(guest=True)
                self.c["group"] = group
                self.active()
                for change in (dict(verifiedProfile="other"), dict(cwd=str(self.root)),
                               dict(cid="owner:helper"), dict(uid="owner")):
                    with self.assertRaises(native.Rejected):
                        self.client.steer_channel(self.member, dict(self.c, **change),
                                                  self.payload, "fresh", "running")
                self.writer.call.assert_not_called()
                self.assertEqual(self.steer(), ("running", "插话"))
                with self.assertRaises(native.Unknown):
                    self.steer()
                self.assertEqual(self.calls.count(("turn/steer", "thread")), 1)
                self.client._connect.assert_not_called()

    def test_steer_refuses_closed_wrong_or_expired_writer(self):
        for case in ("closed", "resumed", "completed", "idle", "during-read", "help"):
            with self.subTest(case=case):
                self.target()
                self.active()
                if case == "closed":
                    self.writer.proc.poll.return_value = 1
                elif case == "resumed":
                    self.writer.resumed = "other"
                elif case == "completed":
                    self.writer.completed = "running"
                elif case == "idle":
                    self.old["status"]["type"] = "idle"
                elif case == "during-read":
                    self.step = lambda *_: setattr(self.writer, "turn", "later")
                elif case == "help":
                    self.writer.collaboration = (self.writer.proc, "other", "running")
                with self.assertRaises(native.Rejected):
                    self.steer()
                self.assertNotIn(("turn/steer", "thread"), self.calls)
                self.client._connect.assert_not_called()

    def test_guest_queue_recovery_only_resumes_its_own_feishu_item(self):
        for group in (False, True):
            with self.subTest(group=group):
                self.target(guest=True)
                self.c["group"] = group
                data = [dict(type="text", text="【飞书】note", text_elements=[])]
                item = dict(id="id", clientUserMessageId="client", input=data)
                args = self.member, self.c, "id", "client"
                reader = self.client.reader
                reader.read = Mock(return_value=self.old)
                reader.rows = Mock(return_value=[item])
                self.writer.resume = Mock()
                with self.assertRaises(native.Rejected):
                    self.client.resume_queued(*args, [dict(type="text", text="【web】note")])
                self.client.resume_queued(*args, [dict(type="text", text="【飞书】other")])
                self.writer.resume.assert_not_called()
                with patch("native.threading.Thread"):
                    self.client.resume_queued(*args, data)
                    self.client.resume_queued(*args, data)
                self.writer.resume.assert_called_once_with(self.member, self.c)
                self.writer.call.assert_not_called()
                self.client._enqueue.assert_not_called()

    def test_queue_feedback_waits_for_verified_resume(self):
        for accepted in (False, True):
            self.target()
            data = [dict(type="text", text="【web】hello", text_elements=[])]
            self.client.reader.rows = Mock(return_value=[dict(id="job", clientUserMessageId="next", input=data)])
            self.client.reader.read = Mock(return_value=self.old)
            self.writer.proc = Mock()
            def resume(m, c):
                self.writer._respond(self.writer.proc, dict(id=12, method="item/fileChange/requestApproval",
                                                           params=dict(threadId=c["thread"], turnId="new")))
                self.assertFalse(self.client._feedback.rows)
                if not accepted:
                    raise native.Rejected()
                self.writer.resumed = c["thread"]
            self.writer.resume = resume
            args = self.member, self.c, "job", "next", data
            with patch("native.threading.Thread"):
                if accepted:
                    self.client.resume_queued(*args)
                    self.assertEqual(self.client._feedback.read(self.c["thread"], "new")[0], ["file:interactive"])
                else:
                    with self.assertRaises(native.Rejected):
                        self.client.resume_queued(*args)
                    self.assertFalse(self.client._feedback.rows)

    def test_queue_recovery_only_resumes_one_exact_item(self):
        data = [dict(type="text", text="【web】hello", text_elements=[])]
        item = dict(id="id", clientUserMessageId="client", input=data)
        args = self.member, self.c, "id", "client", data
        reader = self.client.reader
        reader.read = Mock(return_value=self.old)
        reader.rows = Mock()
        self.writer.resume = Mock()
        for items in ([], [item, item], [dict(item, id="wrong")], [dict(item, input=[])],
                      [dict(item, clientUserMessageId="another")]):
            reader.rows.return_value = items
            self.client.resume_queued(*args)
        reader.rows.return_value = [item]
        self.old["turns"][0].update(status="interrupted", completedAt=None)
        self.client.resume_queued(*args)
        self.client._connect.assert_not_called()
        self.old["turns"][0].update(status="completed", completedAt=8)
        self.writer.resume.side_effect = native.OtherWriter("thread/resume")
        with self.assertRaises(native.OtherWriter):
            self.client.resume_queued(*args)
        self.assertFalse(self.client.writers)
        self.writer.resume.side_effect = None
        with patch("native.threading.Thread") as watcher:
            self.client.resume_queued(*args)
            self.client.resume_queued(*args)
        watcher.return_value.start.assert_called_once()
        self.assertEqual(self.writer.pending_client, "client")
        self.assertEqual(self.writer.resume.call_count, 2)
        self.writer.call.assert_not_called()
        self.client._enqueue.assert_not_called()

    def test_steer_receipt_mismatch_is_never_replayed(self):
        for field in ("turnId", "threadId", "clientUserMessageId"):
            with self.subTest(field=field):
                self.target()
                self.active()

                def mismatch(op, tid, result):
                    if op == "turn/steer":
                        result[field] = "other"

                self.step = mismatch
                for _ in range(2):
                    with self.assertRaises(native.Unknown):
                        self.steer()
                self.assertEqual(self.calls.count(("turn/steer", "thread")), 1)


if __name__ == "__main__":
    unittest.main()
