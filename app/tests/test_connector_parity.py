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
import installed_skills
import isolation
import messages
import native
import scoped_browser
import settings
import space_guard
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

    def test_release_and_updater_require_the_same_connectors(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "release.py"
        spec = importlib.util.spec_from_file_location("build", script)
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        names = {
            "ego_recovery.py",
            "ego_recovery.mjs",
            "guest_browser.mjs",
            "scoped_browser.py",
            "shared_read.py",
            "metric_tool.py",
            "installed_skills.py",
            "skill_clients.py",
        }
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

    def _pinned_skill(self, *, metrics=False):
        t, home = self._clean_install()
        slug = "fixture"
        skill = home / ".codex" / "skills" / slug / "SKILL.md"
        api = skill.parent / ".local-api"
        api.mkdir(parents=True)
        skill.write_text(
            "---\nname: fixture\ndescription: Test\n---\n", encoding="utf8"
        )
        site = "https://reports.example.org"
        policy = dict(
            version=1, skill=slug, sites=[site + "/team"], extra=[], rules={site: {}}
        )
        payload = {
            "sites.json": json.dumps(policy).encode(),
            "read-sites.json": json.dumps(dict(
                version=1, skill=slug, reports=[
                    dict(url="https://view.example.org/summary", numberKeys=["refid"]),
                    dict(url=site + "/report", numberKeys=[]),
                ],
            )).encode(),
            "ops.py": b"def operations(s): return {}",
        }
        if metrics:
            payload["metric_tool.py"] = b"NAMES = ['sample_report']"
            payload["shared_read.py"] = (
                b"from types import SimpleNamespace\n"
                b"client = SimpleNamespace(valid=lambda op, args: op=='sample_report' and not args)\n"
                b"def needs_runtime(member): return 'fixture' in member['business']\n"
                b"def fingerprints(): return {'sample': 'v1'}\n"
                b"def query(grant, op, args): return {'rows': 3}\n"
            )
        for name, data in payload.items():
            (api / name).write_bytes(data)
        files = {k: hashlib.sha256(v).hexdigest() for k, v in payload.items()}
        catalog = dict(version=1, files={slug: files}, entries={slug: [slug, "ops.py"]})
        manifest = home / ".codex" / "banzi-local" / "registry.json"
        manifest.parent.mkdir()
        manifest.write_bytes(json.dumps(catalog).encode())
        self.assertNotIn(str(skill), t.available_skills())
        self.assertFalse(extensions.enabled(t))
        pin = t.s.root / "installed_skills.sha256"
        pin.write_text(
            hashlib.sha256(manifest.read_bytes()).hexdigest(), encoding="ascii"
        )
        self.assertTrue(extensions.enabled(t))
        self.assertEqual(t.available_skills()[str(skill)], slug)
        self.assertEqual(t.assigned_skill(skill), str(skill))
        return t, skill, site, pin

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
        import skill_api_tool

        t, home, bridge, receive = self._receive_fixture()
        home.mkdir(exist_ok=True)
        self.enterContext(patch("provider_config._local", (t.root / ".codex-community", home)))
        self.assertFalse(extensions.enabled(t))
        self.assertTrue(extensions.browser_enabled(t))
        dm, room = receive(1), receive(2, room=True)
        self.assertNotEqual(dm["verifiedProfile"], room["verifiedProfile"])
        slots = []
        for chat in (dm, room):
            profile = chat["verifiedProfile"]
            tools = t.client(chat).profile["desktopTools"]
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
            self.assertFalse(skill_api_tool.servers(profile))
            self.assertIsNone(t.s.get("readgrant:" + profile))
            grant = t.s.get("webgrant:" + profile)
            self.assertNotIn(grant["nonce"], str(config))
            self.assertTrue(scoped_browser.eligible(t.get(), chat, grant))
            self.assertEqual((grant["cid"], grant["thread"]), (chat["cid"], chat["thread"]))
            guide = (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")
            self.assertNotIn(scoped_browser.HELP, guide)
            self.assertIn("ego-browser nodejs", guide)
            self.assertIn(space_guard.conversation_space(member, chat["uid"]), guide)
            self.assertNotIn(member["spaceName"], guide)
            self.assertNotIn(grant["nonce"], guide)
            slots.append(grant)
        self.assertNotEqual(slots[0]["nonce"], slots[1]["nonce"])
        self.assertFalse(scoped_browser.eligible(t.get(), dm, slots[1]))
        # An assigned group tool alone does not prove a live mention.
        with self.assertRaises(native.Rejected):
            scoped_browser.serve(t, bridge, room["verifiedProfile"], slots[1]["nonce"],
                                 "browser", {"action": "sites"})
        state = t.get()
        state["revoked"].append(dm["cid"])
        t.save(state)
        self.assertFalse(extensions.guest_servers(t, dm))
        self.assertFalse(extensions.sync_local_guest(t, dm))
        self.assertFalse((Path(dm["cwd"]) / ".codex" / "config.toml").exists())
        self.assertTrue((Path(room["cwd"]) / ".codex" / "config.toml").exists())
        self.assertEqual(extensions.guest_servers(t, room), {})

    def test_duplicate_space_revokes_browser_without_losing_mentions(self):
        t, _, bridge, receive = self._receive_fixture()
        room = receive(1, room=True)
        slot = "webgrant:" + room["verifiedProfile"]
        before = t.s.get(slot)
        client = t.client(room)
        state = t.get()
        other = "2" * 32
        state["members"][other] = dict(state["members"][room["member"]], id=other, name="Other")
        t.save(state)
        self.assertEqual(receive(2, room=True)["thread"], room["thread"])
        self.assertIsNone(t.s.get(slot))
        self.assertFalse(client.profile["desktopTools"])
        self.assertEqual(len(bridge.d.batch(room["cid"])), 2)
        state = t.get()
        state["members"].pop(other)
        t.save(state)
        self.assertEqual(receive(3, room=True)["thread"], room["thread"])
        self.assertNotEqual(t.s.get(slot)["nonce"], before["nonce"])
        self.assertEqual(client.profile["desktopTools"], {})

    def test_existing_room_upgrades_without_trusting_imported_files_or_a_broken_registry(self):
        t, home, _, receive = self._receive_fixture(imported=True)
        # Simulate the pre-upgrade path: a verified room exists without a browser.
        with patch("extensions.browser_enabled", return_value=False):
            room = receive(1, room=True)
        cached = t.client(room)
        self.assertEqual(cached.profile["desktopTools"], {})
        profile = room["verifiedProfile"]
        self.assertIsNone(t.s.get("webgrant:" + profile))
        self.assertIsNone(receive(2, ok=False))
        pin = t.s.root / "installed_skills.sha256"
        manifest = home / ".codex/banzi-local/registry.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(b"malformed")
        pin.write_text(hashlib.sha256(manifest.read_bytes()).hexdigest(), encoding="ascii")
        self.assertFalse(extensions.enabled(t))
        self.assertEqual(receive(3, room=True)["thread"], room["thread"])
        self.assertEqual(cached.profile["desktopTools"], {})
        grant = t.s.get("webgrant:" + profile)
        self.assertTrue(scoped_browser.eligible(t.get(), room, grant))
        self.assertFalse(t.s.get("readgrant:" + profile))
        self.assertEqual(receive(4, room=True)["thread"], room["thread"])
        self.assertEqual(t.s.get("webgrant:" + profile), grant)
        for attribute, value in (("demo", True), ("mockapi", Mock()), ("root", home)):
            with patch.object(t, attribute, value, create=True):
                self.assertFalse(extensions.browser_enabled(t))
                self.assertFalse(extensions.guest_servers(t, room))
        with patch.dict(os.environ, BANZI_ALLOW_GUESTS="0"):
            self.assertFalse(extensions.browser_enabled(t))
            self.assertFalse(extensions.guest_servers(t, room))

    def test_pinned_skill_first_dm_only_registers_its_business_api(self):
        t, skill, site, pin = self._pinned_skill()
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
        p = isolation.profile(cwd, [skill.parent], member=m)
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
        self.assertEqual(client.profile["desktopTools"], {})
        t.guide = Mock()
        with patch("guest_config.install") as installer:
            extensions.sync_access(t, c)
            installer.assert_not_called()
        self.assertEqual(set(client.profile["desktopTools"]), {"banziapi"})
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
        active = config["mcp_servers"]
        self.assertEqual(set(active), {"banziapi"})
        self.assertEqual(active["banziapi"]["enabled_tools"], ["skill_api"])
        self.assertEqual(writer.config(m, c)["config"]["mcp_servers"], active)
        self.assertNotIn(site, str(argv))
        state["revoked"].append(cid)
        t.save(state)
        self.assertFalse(extensions.guest_servers(t, c))
        pin.write_bytes(b"changed")
        self.assertFalse(installed_skills.enabled())
        self.assertFalse(extensions.enabled(t))

    def test_dm_help_without_target_identity_only_reads_for_the_live_source(self):
        from bridge import Bridge

        t, skill, _, _ = self._pinned_skill(metrics=True)
        t.guide = Mock()
        self.enterContext(patch("extensions.sync_local_guest"))
        self.enterContext(patch.object(native.Native, "project", return_value="team"))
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
        self.assertEqual(set(t.client(dest).profile["desktopTools"]), {"banziread"})
        profile = dest["verifiedProfile"]
        self.assertIsNone(t.s.get("webgrant:" + profile))
        read = t.s.get("readgrant:" + profile)
        self.assertEqual(read["cid"], dest["cid"])
        bridge = Bridge(t, d, pipe=Mock)
        pipe = Mock()
        pipe.call.return_value = {"ok": True}
        bridge.pipes = {start: pipe, helper: Mock()}
        self.assertIsNone(bridge.destination(job))

        def query():
            return extensions.serve_read(t, bridge, profile, read["nonce"], "sample_report", {})

        self.assertEqual(query(), {"rows": 3})
        self.assertEqual(pipe.call.call_count, 2)
        pipe.call.assert_called_with("access", timeout=8, **fields)
        bridge.pipes[helper].call.assert_not_called()
        with self.assertRaises(native.Rejected):
            scoped_browser.serve(t, bridge, profile, read["nonce"], "browser", {"action": "sites"})
        with self.assertRaises(native.Rejected):
            extensions.serve_skill(
                t, bridge, profile, read["nonce"], "skill_api",
                dict(skill=skill.parent.name, operation="list", args={}),
            )
        for original in (parent, job):
            t.s.put(original["id"], dict(original, status="完成"))
            try:
                with self.assertRaises(native.Rejected):
                    query()
            finally:
                t.s.put(original["id"], original)
        state = t.get()
        state["revoked"].append(source["cid"])
        t.save(state)
        with self.assertRaises(native.Rejected):
            query()

    def _prepare_group_help(self, t, skill=None):
        # Exercise the real store, workspace profiles, dispatcher and tool registry.
        # Replace Codex transport, filesystem sandbox probes and Feishu RPCs.
        t.guide = Mock()
        self.enterContext(patch("extensions.sync_local_guest"))
        self.enterContext(patch.object(native.Native, "project", return_value="team"))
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
        self.assertEqual(extensions.guest_servers(t, source), {})
        return source, dest, parent, job, origin, start, helper

    def test_group_help_keeps_legacy_grants_scoped_without_registering_a_browser(self):
        t, _ = self._clean_install()
        source, dest, parent, job, origin, start, _ = self._prepare_group_help(t)
        self.assertEqual(t.client(dest).profile["desktopTools"], {})
        member = t.get()["members"][dest["member"]]
        room_space = space_guard.conversation_space(member, dest["uid"])
        self.assertNotEqual(room_space, member["spaceName"])
        self.assertNotEqual(room_space, space_guard.conversation_space(
            t.get()["members"][source["member"]], source["uid"]))
        profile = dest["verifiedProfile"]
        grant = t.s.get("webgrant:" + profile)
        self.assertIsNone(t.s.get("readgrant:" + profile))
        self.assertEqual((grant["cid"], grant["space"]), (dest["cid"], 2))
        self.assertFalse(scoped_browser.eligible(t.get(), source, grant))
        pipe = Mock()
        pipe.call.return_value = {"ok": True}
        bridge = SimpleNamespace(pipes={start: pipe})

        def sites():
            return scoped_browser.serve(
                t, bridge, profile, grant["nonce"], "browser", {"action": "sites"}
            )

        self.assertFalse(sites()["business"])
        pipe.call.assert_called_with("access", timeout=8, **team.group_fields(origin))
        for record in (parent, job):
            t.s.put(record["id"], dict(record, status="完成"))
            try:
                with self.assertRaises(native.Rejected):
                    sites()
            finally:
                t.s.put(record["id"], record)

    def test_group_help_uses_target_tools_and_only_the_live_source_mention(self):
        t, skill, site, _ = self._pinned_skill(metrics=True)
        source, dest, parent, job, origin, start, helper = self._prepare_group_help(t, skill)
        self.assertEqual(
            set(t.client(dest).profile["desktopTools"]), {"banziapi", "banziread"}
        )
        profile = dest["verifiedProfile"]
        grant = t.s.get("webgrant:" + profile)
        read = t.s.get("readgrant:" + profile)
        self.assertEqual(read["cid"], dest["cid"])
        self.assertEqual((grant["cid"], grant["space"]), (dest["cid"], 2))
        pipe = Mock()
        pipe.call.return_value = {"ok": True}
        bridge = SimpleNamespace(pipes={start: pipe})

        def sites():
            return scoped_browser.serve(
                t, bridge, profile, grant["nonce"], "browser", {"action": "sites"}
            )

        def query():
            return extensions.serve_read(t, bridge, profile, read["nonce"], "sample_report", {})

        def operations():
            return extensions.serve_skill(
                t, bridge, profile, grant["nonce"], "skill_api",
                dict(skill=skill.parent.name, operation="list", args={}),
            )

        self.assertEqual(sites()["business"], [site + "/team"])
        self.assertEqual(sites()["reports"], ["https://view.example.org/summary"])
        self.assertIn("https://view.example.org/summary", sites()["sites"])
        self.assertNotIn("https://view.example.org/summary", grant["sites"])
        self.assertFalse(scoped_browser.report_sites({"business": {}}))
        self.assertEqual(query(), {"rows": 3})
        self.assertEqual(operations(), dict(skill=skill.parent.name, operations={}))
        pipe.call.assert_called_with("access", timeout=8, **team.group_fields(origin))
        with (
            patch("space_guard.snapshot_store") as reader,
            patch("bridge.Pipe", return_value=pipe),
            patch.object(scoped_browser, "_space_lease") as lease,
        ):
            reader.return_value.__enter__.return_value = t.s
            pipe.call.return_value = dict(principal="test", ok=True)
            info = extensions.direct_ego(profile, grant["nonce"], "browser", {"action": "sites"})
            self.assertEqual(info["business"], [site + "/team"])
            lease.assert_called_once_with(t.get()["members"][helper]["spaceName"])
            pipe.call.assert_any_call("verify", timeout=12, app=dict(name="First"), principal="test")

        # A new mention in the same room cannot implicitly reauthorize a prior job.
        other = dict(origin, message="om_next", **{"from": "ou_next"})
        # Both access checks can succeed individually while the authenticated
        # mention changes during a long operation. Never deliver across them.
        def change_sender(*args, **kwargs):
            t.s.put(parent["id"], dict(parent, origin=other))
            self.assertEqual(team.connector_context(t.s, t.get(), dest), team.group_fields(other))
            return {"rows": 4}

        def read_page():
            return scoped_browser.serve(
                t, bridge, profile, grant["nonce"], "browser", {"action": "read"}
            )

        def invoke():
            return extensions.serve_skill(
                t, bridge, profile, grant["nonce"], "skill_api",
                dict(skill=skill.parent.name, operation="probe", args={}),
            )

        reader = extensions._adapter("shared_read")._reader()
        with (
            patch("shared_read._reader", return_value=reader),
            patch("skill_clients.operations", return_value={"probe": "status"}),
        ):
            for call, module, name in (
                (query, reader, "query"),
                (read_page, scoped_browser, "operate"),
                (invoke, extensions._adapter("skill_clients"), "invoke"),
            ):
                with self.subTest(operation=name), patch.object(module, name, side_effect=change_sender) as op:
                    try:
                        with self.assertRaises(native.Rejected):
                            call()
                        op.assert_called_once()
                    finally:
                        t.s.put(parent["id"], parent)
        other_id = "msg:" + native.key(source["cid"], "飞书", other["message"])
        t.s.put(other_id, dict(parent, id=other_id, request=other["message"], origin=other))
        t.s.put("group-turn:" + source["cid"], other_id)
        self.assertEqual(team.sender_context(t.s, t.get(), source), team.group_fields(other))
        with self.assertRaises(native.Rejected):
            query()
        t.s.put("group-turn:" + source["cid"], parent["id"])
        slot = "group-assist:" + dest["cid"]
        original = t.s.get(slot)
        t.s.put(slot, {**original, other_id: other_id})
        with self.assertRaises(native.Rejected):
            query()
        t.s.put(slot, original)
        for original, change in (
            (parent, dict(status="完成")),
            (parent, dict(origin=dict(origin, chat="oc_other"))),
            (job, dict(status="完成")),
            (job, dict(cid=source["cid"])),
            (job, dict(thread=dest["thread"])),
            (job, dict(help=dict(job["help"], destination="other"))),
        ):
            with self.subTest(job=original["via"], change=change):
                t.s.put(original["id"], dict(original, **change))
                try:
                    for call in (sites, query, operations):
                        with self.assertRaises(native.Rejected):
                            call()
                finally:
                    t.s.put(original["id"], original)
        self.assertEqual(sites()["business"], [site + "/team"])
        state = t.get()
        state["apps"][start]["version"] = "changed"
        t.save(state)
        with self.assertRaises(native.Rejected):
            sites()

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

                with (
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
                    self.assertEqual(requests, [original, child, child])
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
            ("oc_direct", "om_post1", "收到"), ("oc_direct", "om_post3", "收到"),
            ("oc_direct", "om_post3", "Answer direct"),
            ("oc_room", "om_post2", "收到"), ("oc_room", "om_post4", "收到"),
            ("oc_room", "om_post4", "Answer room"),
        ])
