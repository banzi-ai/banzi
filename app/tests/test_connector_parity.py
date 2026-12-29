"""Exercise verified chats on a clean install, with and without a local registry."""

import hashlib
import importlib.util
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import extensions
import isolation
import messages
import native
import settings
import space_guard
import space_service
import team
import update_source


class ConnectorParity(unittest.TestCase):
    def test_room_grants_cannot_reuse_an_owner_or_another_binding(self):
        mid = "a" * 32
        uid = team.group_uid(mid, "one", "oc_room")
        c = dict(group=True, member=mid, uid=uid, cid=uid + ":" + mid, thread="original")
        room = dict(group=True, binding="one", member=mid, room="oc_room")
        state = dict(chats={c["cid"]: c}, people={uid: room}, apps={mid: {"version": "one"}}, revoked=[])
        self.assertEqual(team.recipient_id(state, c), uid)
        self.assertIsNone(team.recipient_id(state, dict(c, member="b" * 32)))
        self.assertIsNone(team.recipient_id(state, dict(c, group=False)))
        origin = dict(group=True, groupProof="e" * 64, at=100, chat="oc_room",
                      version="one", person=uid, message="om_post", **{"from": "ou_sender"})
        job = dict(id="request", cid=c["cid"], thread=c["thread"], via="飞书", origin=origin, status="排队")
        store = {"group-turn:" + c["cid"]: "request", "request": job}
        with self.assertRaises(native.Rejected):
            team.sender_context(store, state, c)
        job["status"] = "已提交"
        self.assertEqual(team.sender_context(store, state, c), team.group_fields(origin))
        state["apps"][mid]["version"] = "two"
        self.assertIsNone(team.recipient_id(state, c))
        with self.assertRaises(native.Rejected):
            team.sender_context(store, state, c)

    def test_release_and_updater_do_not_load_retired_tools(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "release.py"
        spec = importlib.util.spec_from_file_location("build", script)
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        names = {"ego_recovery.py", "ego_recovery.mjs", "installed_skills.py"}
        for name in ("browser_tool.py", "scoped_browser.py", "guest_browser.mjs",
                     "shared_read.py", "metric_tool.py", "skill_api.py", "skill_api_tool.py", "skill_clients.py"):
            self.assertFalse((script.parents[1] / "app" / name).exists())
            self.assertNotIn(name, update_source._REQUIRED)
            self.assertNotIn(name, release.APP_FILES)
        self.assertTrue(names <= set(release.APP_FILES))
        self.assertTrue(names <= update_source._REQUIRED)
        self.assertTrue({f + ".py" for f in extensions._BUNDLED} <= names)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        payload = {name: b"sample" for name in release.APP_FILES}
        for name, data in payload.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        (root / "installed_skills.sha256").write_bytes(b"local")
        release.check_install(root, payload)
        with self.assertRaises(ValueError):
            release.check_install(
                root, dict(payload, **{"installed_skills.py": b"other"})
            )
        (root / "unshipped.py").touch()
        with self.assertRaises(ValueError):
            release.check_install(root, payload)

    def _clean_install(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, root = tmp / "home", tmp / "state"
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(settings, "desktop", return_value=False))
        self.enterContext(patch.object(settings, "data_root", return_value=root))
        self.enterContext(
            patch.dict(
                os.environ, BANZI_ALLOW_GUESTS="1", BANZI_DISCOVER_DESKTOP_SKILLS="0"
            )
        )
        self.enterContext(patch("provider_config._local", None))
        t = team.Team(root, codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(t.s.db.close)
        (root / ".codex-community").mkdir()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(root / ".codex-community")))
        return t, home

    def _local_skill(self):
        t, home = self._clean_install()
        slug = "fixture"
        skill = home / ".codex" / "skills" / slug / "SKILL.md"
        api = skill.parent / ".local-api"
        api.mkdir(parents=True)
        skill.write_text(
            "---\nname: fixture\ndescription: Test\n---\n", encoding="utf8"
        )
        site = "https://reports.example.org"
        # Registry and website files must not be needed to bind a local Skill.
        self.enterContext(patch.dict(os.environ, BANZI_DISCOVER_DESKTOP_SKILLS="1"))
        (api / "shared_read.py").write_text("raise AssertionError('legacy code loaded')", encoding="utf8")
        return t, skill, site

    def _receive_fixture(self, *, imported=False):
        from bridge import Bridge

        t, home = self._clean_install()
        self.enterContext(patch.object(native.Native, "create", side_effect=["direct", "room"]))
        for method in ("send", "send_channel"):
            self.enterContext(patch.object(native.Native, method, return_value=("turn", "已提交")))
        binding = dict(version="one", principal="on_owner",
                       app=dict(client_id="cli_sample", user_info=dict(open_id="ou_owner")))
        mid = "1" * 32
        state = t.get()
        state["members"][mid] = dict(
            id=mid, name="Example", ready=True, kind="牛", role="Test", duty="Test",
            personal="member-" + mid, business={}, model="sample", effort="medium",
            space=0, spaceName="Banzi · Example · abcdef123456",
        )
        state["apps"][mid] = binding
        if imported:
            for slug, folder in (("external", "imported-skills"),
                                 ("referred", "imported-skills/.referrals/" + mid)):
                skill = t.root / folder / slug / "SKILL.md"
                skill.parent.mkdir(parents=True)
                skill.write_text(f"---\nname: {slug}\ndescription: Sample\n---\n", encoding="utf8")
                state["members"][mid]["business"][slug] = str(skill)
        t.save(state)
        d = messages.Dispatcher(t)
        d.check = Mock(return_value=True)
        bridge = Bridge(t, d, pipe=Mock)
        pipe = bridge.pipes[mid] = Mock()

        def receive(number, *, room=False, ok=True):
            event = dict(type="in", union="on_sample", files=[], text="Hello",
                         chat="oc_room" if room else "oc_direct", at=100 + number,
                         message=f"om_post{number}", **{"from": "ou_sample"})
            if room:
                event.update(group=True, groupProof="a" * 64)
            pipe.call.return_value = {"ok": ok, "direct": not room, "group": room}
            bridge.receive(mid, binding, event)
            return next((c for c in t.get()["chats"].values() if bool(c.get("group")) == room), None)

        return t, home, bridge, receive

    def test_clean_install_dm_and_room_use_native_ego_in_separate_spaces(self):

        t, home, bridge, receive = self._receive_fixture()
        home.mkdir(exist_ok=True)
        self.enterContext(patch("provider_config._local", (t.root / ".codex-community", home)))
        dm, room = receive(1), receive(2, room=True)
        self.assertNotEqual(dm["verifiedProfile"], room["verifiedProfile"])
        for chat in (dm, room):
            profile = chat["verifiedProfile"]
            tools = t.client(chat).profile.get("desktopTools", {})
            self.assertEqual(tools, {})
            member = t.get()["members"][chat["member"]]
            start = t.client(chat)._connect().config(member, chat)
            self.assertNotIn("mcp_servers", start["config"])
            for field, value in native.thread_permissions(chat, False).items():
                self.assertEqual(start[field], value)
            path = Path(chat["cwd"]) / ".codex" / "config.toml"
            config = tomllib.loads(path.read_text(encoding="utf8"))
            self.assertNotIn("mcp_servers", config)
            self.assertNotIn("permissions", config)
            self.assertEqual(config["default_permissions"], ":workspace")
            self.assertIsNone(t.s.get("readgrant:" + profile))
            self.assertIsNone(t.s.get("webgrant:" + profile))
            guide = (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")
            self.assertIn("ego-browser nodejs", guide)
            self.assertIn(space_guard.conversation_space(member, chat["uid"]), guide)
            self.assertNotIn(member["spaceName"], guide)
            self.assertIn(team.SKILL_HELP[0 if settings.language() == "zh" else 1], guide)
            self.assertNotIn("banziread", guide)
            self.assertNotIn("banziapi", guide)
        state = t.get()
        state["revoked"].append(dm["cid"])
        t.save(state)
        self.assertFalse(extensions.sync_local_guest(t, dm))
        self.assertFalse((Path(dm["cwd"]) / ".codex" / "config.toml").exists())
        self.assertTrue((Path(room["cwd"]) / ".codex" / "config.toml").exists())

    def test_duplicate_space_does_not_issue_browser_grants_or_lose_mentions(self):
        t, _, bridge, receive = self._receive_fixture()
        room = receive(1, room=True)
        slot = "webgrant:" + room["verifiedProfile"]
        self.assertIsNone(t.s.get(slot))
        client = t.client(room)
        state = t.get()
        other = "2" * 32
        state["members"][other] = dict(state["members"][room["member"]], id=other, name="Other")
        t.save(state)
        self.assertEqual(receive(2, room=True)["thread"], room["thread"])
        self.assertIsNone(t.s.get(slot))
        self.assertFalse(client.profile.get("desktopTools", {}))
        self.assertEqual(len(bridge.d.batch(room["cid"])), 2)
        state = t.get()
        state["members"].pop(other)
        t.save(state)
        self.assertEqual(receive(3, room=True)["thread"], room["thread"])
        self.assertIsNone(t.s.get(slot))
        self.assertEqual(client.profile.get("desktopTools", {}), {})

    def test_existing_room_upgrades_without_trusting_imported_files_or_a_broken_registry(self):
        t, home, _, receive = self._receive_fixture(imported=True)
        room = receive(1, room=True)
        cached = t.client(room)
        self.assertEqual(cached.profile.get("desktopTools", {}), {})
        profile = room["verifiedProfile"]
        self.assertIsNone(t.s.get("webgrant:" + profile))
        self.assertIsNone(receive(2, ok=False))
        pin = t.s.root / "installed_skills.sha256"
        manifest = home / ".codex/banzi-local/registry.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(b"malformed")
        pin.write_text(hashlib.sha256(manifest.read_bytes()).hexdigest(), encoding="ascii")
        self.assertEqual(receive(3, room=True)["thread"], room["thread"])
        self.assertEqual(cached.profile.get("desktopTools", {}), {})
        self.assertIsNone(t.s.get("webgrant:" + profile))
        self.assertFalse(t.s.get("readgrant:" + profile))
        self.assertEqual(receive(4, room=True)["thread"], room["thread"])
        self.assertIsNone(t.s.get("webgrant:" + profile))

    def test_local_skill_first_dm_uses_direct_skill_without_mcp_overrides(self):
        t, skill, site = self._local_skill()
        root, slug, api = t.root, skill.parent.name, skill.parent / ".local-api"
        (t.s.root / "banzi-pages.json").write_text(
            json.dumps(
                {slug: {"weekly": {"url": site + "/team", "selector": "#orders"}}}
            ),
            encoding="utf8",
        )
        uid, mid = "9" * 64, "1" * 32
        cid = uid + ":" + mid
        cwd = root / "项目" / uid / mid
        cwd.mkdir(parents=True)
        m = dict(
            id=mid,
            ready=True,
            business={slug: str(skill)},
            space=0,
            spaceName="Banzi · Sample · aabbccddeeff",
            effort="medium",
            model="sample",
        )
        p = isolation.profile(cwd, [skill.parent])
        c = dict(
            uid=uid,
            member=mid,
            cid=cid,
            cwd=str(cwd),
            thread="sample",
            verifiedProfile=p["name"],
            project="local-" + native.key(str(cwd.parent)),
        )
        state = t.get()
        state.update(
            members={mid: m},
            chats={cid: c},
            apps={mid: {"version": "one"}},
            people={uid: {mid: "sender"}},
        )
        t.save(state)
        t.s.put("isolate:" + cid, dict(p, desktopTools={"untrusted": {}}))
        client = t.client(c)
        self.assertEqual(client.profile.get("desktopTools", {}), {})
        t.guide = Mock()
        with patch("guest_config.install") as installer:
            extensions.sync_access(t, c)
            installer.assert_not_called()
        self.assertEqual(client.profile.get("desktopTools", {}), {})
        writer = client._connect()
        with (
            patch("native.subprocess.Popen") as process,
            patch("native.threading.Thread"),
            patch("native.codex_executable", return_value="codex"),
            patch.object(writer, "call"),
        ):
            writer.start()
        argv = process.call_args.args[0]
        config = tomllib.loads(
            "\n".join(argv[i + 1] for i, s in enumerate(argv) if s == "-c")
        )
        self.assertNotIn("permissions", config)
        self.assertNotIn(str(api), str(argv))
        self.assertNotIn("mcp_servers", config)
        self.assertNotIn("mcp_servers", writer.config(m, c)["config"])
        self.assertIsNone(t.s.get("readgrant:" + p["name"]))
        self.assertIsNone(t.s.get("webgrant:" + p["name"]))
        self.assertNotIn(site, str(argv))
        state["revoked"].append(cid)
        t.save(state)

    def test_dm_help_without_target_identity_only_reads_for_the_live_source(self):

        t, skill, _ = self._local_skill()
        t.guide = Mock()
        self.enterContext(patch("extensions.sync_local_guest"))
        create = self.enterContext(
            patch.object(native.Native, "create", side_effect=["source", "base", "child"])
        )

        def read_child(c, full):
            return dict(id=c["thread"], name=create.call_args.args[0]["name"], turns=[])

        self.enterContext(patch.object(native.Native, "read", side_effect=read_child))
        for method in ("send", "send_channel"):
            self.enterContext(patch.object(native.Native, method, return_value=("first", "已提交")))
        send = self.enterContext(
            patch.object(native.Native, "send_collaboration", return_value=("second", "已提交"))
        )
        uid, start, helper = "9" * 64, "1" * 32, "2" * 32
        state = t.get()
        state["people"][uid] = {start: "ou_sender"}
        for mid, name, version in ((start, "First", "one"), (helper, "Second", "two")):
            state["members"][mid] = dict(
                id=mid, name=name, ready=True, model="sample", effort="medium",
                space=int(mid[0]), spaceName="Banzi · " + name + " · " + mid[:12],
                business={skill.parent.name: str(skill)} if mid == helper else {},
            )
            state["apps"][mid] = dict(version=version, principal="test", app={"name": name})
        t.save(state)
        source = t.chat(state, state["members"][start], uid)
        extensions.sync_access(t, source)
        d = messages.Dispatcher(t)
        d.check = Mock(return_value=True)
        fields = {"from": "ou_sender", "chat": "oc_dm", "message": "om_post", "at": 101}
        origin = dict(version="one", person=uid, **fields)
        d.accept(source, "om_post", "Private request", via="飞书", origin=origin)
        # The verified DM receiver stores this evidence only under the original app.
        t.s.put("direct:" + source["cid"], dict(origin, thread=source["thread"]))
        d.pump(source["cid"])
        [parent] = d.batch(source["cid"])
        self.assertEqual(parent["status"], "已提交")
        self.assertEqual(team.sender_context(t.s, t.get(), source), fields)
        tag = "test_dm_help_001"
        request = dict(scope=d.help.scope(source), to="Second", task="Read the report")
        rid = "msg:" + native.key(d.help.VIA, request["scope"], tag)
        d.help.prepare(d.help.accept(source, request, rid, tag))
        dest = t.get()["chats"][uid + ":" + helper]
        d.pump(dest["cid"])
        job = t.s.get(rid)
        self.assertEqual((job["status"], job["thread"]), ("已提交", "child"))
        send.assert_called_once()
        self.assertNotIn("Private request", str(send.call_args))
        self.assertNotIn("ou_sender", str(send.call_args))
        self.assertEqual(t.get()["people"][uid], {start: "ou_sender"})
        self.assertIsNone(team.recipient_id(t.get(), dest))
        self.assertIsNone(t.s.get("direct:" + dest["cid"]))
        self.assertEqual(t.client(dest).profile.get("desktopTools", {}), {})
        profile = dest["verifiedProfile"]
        self.assertIsNone(t.s.get("webgrant:" + profile))
        self.assertIsNone(t.s.get("readgrant:" + profile))
        self.assertNotIn("mcp_servers", t.client(dest)._connect().config(state["members"][helper], dest)["config"])

    def _prepare_group_help(self, t, skill=None):
        # Exercise the real store, workspace profiles, dispatcher and tool registry.
        # Replace Codex transport, filesystem sandbox probes and Feishu RPCs.
        t.guide = Mock()
        self.enterContext(patch("extensions.sync_local_guest"))
        create = self.enterContext(
            patch.object(native.Native, "create", side_effect=["source", "base", "child"])
        )

        def read_child(c, full):
            return dict(id=c["thread"], name=create.call_args.args[0]["name"], turns=[])

        self.enterContext(patch.object(native.Native, "read", side_effect=read_child))
        for method in ("send", "send_channel"):
            self.enterContext(patch.object(native.Native, method, return_value=("first", "已提交")))
        send = self.enterContext(
            patch.object(native.Native, "send_collaboration", return_value=("second", "已提交"))
        )
        start, helper = "1" * 32, "2" * 32
        uid = team.group_uid(start, "one", "oc_room")
        state = t.get()
        state["people"][uid] = dict(group=True, binding="one", member=start, room="oc_room")
        for mid, name, version in ((start, "First", "one"), (helper, "Second", "two")):
            state["members"][mid] = dict(
                id=mid, name=name, ready=True, model="sample", effort="medium",
                space=int(mid[0]), spaceName="Banzi · " + name + " · " + mid[:12],
                business={skill.parent.name: str(skill)} if skill and mid == helper else {},
            )
            state["apps"][mid] = dict(version=version, principal="test", app={"name": name})
        t.save(state)
        source = t.chat(state, state["members"][start], uid)
        extensions.sync_access(t, source)
        d = messages.Dispatcher(t)
        d.check = Mock(return_value=True)
        origin = dict(group=True, groupProof="e" * 64, at=101, chat="oc_room",
                      version="one", person=uid, message="om_post", speaker="User",
                      **{"from": "ou_sender"})
        d.accept(source, "om_post", "Sample private context", via="飞书", origin=origin)
        d.pump(source["cid"])
        [parent] = d.batch(source["cid"])
        self.assertEqual(parent["status"], "已提交")
        self.assertEqual(team.sender_context(t.s, t.get(), source), team.group_fields(origin))
        tag = "test_help_001"
        request = dict(scope=d.help.scope(source), to="Second", task="Read the report")
        rid = "msg:" + native.key(d.help.VIA, request["scope"], tag)
        with self.assertRaises(native.Rejected):
            d.help.accept(source, request, rid, tag, written=parent["requestStartNs"] - 1)
        self.assertIsNone(t.s.get(rid))
        pending = d.help.accept(source, request, rid, tag, written=parent["requestStartNs"] + 1)
        d.help.prepare(pending)
        dest = t.get()["chats"][uid + ":" + helper]
        with self.assertRaises(native.Rejected):
            team.connector_context(t.s, t.get(), dest)
        d.pump(dest["cid"])
        job = t.s.get(rid)
        self.assertEqual((job["status"], job["thread"]), ("已提交", "child"))
        send.assert_called_once()
        self.assertNotIn("Sample private context", str(send.call_args))
        self.assertNotIn("ou_sender", str(send.call_args))
        self.assertEqual(team.connector_member(t.get(), dest), start)
        self.assertEqual(team.connector_recipient(t.get(), source), uid)
        self.assertTrue(team.connector_recipient(t.get(), dest))
        self.assertNotEqual(team.connector_recipient(t.get(), dest), uid)
        self.assertIsNone(team.recipient_id(t.get(), dest))
        with self.assertRaises(native.Rejected):
            team.sender_context(t.s, t.get(), dest)
        return source, dest, parent, job, origin, start, helper

    def test_group_help_does_not_register_a_browser(self):
        t, _ = self._clean_install()
        source, dest, parent, job, origin, start, _ = self._prepare_group_help(t)
        self.assertEqual(t.client(dest).profile.get("desktopTools", {}), {})
        member = t.get()["members"][dest["member"]]
        room_space = space_guard.conversation_space(member, dest["uid"])
        self.assertNotEqual(room_space, member["spaceName"])
        self.assertNotEqual(room_space, space_guard.conversation_space(
            t.get()["members"][source["member"]], source["uid"]))
        profile = dest["verifiedProfile"]
        self.assertIsNone(t.s.get("webgrant:" + profile))
        self.assertIsNone(t.s.get("readgrant:" + profile))
        self.assertNotIn("mcp_servers", t.client(dest)._connect().config(member, dest)["config"])

    def test_group_help_space_requires_exact_child_and_live_parent(self):
        t, _ = self._clean_install()
        source, dest, parent, job, *_ = self._prepare_group_help(t)
        scope = messages.Collaboration.space_scope(job)
        self.assertIn(scope, job["submittedText"])
        folder = Path(dest["cwd"]) / ".banzi-help"
        folder.mkdir(exist_ok=True)
        path = folder / "space-request-sample_012345.json"
        path.write_text(json.dumps(dict(scope=scope, id="sample_012345")), encoding="utf8")
        inbox = space_service.Inbox(t, SimpleNamespace(is_set=lambda: False))
        stamp = space_service._stamp(path)
        args = (dest["cid"], path, stamp, scope)
        self.assertEqual(inbox._verify(*args)[:2], (dest["member"], dest["uid"]))
        t.s.put("group-assist:" + dest["cid"], {job["id"]: "wrong"})
        with self.assertRaises(RuntimeError):
            inbox._verify(*args)
        t.s.put("group-assist:" + dest["cid"], {job["id"]: parent["id"]})
        t.s.put(team.request_slot(source), "another")
        with self.assertRaises(RuntimeError):
            inbox._verify(*args)

    def _idle_reader(self, api, c):
        replies = {
            "thread/read": dict(thread=dict(id=c["thread"], cwd=c["cwd"], updatedAt=10,
                                            status=dict(type="notLoaded"))),
            "thread/queue/list": dict(data=[], nextCursor=None),
            "thread/turns/list": dict(data=[dict(id="previous", status="completed", completedAt=9)]),
        }

        def call(method, **kwargs):
            self.assertEqual(kwargs["threadId"], c["thread"])
            self.assertIn(method, replies)
            if isinstance(replies[method], Exception):
                raise replies[method]
            return replies[method]

        self.enterContext(patch.object(api.reader, "call", side_effect=call))
        self.enterContext(patch.object(api, "_desktop_turn", return_value=None))
        return replies

    def test_transient_lock_keeps_exact_original_chat_for_all_senders(self):
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        dm, room = receive(1), receive(2, room=True)
        state = t.get()
        member = state["members"][dm["member"]]
        with patch.object(native.Native, "create", return_value="original"):
            owner = t.chat(state, member, "owner")
        bridge.d.accept(owner, "request-web", "Hello", via="web")
        bridge.d.check = Mock(return_value=True)
        for attempt, base in enumerate((owner, dm, room)):
            with self.subTest(chat=base["thread"]):
                api = t.client(base)
                self._idle_reader(api, base)
                clients = []

                def send(m, c, payload, client, pin):
                    self.assertEqual(c, base)
                    clients.append(client)
                    if len(clients) <= 1 + attempt % 2:
                        pin.on_conflict()
                        self.fail("must not enqueue an idle conflict")
                    return "live", "已提交"

                with (patch.object(api, "send_channel", side_effect=send),
                      patch.object(api, "fork_idle") as fork,
                      patch("messages.time.sleep") as wait):
                    bridge.d.pump(base["cid"])
                [record] = bridge.d.batch(base["cid"])
                self.assertEqual(record["status"], "已提交")
                self.assertEqual(clients, [record["client"]] * (2 + attempt % 2))
                self.assertEqual(wait.call_count, len(clients) - 1)
                fork.assert_not_called()
                self.assertEqual(messages.dialogs.execution(t, base), base)

    def test_idle_retry_never_forks_after_ambiguous_ack_or_changed_conditions(self):
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        c = receive(1, room=True)
        api, d = t.client(c), bridge.d
        d.check = Mock(return_value=True)
        [job] = d.batch(c["cid"])
        d.change(job, "提交中", client="one")
        member = t.get()["members"][c["member"]]
        for case in ("changed", "queued", "active", "unknown", "revoked", "stale", "lost"):
            with self.subTest(case=case):
                replies = self._idle_reader(api, c)
                d.check.return_value = True
                count = 0

                def send(m, target, payload, client, pin):
                    nonlocal count
                    count += 1
                    if count == 1:
                        pin.on_conflict()
                    raise native.Unknown("unconfirmed start")

                def wait(_):
                    if case == "changed":
                        replies["thread/read"]["thread"]["updatedAt"] += 1
                    if case == "queued":
                        replies["thread/queue/list"]["data"] = [{"id": "other"}]
                    if case == "active":
                        replies["thread/turns/list"]["data"][0].update(status="interrupted", completedAt=None)
                    if case == "unknown":
                        replies["thread/turns/list"] = native.Unknown()
                    if case == "revoked":
                        d.check.return_value = False
                    if case == "stale":
                        t.s.put(job["id"], dict(job, status="已停止"))

                with (patch.object(api, "send_channel", side_effect=send),
                      patch.object(api, "fork_idle") as fork,
                      patch("messages.time.sleep", side_effect=wait),
                      self.assertRaises(native.Unknown if case == "lost" else native.Busy)):
                    d._submit_channel(api, c, c, c, member, [job], [], [], "one")
                t.s.put(job["id"], job)
                self.assertEqual(count, 2 if case == "lost" else 1)
                fork.assert_not_called()

    def test_late_queue_receipt_during_grace_period_is_never_reverted_to_pending(self):
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        c = receive(1)
        api, d = t.client(c), bridge.d
        self._idle_reader(api, c)
        d.check = Mock(return_value=True)

        def late_receipt(_):
            [job] = d.batch(c["cid"])
            d.change(job, "核实中", queue_id="accepted")

        def conflict(m, target, payload, client, pin):
            pin.on_conflict()

        with (patch.object(api, "send_channel", side_effect=conflict) as send,
              patch.object(api, "fork_idle") as fork,
              patch("messages.time.sleep", side_effect=late_receipt)):
            d.pump(c["cid"])
        [record] = d.batch(c["cid"])
        self.assertEqual((record["status"], record["queue_id"]), ("核实中", "accepted"))
        send.assert_called_once()
        fork.assert_not_called()

    def test_ongoing_task_retains_its_own_reply_after_declined_steer(self):
        import dialogs
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        d = bridge.d
        d.check = Mock(return_value=True)
        d.sender = Mock(return_value=("飞书已接受", ["om_answer"]))
        for n, base in enumerate((receive(1), receive(2, room=True)), 1):
            cid, original = base["cid"], base["thread"]
            child = "new-" + original
            api = t.client(base)
            running = dict(id="live", items=[], status="inProgress")
            completed = dict(id="new", items=[], status="completed", completedAt=300)
            def send(m, chat, payload, client, pin):
                old = chat["thread"] == original
                if old and running["items"]:
                    raise native.SteerDeclined("live")
                turn = running if old else completed
                turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
                if not old:
                    self.assertEqual(chat["thread"], child)
                    turn["items"].append(dict(type="agentMessage", text="continued"))
                return turn["id"], "已提交"
            def recent(sender, chat, jobs):
                self.assertIs(sender, api)
                return [running if chat["thread"] == original else completed]
            with patch.object(api, "send_channel", side_effect=send), \
                 patch.object(native.Native, "delivery_turns", autospec=True, side_effect=recent), \
                 patch.object(api, "start_continuation", return_value=child) as start:
                d.pump(cid)
                receive(n+2, room=n==2)
                d.pump(cid)
                self.assertEqual(dialogs.execution(t, base)["thread"], child)
                self.assertEqual(start.call_args.kwargs, {"own": True})
                d.pump(cid)
                self.assertEqual(d.sender.call_args.args[1], "continued")
                self.assertEqual(d.sender.call_args.args[0]["origin"]["message"], f"om_post{n+2}")
                running["items"].append(dict(type="agentMessage", text="original"))
                running.update(status="completed", completedAt=500)
                d.pump(cid)
                self.assertEqual(d.sender.call_args.args[1], "original")
                self.assertEqual(d.sender.call_args.args[0]["origin"]["message"], f"om_post{n}")
                self.assertEqual(len(running["items"]), 2)
                self.assertEqual(d.sender.call_count, n*2)

    def test_idle_writer_conflict_keeps_dm_and_group_delivery_separate(self):
        import dialogs

        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        dm, room = receive(1), receive(2, room=True)
        sent = []

        def transport(op, **fields):
            if op == "access":
                group = fields["chat"] == "oc_room"
                return dict(ok=True, direct=not group, group=group)
            self.assertEqual(op, "send")
            self.assertEqual(fields["to"], "ou_sample")
            self.assertEqual(fields.get("groupProof"), "a" * 64 if fields["chat"] == "oc_room" else None)
            sent.append((fields["chat"], fields["message"], fields["text"]))
            return dict(state="飞书已接受", receipt=f"om_receipt{len(sent)}")

        bridge.pipes[dm["member"]].call.side_effect = transport
        for n, base in enumerate((dm, room), 1):
            with self.subTest(thread=base["thread"]):
                cid, original = base["cid"], base["thread"]
                child = f"00000000-0000-4000-8000-{n:012d}"
                api = t.client(base)
                turn = dict(id="current", status="inProgress", items=[])
                requests = []

                def send(m, c, payload, client, pin_target):
                    requests.append(c["thread"])
                    for field in ("cid", "cwd", "verifiedProfile", "project"):
                        self.assertEqual(c[field], base[field])
                    if c["thread"] == original:
                        pin_target.on_conflict()
                        self.fail("An idle conflict must be handled before queue/add")
                    self.assertEqual(c["thread"], child)
                    turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
                    if len(turn["items"]) == 1:
                        # The writer accepted the input but lost its response.
                        raise native.Unknown("missing turn/start receipt")
                    return turn["id"], "插话"

                def read(c, full=True):
                    self.assertEqual(c["thread"], child)
                    return dict(id=child, turns=[turn])

                def recent(sender, c, jobs):
                    self.assertIs(sender, api)
                    return read(c)["turns"]

                self._idle_reader(api, base)
                with (
                    patch("messages.time.sleep") as wait,
                    patch.object(api, "fork_idle", create=True, return_value=child) as fork,
                    patch.object(api, "send_channel", side_effect=send),
                    patch.object(api, "read", side_effect=read),
                    patch.object(native.Native, "delivery_turns", autospec=True, side_effect=recent),
                ):
                    d = bridge.d
                    d.pump(cid)
                    self.assertEqual(d.batch(cid)[0]["status"], "核实中")
                    d.pump(cid)
                    [first] = d.batch(cid)
                    self.assertEqual((first["status"], first.get("turn")), ("已提交", turn["id"]))
                    self.assertEqual(first["client"], turn["items"][0]["clientId"])
                    self.assertEqual(dialogs.execution(t, base)["thread"], child)
                    self.assertEqual(receive(n + 2, room=base is room)["thread"], original)
                    d.pump(cid)
                    self.assertEqual(requests, [original] * 3 + [child, child])
                    self.assertEqual([call.args[0] for call in wait.call_args_list], [0.25, 0.75])
                    fork.assert_called_once()
                    self.assertEqual(fork.call_args.args[-1], first["client"])
                    jobs = d.batch(cid)
                    self.assertCountEqual([j["status"] for j in jobs], ["已提交", "插话"])
                    for job in jobs:
                        self.assertEqual((job["cid"], job["thread"], job["baseThread"]),
                                         (cid, original, original))
                        self.assertTrue(d.valid(t.get(), job))
                    self.assertEqual(t.get()["chats"][cid]["thread"], original)
                    self.assertEqual(team.sender_context(t.s, t.get(), base)["message"], f"om_post{n + 2}")
                    turn["items"].append(dict(type="agentMessage", phase="final_answer",
                                              text=f"Answer {original}"))
                    turn.update(status="completed", completedAt=1000)
                    d.pump(cid)
                    d.pump(cid)
                    self.assertEqual({j["status"] for j in d.batch(cid)}, {"完成", "飞书已接受"})

        self.assertEqual(sent, [
            ("oc_direct", "om_post1", "已读"), ("oc_direct", "om_post3", "已读"),
            ("oc_direct", "om_post3", "Answer direct"),
            ("oc_room", "om_post2", "已读"), ("oc_room", "om_post4", "已读"),
            ("oc_room", "om_post4", "Answer room"),
        ])
