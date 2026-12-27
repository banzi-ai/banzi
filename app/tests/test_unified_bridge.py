"""Both bridge modes, using local fixtures and a synthetic channel only."""

import json
import os
import sqlite3
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import settings
from bridge import Bridge, app_preset, permitted_sender, principal
from messages import Dispatcher
from native import Rejected
from team import Team


class UnifiedBridgeTest(TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                BANZI_LANG="zh",
                BANZI_ALLOW_GUESTS="1",
                BANZI_FEISHU_AVATAR_BASE_URL="",
            )
        )
        self.desktop = self.enterContext(patch("settings.desktop", return_value=True))
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        api = Mock()
        api.read.return_value = {"turns": []}
        self.team = Team(
            root, api=api, codec=SimpleNamespace(protect=bytes, unprotect=bytes)
        )
        self.addCleanup(self.team.s.db.close)
        self.d = Dispatcher(self.team)
        self.bridge = Bridge(self.team, self.d)
        self.pipe = Mock()
        self.bridge.pipes["helper"] = self.pipe
        self.sync = Mock()
        self.sync_local = Mock()
        self.enterContext(
            patch.dict(sys.modules, extensions=SimpleNamespace(
                enabled=lambda team: False, browser_enabled=lambda team: True,
                sync_access=self.sync, sync_local_guest=self.sync_local
            ))
        )
        self.binding = dict(
            version="v1",
            principal="on_owner",
            app=dict(client_id="cli_test", user_info=dict(open_id="ou_owner")),
        )
        self.uid = principal("on_guest")
        self.cid = self.uid + ":helper"
        t = self.team.get()
        t["apps"]["helper"] = self.binding
        t["members"]["helper"] = dict(
            id="helper", name="Helper", ready=True, business={}
        )
        t["owners"] = [principal("on_owner"), principal("on_second")]
        t["people"][self.uid] = dict(name="Guest", helper="ou_guest")
        for user in ("owner", self.uid):
            cid = user + ":helper"
            t["chats"][cid] = dict(
                uid=user,
                cid=cid,
                member="helper",
                thread="test-" + user,
                cwd=str(root / user / "helper"),
                project="example",
            )
        t["chats"][self.cid]["verifiedProfile"] = "test-profile"
        self.team.save(t)

    def receive(self, who="guest", union=None):
        event = {
            "type": "in",
            "message": "om_" + who,
            "from": "ou_" + who,
            "union": union or ("on_" + who),
            "chat": "oc_" + who,
            "at": 1234,
            "text": "Test",
            "files": [],
        }
        self.bridge.receive("helper", self.binding, event)

    def test_transient_inbox_write_uses_one_message_and_no_duplicate_receipt(self):
        save = self.team.s.put
        for committed, sender in ((False, "owner"), (True, "second")):
            attempts = []

            def fault(*args, **kwargs):
                if not args[0].startswith("msg:"):
                    return save(*args, **kwargs)
                attempts.append(args[0])
                if len(attempts) == 1:
                    if committed:
                        save(*args, **kwargs)
                    raise sqlite3.OperationalError("temporary")
                return save(*args, **kwargs)

            with patch.object(self.team.s, "put", side_effect=fault):
                self.receive(sender)
                self.assertEqual(len(attempts), 1 if committed else 2)
            self.receive(sender)
        self.assertEqual(len(self.d.batch()), 2)
        self.pipe.call.assert_not_called()

    def test_room_lane_survives_a_failed_hold_write(self):
        lane = Mock()
        lane.get.side_effect = [("a",), ("b",), None]
        self.bridge.inbox.put(1)
        self.bridge.inbox.put(2)
        with patch.object(self.bridge, "_dispatch", side_effect=[sqlite3.OperationalError(), None]) as dispatch:
            with self.assertLogs("bridge"):
                self.bridge._room_worker(lane)
        self.assertEqual(dispatch.call_count, 2)
        self.assertEqual(self.bridge.inbox.unfinished_tasks, 0)

    def test_attachment_rejection_does_not_disconnect_dm_or_prevent_followup(self):
        self.receive("owner")
        [job] = self.d.batch()
        self.bridge.status["helper"] = dict(state="已连接")
        self.pipe.call.side_effect = [
            dict(ok=True), dict(state="明确失败", reason="mediaTooLarge"),
            dict(ok=True), dict(state="飞书已接受", receipt="ok"),
        ]
        self.assertEqual(self.bridge.send(job, "", ["test.zip"])[0], "明确失败")
        self.assertEqual(self.bridge.info("helper")["state"], "已连接")
        self.assertIn("30 MB", self.bridge.info("helper")["mediaWarning"])
        self.assertEqual(self.bridge.send(job, "", ["other.zip"])[0], "飞书已接受")
        self.assertNotIn("mediaWarning", self.bridge.info("helper"))

    def test_confirmed_desktop_owner_pinned_to_app_and_original_dialog(self):
        self.receive("second")
        [job] = self.d.batch()
        self.assertEqual(job["cid"], "owner:helper")
        self.assertEqual(self.bridge.destination(job), ("helper", self.pipe))
        self.bridge.ack(job)
        self.assertEqual(self.pipe.call.call_args.kwargs["to"], "ou_second")
        for entry in [dict(chat="oc_other"), {"from": "ou_other"}]:
            wrong = dict(job, origin={**job["origin"], **entry})
            self.assertIsNone(self.bridge.destination(wrong))
        t = self.team.get()
        t["owners"].remove(principal("on_second"))
        self.team.save(t)
        self.assertIsNone(self.bridge.destination(job))

    def test_community_only_accepts_the_scanner_as_owner(self):
        self.desktop.return_value = False
        with self.assertRaises(Rejected):
            self.receive("second")
        self.receive("owner")
        [job] = self.d.batch()
        self.assertEqual(job["cid"], "owner:helper")
        self.assertEqual(self.bridge.destination(job), ("helper", self.pipe))
        self.sync.assert_not_called()

    def test_incomplete_bindings_do_not_block_other_jobs(self):
        self.receive("owner")
        [job] = self.d.batch()
        t = self.team.get()
        for broken in (
            None,
            1,
            {},
            {"app": None},
            {"app": {}},
            {"app": {"user_info": []}},
            {"app": {"user_info": {}}},
            {"app": {"user_info": {"open_id": None}}},
            {"app": {"user_info": {"open_id": ""}}},
        ):
            for sender in ("ou_owner", "ou_guest"):
                self.assertIs(permitted_sender(broken, sender), False)
            if isinstance(broken, dict):
                t["apps"]["helper"] = dict(broken, version="v1")
                self.team.save(t)
                for desktop in (False, True):
                    self.desktop.return_value = desktop
                    self.assertIsNone(self.bridge.destination(job))
                    self.assertEqual(self.bridge.ack(job), {"state": "已停止"})
        self.pipe.call.assert_not_called()
        t["apps"]["helper"] = self.binding
        self.team.save(t)
        self.assertEqual(self.bridge.destination(job), ("helper", self.pipe))

    def test_desktop_rejects_scanner_mismatch_and_disallows_guest_promotion(self):
        for sender, union in (("guest", "on_owner"), ("owner", "on_guest")):
            with self.assertRaises(Rejected):
                self.receive(sender, union)
        self.assertEqual(self.d.batch(), [])
        self.pipe.call.assert_not_called()

    def test_desktop_direct_guest_sync_and_revocation(self):
        self.pipe.call.return_value = dict(ok=True, direct=True)
        self.receive()
        self.receive()
        [job] = self.d.batch()
        self.assertEqual(job["cid"], self.cid)
        self.sync.assert_called_once_with(self.team, self.team.get()["chats"][self.cid])
        self.assertEqual(self.bridge.destination(job), ("helper", self.pipe))
        records = ["desktop-proof:" + self.cid, "direct:" + self.cid]
        records.extend(
            prefix + ":test-profile" for prefix in ("readgrant", "webgrant", "webtab")
        )
        for k in records:
            self.team.s.put(k, {"example": True})
        self.bridge.revoke(self.team.get(), self.cid)
        self.assertTrue(all(self.team.s.get(k) is None for k in records))
        self.assertIsNone(self.bridge.destination(job))

    def test_fresh_install_syncs_grants_only_for_verified_teammates(self):
        self.desktop.return_value = False
        self.pipe.call.return_value = dict(ok=True, direct=True)
        self.receive()
        self.sync.assert_called_once_with(self.team, self.team.get()["chats"][self.cid])
        for slot in ("webgrant:", "readgrant:", "webtab:"):
            self.team.s.put(slot + "test-profile", {"active": True})
        self.bridge.revoke(self.team.get(), self.cid)
        self.sync_local.assert_called_once_with(self.team, self.team.get()["chats"][self.cid])
        for slot in ("webgrant:", "readgrant:", "webtab:"):
            self.assertIsNone(self.team.s.get(slot + "test-profile"))

    def test_refresh_desktop_sidebar_only_for_unchanged_identity(self):
        self.pipe.call.return_value = {"from": "ou_guest", "name": "Updated"}
        dialog = {"cid": self.cid, "from": "ou_guest", "union": "on_guest"}
        self.team.mockapi = None
        with patch("sidebar.verified") as update:
            self.bridge.sync_name("helper", "v1", dialog)
            update.assert_called_once()
            guard = update.call_args.kwargs["name_guard"]
            t = self.team.get()
            self.assertTrue(guard(t))
            for field in ("project", "cwd", "thread"):
                moved = deepcopy(t)
                moved["chats"][self.cid][field] = "other"
                self.assertFalse(guard(moved))
            self.assertFalse(guard(dict(t, revoked=[self.cid])))
            self.desktop.return_value = False
            self.bridge.name_due.clear()
            self.bridge.sync_name("helper", "v1", dialog)
            update.assert_called_once()

    def test_teammate_project_defaults_and_custom_titles(self):
        from sidebar import sync_label
        from team import teammate_label

        t = self.team.get()
        self.assertEqual(teammate_label(t, self.uid, project=True), "班友 01")
        with patch.dict(os.environ, BANZI_LANG="en"):
            self.assertEqual(teammate_label(t, self.uid, project=True), "Teammate 01")
        for old in ("同事", "班友 01", "Teammate 01", "班友 02", "My project"):
            write = Mock()
            sync_label(self.team, dict(id="p", name=old), self.uid, lambda _: True, write, dry=True)
            if old in ("班友 02", "My project"):
                write.assert_not_called()
            else:
                self.assertEqual(write.call_args.args[0]["name"], "Guest")

    def test_directory_member_dm_reference_is_for_name_lookup_only(self):
        self.pipe.call.return_value = dict(ok=True)
        self.receive()
        mid, version, d = self.bridge.name_queue.get_nowait()
        self.assertNotIn("message", d)
        self.assertEqual(d["nameMessage"], "om_guest")
        self.pipe.call.return_value = {"from": "ou_guest", "name": "Guest"}
        self.bridge.sync_name(mid, version, d)
        self.assertEqual(self.pipe.call.call_args.kwargs["message"], "om_guest")

    def test_pending_edit_reuses_identity_and_pins_delivery(self):
        self.pipe.call.return_value = dict(ok=True, direct=True)
        self.receive()
        job, = self.d.batch()
        stale = deepcopy(job)
        self.pipe.call.return_value = dict(ok=True, direct=True, revision="new text")
        self.assertTrue(self.bridge.access(job))
        self.assertTrue(self.pipe.call.call_args.kwargs["readRevision"])
        self.assertTrue(self.pipe.call.call_args.kwargs["boundDirect"])
        other = deepcopy(job)
        other["origin"]["chat"] = "oc_elsewhere"
        self.assertFalse(self.bridge.bound_dm(other))
        self.assertEqual(self.team.s.get(job["id"])["text"], "new text")
        self.assertEqual(job["origin"], stale["origin"])
        self.assertFalse(self.bridge.access(stale))
        self.d.change(job, "已提交", turn="example")
        self.assertFalse(self.bridge.access(job))
        self.assertNotIn("readRevision", self.pipe.call.call_args.kwargs)
        self.pipe.call.side_effect = [dict(ok=True, direct=True), dict(state="飞书已接受", receipt="test")]
        status, _ = self.bridge.send(job, "reply", [])
        self.assertEqual(status, "飞书已接受")
        for call in self.pipe.call.call_args_list[-2:]:
            self.assertEqual(call.kwargs["confirmedRevision"], "new text")

    def test_every_desktop_avatar_resolves_to_its_original_artwork(self):
        base = Path(__file__).resolve().parents[1]
        urls = json.loads((base / "feishu-avatars.json").read_text("utf8"))
        self.assertEqual(len(settings.DESKTOP_AVATARS), 64)
        self.assertEqual(set(settings.DESKTOP_AVATARS.values()), set(urls))
        member = dict(name="Helper", role="Example")
        for image in self.team.avatars:
            new = settings.DESKTOP_AVATARS[image["no"]]
            self.assertEqual(app_preset(member, image)["avatar"], urls[new])
        self.assertEqual(settings.avatar_number("56"), "01")
        with self.assertRaises(Rejected):
            app_preset(member, dict(no="56", file="avatars/56.png"))
