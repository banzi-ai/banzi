"""Feishu receiver tests using only synthetic bindings and a temporary database."""

import os
import tempfile
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from bridge import Bridge, app_preset, principal, _BindWait
from demo import make_demo
from messages import Dispatcher
from native import Rejected, Unknown
from settings import is_guest_enabled


class AvatarTest(TestCase):
    def test_published_presets_cover_every_portrait(self):
        import json
        from pathlib import Path
        base = Path(__file__).resolve().parents[1]
        portraits = json.loads((base / "avatars.json").read_text("utf8"))
        self.assertEqual(len(portraits), 64)
        self.assertEqual(sum(a["kind"] == "牛" for a in portraits), 32)
        self.assertEqual(sum(a["kind"] == "马" for a in portraits), 32)
        self.assertEqual(portraits[0]["name"], "工帽牛")
        with patch.dict(os.environ, BANZI_FEISHU_AVATAR_BASE_URL=""):
            member = dict(name="Example", role="Helper")
            urls = [app_preset(member, a)["avatar"] for a in portraits]
            self.assertEqual(len(set(urls)), len(portraits))
            self.assertTrue(urls[0].endswith("/yUZaSyM.png"))
            with self.assertRaises(Rejected):
                app_preset(member, dict(no="01",file="avatars/02.png"))
            with self.assertRaises(Rejected):
                app_preset(member, dict(no="99",file="avatars/99.png"))

    def test_wait_tracks_qr_ttl_and_owner_confirmation(self):
        with patch("bridge.time.monotonic",return_value=100) as clock:
            w = _BindWait(lambda: True)
            now = w.event(dict(type="qr",seconds=3600,image="test",avatarPreset=True))
            self.assertTrue(now["avatarPreset"])
            self.assertGreaterEqual(w.end, 3700)
            clock.return_value = 3699
            self.assertTrue(w.event(dict(type="verifying"))["verifying"])
            self.assertEqual(w.end,3819)
            self.assertIn("已创建",w.failure(Exception()))
            self.assertIsNone(w.event(dict(type="qr",seconds=3600,image="other")))

    def test_avatar_override_does_not_use_private_paths(self):
        def build(base):
            with patch.dict(os.environ, BANZI_FEISHU_AVATAR_BASE_URL=base):
                return app_preset(
                    dict(name="Example", role="Helper"),
                    dict(file="avatars/01.png"),
                )

        self.assertEqual(build(""), dict(name="Example", desc="Helper"))
        self.assertEqual(
            build("https://cdn.example.org/avatars/")["avatar"],
            "https://cdn.example.org/avatars/01.png",
        )
        for base in (
            "http://cdn.example.org",
            "https://cdn.example.org?secret",
            "https://127.0.0.1",
            "https://[::1]",
            "https://localhost",
            "https://machine.local",
            "https://192.168.2.1",
            "file:///media",
            "https://user:pass@public.example.org",
            "https://cdn.example.org:99999",
        ):
            with self.subTest(base=base), self.assertRaises(Rejected):
                build(base)


class ChannelTest(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        os.environ.pop("BANZI_ALLOW_GUESTS", None)
        os.environ.pop("BANZI_FEISHU_AVATAR_BASE_URL", None)
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.team = make_demo(Path(temp).resolve() / "BanziCommunity")
        self.addCleanup(self.team.s.db.close)
        self.d = Dispatcher(self.team)
        self.b = Bridge(self.team, self.d)
        self.pipe = SimpleNamespace(call=Mock(side_effect=self.call))
        self.b.pipes["deputy"] = self.pipe
        self.binding = dict(
            version="binding1",
            principal="on_owner",
            app=dict(client_id="cli_example", user_info=dict(open_id="ou_owner")),
        )
        self.event = {
            "type": "in",
            "from": "ou_sample",
            "union": "on_sample",
            "message": "om_msg",
            "chat": "oc_sample",
            "at": 1000,
            "files": [],
            "text": "Hello",
        }
        t = self.team.get()
        t["owners"] = [principal("on_owner")]
        t["apps"]["deputy"] = self.binding
        self.team.save(t)

    def call(self, op, **kw):
        if op == "access":
            return {"ok": True, "direct": True, "from": kw["from"], "name": "Example"}
        if op == "send":
            return {"state": "飞书已接受", "receipt": "om_receipt"}
        if op == "displayName":
            return {"from": kw["from"], "name": "Updated"}
        if op == "recover":
            return {"scheduled": True}
        self.fail(op)

    def receive(self, **changes):
        self.b.receive("deputy", self.binding, {**self.event, **changes})

    def update_channel(self):
        self.b.status["deputy"] = dict(state="已连接")
        self.pipe.pending = {}
        self.pipe.p = SimpleNamespace(poll=lambda: None)
        self.pipe.close = Mock()
        self.pipe.call.side_effect = lambda cmd, **kw: {
            "pauseInbound": {"paused": True}, "resumeInbound": {"resumed": True}
        }[cmd]
        self.addCleanup(self.b.resume_after_update)
        self.assertFalse(self.b.busy_for_update())

    def join_resumes(self):
        for worker in self.b._resuming:
            worker.join(1)
            self.assertFalse(worker.is_alive())
        self.assertEqual([c.args[0] for c in self.pipe.call.call_args_list],
                         ["pauseInbound", "resumeInbound"])

    def test_update_fence_then_idempotent_cancel(self):
        self.update_channel()
        worker = threading.Thread(target=self.b._consume, daemon=True)
        worker.start()
        self.assertTrue(self.b.pause_for_update())
        worker.join(1)
        self.assertFalse(self.b.busy_for_update())
        self.assertFalse(self.b.pause_for_update())
        self.b.resume_after_update()
        self.b.resume_after_update()
        self.join_resumes()
        self.assertFalse(self.b.busy_for_update())

    def test_update_cancel_recovers_even_if_ack_is_late(self):
        self.update_channel()
        release = threading.Event()
        self.b.UPDATE_TIMEOUT = 0.05

        def slow(cmd, **kw):
            if cmd == "pauseInbound":
                release.wait(2)
                return {"paused": True}
            return {"resumed": True}

        self.pipe.call.side_effect = slow
        self.assertFalse(self.b.pause_for_update())
        self.assertTrue(self.b.busy_for_update())
        release.set()
        self.join_resumes()
        self.assertFalse(self.b.busy_for_update())

    def test_update_one_bad_reply_releases_every_paused_channel(self):
        self.update_channel()
        t = self.team.get()
        t["apps"]["second"] = dict(self.binding, version="binding2")
        self.team.save(t)
        second = SimpleNamespace(pending={}, p=self.pipe.p,
                                 call=Mock(side_effect=[{}, {"resumed": True}]))
        self.b.pipes["second"] = second
        self.b.status["second"] = dict(state="已连接")
        self.assertFalse(self.b.pause_for_update())
        self.join_resumes()
        self.assertEqual([c.args[0] for c in second.call.call_args_list],
                         ["pauseInbound", "resumeInbound"])
        self.assertFalse(self.b.busy_for_update())

    def room_binding(self):
        t = self.team.get()
        row = t["members"]["deputy"]
        row["roomManagement"] = True
        self.binding["app"]["client_secret"] = "fixture"
        t["apps"]["deputy"] = self.binding
        self.team.save(t)
        self.b.status["deputy"] = dict(state="已连接")
        return row

    def test_room_request_only_explicit_hires(self):
        t = self.team.get()
        cfg = dict(t["members"]["deputy"], name="Test", role="Manager", duty="Create Feishu groups")
        avatar = {"file": "avatars/01.png"}
        self.assertNotIn("roomManagement", app_preset(cfg, avatar))
        with self.assertRaises(Rejected):
            self.team.hire(dict(cfg, roomManagement="true"))
        mid = self.team.hire(dict(cfg, roomManagement=True))
        saved = self.team.get()["members"][mid]
        self.assertTrue(app_preset(saved, avatar)["roomManagement"])
        self.assertEqual(self.b.info(mid)["roomAccess"], "requested")
        self.assertNotIn("roomAccess", self.b.info("deputy"))
        other = self.team.hire(dict(cfg, name="Other"))
        self.assertNotIn("roomManagement", self.team.get()["members"][other])

    def test_room_verification_requires_same_active_app_and_tenant_scopes(self):
        from bridge import _room_grants
        self.room_binding()
        app = self.binding["app"]
        def scope(name, kind="tenant"):
            return dict(scope=name, token_types=[kind])
        source = dict(app_id=app["client_id"], status=1, online_version_id="live",
                      scopes=[scope("im:message:send_as_bot")])
        create = scope("im:chat:create")
        invite = scope("im:chat.members:write_only")
        for extra, changes, expected in [
            ([create, invite], {}, "ready"), ([create], {}, "noInvite"), ([invite], {}, "noCreate"),
            ([scope("im:chat")], {}, "ready"), ([scope("im:chat", "user")], {}, "missing"),
            ([], dict(unaudit_version_id="review"), "pending"),
            ([create, invite], dict(status=0), "unknown"),
            ([create, invite], dict(app_id="cli_other"), "unknown"),
            ([create, invite], dict(online_version_id=""), "unknown"),
            ([], dict(scopes=[]), "unknown"),
        ]:
            info = dict(source, scopes=source["scopes"] + extra)
            info.update(changes)
            with self.subTest(expected=expected), patch("bridge._room_api", side_effect=[
                dict(code=0, tenant_access_token="sample"), dict(code=0, data=dict(app=info))
            ]) as api:
                self.assertEqual(_room_grants(app), expected)
                self.assertEqual(api.call_args.args[0], "application/v6/applications/me?lang=zh_cn")
                self.assertEqual(api.call_args.kwargs, dict(token="sample"))

    def test_room_hire_survives_restart_through_pair_and_confirmation(self):
        cfg = dict(self.team.get()["members"]["deputy"], name="Lead", roomManagement=True)
        mid = self.team.hire(cfg)
        offered, checked, drained = threading.Event(), threading.Event(), threading.Event()
        connected, end = threading.Event(), threading.Event()
        app = dict(client_id="cli_new", client_secret="sample", user_info=dict(open_id="ou_second"))
        sent = []
        def pipe(emit):
            def call(op, **fields):
                sent.append((op, fields))
                if op == "bind":
                    return dict(principal="on_second", app=app)
                if op == "verify":
                    return dict(principal="on_second")
                if op == "connect":
                    connected.set()
                    return {}
                self.fail(op)
            def wait():
                end.wait(5)
                drained.set()
            return SimpleNamespace(call=call, close=offered.set, p=SimpleNamespace(wait=wait))
        b = Bridge(self.team, self.d, pipe=pipe)
        def inspect(who, binding):
            try:
                return Bridge._check_room_grants(b, who, binding)
            finally:
                checked.set()
        with patch("bridge._room_grants", return_value="ready") as grants, \
                patch.object(b, "_check_room_grants", side_effect=inspect):
            try:
                b.start_pair(mid)
                self.assertTrue(offered.wait(5))
                self.assertTrue(sent[0][1]["preset"]["roomManagement"])
                self.assertTrue(b.info(mid)["pending"])
                grants.assert_not_called()
                b.confirm(mid, b.info(mid)["pending"], "owner")
                self.assertTrue(connected.wait(5) and checked.wait(5))
                grants.assert_called_once_with(app)
                self.assertEqual(b.info(mid)["roomAccess"], "ready")
                self.assertNotIn("roomAccess", b.info("deputy"))
            finally:
                b.stop()
                end.set()
                if connected.is_set():
                    self.assertTrue(drained.wait(5))

    def test_room_check_persists_only_one_owner_review_notice(self):
        self.room_binding()
        with patch("bridge._room_grants", side_effect=[TimeoutError("private"), "pending", "pending", "ready"]):
            for state in ("unknown", "pending", "pending", "ready"):
                self.b._check_room_grants("deputy", self.binding)
                self.assertEqual(self.b.info("deputy")["roomAccess"], state)
        self.pipe.call.assert_called_once()
        notice = self.pipe.call.call_args.kwargs
        self.assertEqual(notice["to"], "ou_owner")
        self.assertEqual(notice["planOwner"]["principal"], "on_owner")
        self.assertIn("审核", notice["text"])
        self.assertNotIn("private", notice["text"])
        self.assertNotIn("fixture", repr(self.b.info("deputy")))
        with patch("bridge._room_grants", return_value="pending"):
            after_restart = Bridge(self.team, self.d)
            after_restart.status = self.b.status
            after_restart.pipes = self.b.pipes
            after_restart._check_room_grants("deputy", self.binding)
        self.pipe.call.assert_called_once()

    def test_room_check_stale_or_ineligible_binding_is_not_used(self):
        with patch("bridge._room_grants") as check:
            self.b._check_room_grants("deputy", self.binding)
            check.assert_not_called()
        self.room_binding()
        def replaced(app):
            t = self.team.get()
            t["apps"]["deputy"]["version"] = "version2"
            self.team.save(t)
            return "pending"
        with patch("bridge._room_grants", side_effect=replaced):
            self.b._check_room_grants("deputy", self.binding)
        self.pipe.call.assert_not_called()
        self.assertNotEqual(self.b.info("deputy").get("roomAccess"), "pending")

    def test_update_missing_fence_aborts_and_restarts_failed_connection(self):
        self.update_channel()
        self.b.UPDATE_TIMEOUT = 0.05
        self.pipe.call.side_effect = [{"paused": True}, Unknown("unavailable")]
        self.assertFalse(self.b.pause_for_update())
        self.join_resumes()
        self.pipe.close.assert_called_once()
        self.assertTrue(self.b.busy_for_update())

    def test_update_does_not_miss_a_dequeued_message_or_lookup(self):
        self.update_channel()
        entered, release = threading.Event(), threading.Event()
        self.b.receive = Mock(side_effect=lambda *args: (entered.set(), release.wait(2)))
        self.b.inbox.put(("deputy", self.binding, self.event))
        worker = threading.Thread(target=self.b._consume, daemon=True)
        worker.start()
        self.assertTrue(entered.wait(1))
        self.assertTrue(self.b.inbox.empty())
        self.assertFalse(self.b.pause_for_update())
        release.set()
        worker.join(1)
        self.assertFalse(self.b.busy_for_update())
        self.b.name_queue.put("pending")
        self.b.name_queue.get()
        self.assertTrue(self.b.busy_for_update())
        self.b.name_queue.task_done()
        self.assertFalse(self.b.busy_for_update())
        self.pipe.call.assert_not_called()

    def test_update_flushes_a_racing_message_once_and_aborts(self):
        self.update_channel()

        def flush(cmd, **kw):
            if cmd == "pauseInbound":
                self.b.inbox.put(("deputy", self.binding, self.event))
                return {"paused": True}
            return {"resumed": True}

        self.pipe.call.side_effect = flush
        self.b.receive = Mock()
        worker = threading.Thread(target=lambda: (self.b._consume(), self.b._consume()), daemon=True)
        worker.start()
        self.assertFalse(self.b.pause_for_update())
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.b.receive.assert_called_once_with("deputy", self.binding, self.event)
        self.join_resumes()

    def test_update_blocks_on_desktop_incomplete_binding_pipe_or_team_write(self):
        self.update_channel()
        with patch("bridge.settings.desktop", return_value=True):
            self.assertFalse(self.b.pause_for_update())
        self.pipe.pending["send"] = True
        self.assertTrue(self.b.busy_for_update())
        self.pipe.pending.clear()
        self.b.tickets["deputy"] = True
        self.assertTrue(self.b.busy_for_update())
        self.b.tickets.clear()
        entered, release = threading.Event(), threading.Event()

        def writer():
            with self.team.s.lock:
                entered.set()
                release.wait(2)

        worker = threading.Thread(target=writer, daemon=True)
        worker.start()
        self.assertTrue(entered.wait(1))
        self.assertTrue(self.b.busy_for_update())
        release.set()
        worker.join(1)
        self.assertFalse(self.b.busy_for_update())
        self.b.pipes.clear()
        self.assertTrue(self.b.busy_for_update())
        self.pipe.call.assert_not_called()

    def test_personal_dm_has_isolated_history_and_bound_ack_and_reply(self):
        self.assertTrue(is_guest_enabled())
        self.receive()
        self.receive()
        uid = principal("on_sample")
        cid = uid + ":deputy"
        t = self.team.get()
        self.assertEqual(t["people"][uid]["name"], "Example")
        self.assertNotEqual(
            t["chats"][cid]["thread"], t["chats"]["owner:deputy"]["thread"]
        )
        self.assertNotEqual(t["chats"][cid]["cwd"], t["chats"]["owner:deputy"]["cwd"])
        self.assertEqual(len(self.d.batch(cid)), 1)
        self.assertFalse(self.d.batch("owner:deputy"))
        for _ in range(3):
            self.d.pump(cid)
        sent = [
            call.kwargs
            for call in self.pipe.call.call_args_list
            if call.args == ("send",)
        ]
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["text"], "已读")
        self.assertNotEqual(sent[0]["token"], sent[1]["token"])
        for msg in sent:
            self.assertEqual(
                (msg["to"], msg["chat"], msg["message"], msg["at"]),
                ("ou_sample", "oc_sample", "om_msg", 1000),
            )

    def test_disabled_guest_and_forged_owner_do_not_reach_owner_session(self):
        with patch.dict(os.environ, BANZI_ALLOW_GUESTS="0"):
            self.receive()
        with self.assertRaises(Rejected):
            self.receive(union="on_owner")
        with self.assertRaises(Rejected):
            self.receive(**{"from": "ou_owner"})
        self.receive(**{"from": "on_wrong"})
        self.assertFalse(self.d.batch())
        self.pipe.call.assert_not_called()

    def test_reconnect_and_name_lookups_use_latest_durable_dm(self):
        self.receive()
        self.receive(message="om_next", at=1100)
        self.b.reconnected("deputy", self.binding, self.pipe)
        self.assertEqual(self.pipe.call.call_args.args, ("recover",))
        [dialog] = self.pipe.call.call_args.kwargs["dialogues"]
        self.assertEqual(dialog["message"], "om_next")
        self.assertCountEqual(dialog["seen"], ["om_msg", "om_next"])
        self.b.sync_name("deputy", self.binding["version"], dialog)
        for field in ("chat", "message", "from", "at"):
            self.assertEqual(self.pipe.call.call_args.kwargs[field], dialog[field])
        self.assertEqual(
            self.team.get()["people"][principal("on_sample")]["name"], "Updated"
        )
        self.pipe.call.reset_mock()
        self.b.reconnected("deputy", dict(self.binding, version="stale"), self.pipe)
        self.pipe.call.assert_not_called()

    def test_replay_discards_only_the_staged_copy(self):
        stage = self.team.s.root / "接收" / self.binding["version"]
        stage.mkdir(parents=True)
        keep = stage / "keep.txt"
        keep.write_bytes(b"keep")
        for _ in range(2):
            tmp = stage / (str(uuid.uuid4()) + ".txt")
            tmp.write_bytes(b"test")
            self.receive(files=[tmp.name], fileNames={tmp.name: "Note.txt"})
            self.assertFalse(tmp.exists())
        [b] = self.d.batch()
        [f] = b["files"]
        cwd = Path(self.team.get()["chats"][b["cid"]]["cwd"])
        self.assertEqual((cwd / "附件" / f).read_bytes(), b"test")
        self.assertEqual(keep.read_bytes(), b"keep")

    def media(self, **extra):
        stage = self.team.s.root / "接收" / self.binding["version"]
        stage.mkdir(parents=True, exist_ok=True)
        tmp = stage / (str(uuid.uuid4()) + ".jpg")
        tmp.write_bytes(b"synthetic")
        self.receive(text="", files=[tmp.name], mediaProof="a"*64, **extra)

    def test_media_identity_binds_checks_ack_and_send(self):
        self.media()
        job, = self.d.batch()
        for _ in range(3):
            self.d.pump(job["cid"])
        calls = self.pipe.call.call_args_list
        self.assertEqual(sum(c.args == ("send",) for c in calls), 2)
        for c in calls:
            if c.args[0] in ("access", "send"):
                self.assertEqual(c.kwargs["mediaProof"], "a"*64)
                self.assertTrue(c.kwargs["hasMedia"])
                self.assertEqual(c.kwargs["at"], 1000)
        self.assertEqual(self.team.s.get(job["id"])["status"], "飞书已接受")

    def test_changed_media_cannot_block_or_revoke_next_message(self):
        self.media()
        job, = self.d.batch()
        self.receive(message="om_next")
        self.pipe.call.side_effect = lambda op, **kw: (
            dict(ok=None, mediaIssue="changed") if kw.get("hasMedia") else self.call(op, **kw)
        )
        for _ in range(3):
            self.d.pump(job["cid"])
        failed = self.team.s.get(job["id"])
        self.assertEqual((failed["status"], failed["ack"]), ("附件无法访问", "已停止"))
        self.assertNotIn("client", failed)
        self.assertNotIn(job["cid"], self.team.get()["revoked"])
        other, = [b for b in self.d.batch() if b["id"] != job["id"]]
        self.assertEqual(other["status"], "飞书已接受")
        self.assertTrue(all(c.kwargs["message"] == "om_next"
                            for c in self.pipe.call.call_args_list if c.args == ("send",)))

    def test_withdrawn_before_ack_cannot_reach_codex(self):
        self.media()
        job, = self.d.batch()
        self.pipe.call.side_effect = [dict(ok=True), dict(state="已停止", mediaIssue="deleted")]
        self.d.pump(job["cid"])
        row = self.team.s.get(job["id"])
        self.assertEqual(row["status"], "附件无法访问")
        self.assertEqual(row["ack"], "已停止")
        self.assertEqual(row["mediaIssue"], "deleted")
        self.assertNotIn("client", row)
        self.assertFalse(self.d.batch(states=self.d.IN_FLIGHT))

    def test_media_read_errors_back_off_recover_or_stop(self):
        self.media()
        job, = self.d.batch()
        self.pipe.call.side_effect = Unknown()
        with patch("messages.time.time", return_value=500):
            self.d.pump(job["cid"])
            count = self.pipe.call.call_count
            self.d.pump(job["cid"])
            self.assertEqual(self.pipe.call.call_count, count)
        self.assertGreater(self.team.s.get(job["id"])["retryCheckAt"], 500)
        self.pipe.call.side_effect = self.call
        self.d.pump(job["cid"])
        self.assertNotIn("retryCheckAt", self.team.s.get(job["id"]))
        self.d.pump(job["cid"])
        self.assertEqual(self.team.s.get(job["id"])["status"], "飞书已接受")
        self.media(message="om_second")
        self.pipe.call.side_effect = Unknown()
        for moment in range(7):
            with patch("messages.time.time", return_value=600+100*moment):
                self.d.pump(job["cid"])
        failed, = [b for b in self.d.batch() if b["id"] != job["id"]]
        self.assertEqual((failed["status"], failed["ack"]), ("附件无法访问", "已停止"))
        self.assertFalse(self.d.batch(states=self.d.IN_FLIGHT))

    def test_stale_worker_cannot_submit_an_ignored_picture(self):
        self.media()
        job, = self.d.batch()
        def stop(op, **kwargs):
            self.team.s.put(job["id"], dict(job, status="已停止", ack="已停止"))
            return dict(ok=True)
        self.pipe.call.side_effect = stop
        with patch.object(self.team.mockapi, "send", side_effect=AssertionError("submitted")):
            self.d.pump(job["cid"])
        self.assertEqual(self.team.s.get(job["id"])["status"], "已停止")

    def test_initial_withdrawal_never_creates_account_or_hold(self):
        self.pipe.call.side_effect = lambda op, **kwargs: dict(ok=None, mediaIssue="deleted")
        self.media()
        self.media()
        self.pipe.call.assert_called_once()
        self.assertEqual(self.d.batch(), [])
        self.assertFalse(self.team.s.keys("hold:"))
        self.assertEqual(list(self.team.get()["chats"]), ["owner:deputy"])

    def test_media_admission_outage_retries_the_same_event_once(self):
        self.pipe.call.side_effect = Unknown()
        with patch("bridge.time.time", return_value=100):
            self.media()
            self.media()
        self.assertEqual(self.d.batch(), [])
        k, = self.b._media_due
        self.assertEqual(self.b._media_due[k], 104)
        self.assertEqual(list(self.team.get()["chats"]), ["owner:deputy"])
        self.pipe.call.side_effect = self.call
        with patch("bridge.time.time", return_value=105):
            self.b._retry_media()
            self.b._consume()
        self.assertFalse(self.b._media_due)
        self.assertIsNone(self.team.s.get(k))
        job, = self.d.batch()
        self.assertEqual(job["origin"]["mediaProof"], "a"*64)
        self.assertEqual(job["status"], "排队")

    def test_media_admission_timeout_cannot_loop_or_open_a_chat(self):
        self.pipe.call.side_effect = Unknown()
        with patch("bridge.time.time", return_value=100):
            self.media()
        for moment in (105, 125, 190):
            with patch("bridge.time.time", return_value=moment):
                self.b._retry_media()
                self.assertEqual(self.b.inbox.qsize(), 1)
                self.b._consume()
        self.assertFalse(self.b._media_due)
        self.assertTrue(self.b.info("deputy")["mediaWarning"])
        self.assertFalse(self.team.s.keys("hold:"))
        self.assertFalse(self.d.batch())
        self.assertEqual(list(self.team.get()["chats"]), ["owner:deputy"])

    def test_rebinding_discards_pending_verification_without_another_lookup(self):
        self.pipe.call.side_effect = Unknown()
        with patch("bridge.time.time", return_value=100):
            self.media()
        t = self.team.get()
        t["apps"]["deputy"]["version"] = "binding2"
        self.team.save(t)
        self.b._retry_media()
        self.assertFalse(self.b._media_due)
        self.assertTrue(self.b.inbox.empty())
        self.assertFalse(self.d.batch())
        self.assertEqual(self.pipe.call.call_count, 2)

    def test_only_retry_read_checks_and_drop_revoked_during_lookup(self):
        self.pipe.call.side_effect = [Unknown(), {"ok": True, "direct": True}]
        self.receive()
        self.assertEqual(
            [x.args for x in self.pipe.call.call_args_list], [("access",)] * 2
        )
        [b] = self.d.batch()
        self.assertEqual(b["origin"]["at"], self.event["at"])

        def revoke(*args, **kw):
            t = self.team.get()
            t["revoked"].append(b["cid"])
            self.team.save(t)
            return {"ok": True}

        self.pipe.call.side_effect = revoke
        self.receive(message="om_after")
        self.assertEqual(self.d.batch(), [b])
        self.assertEqual(self.b.ack(b), {"state": "已停止"})

    def test_stale_access_result_cannot_revoke_or_send_via_replacement(self):
        self.receive()
        [b] = self.d.batch()
        wrong = dict(b, origin={**b["origin"], "from": "ou_owner"})
        self.assertIsNone(self.b.destination(wrong))
        other = SimpleNamespace(call=Mock())

        def replace(*args, **kw):
            t = self.team.get()
            t["apps"]["deputy"]["version"] = "replacement"
            self.team.save(t)
            self.b.pipes["deputy"] = other
            return {"ok": False}

        self.pipe.call.side_effect = replace
        self.assertFalse(self.b.access(b))
        self.assertNotIn(b["cid"], self.team.get()["revoked"])
        self.assertEqual(self.b.send(b, "Hello", []), ("已停止", []))
        self.assertEqual(self.b.ack(b), {"state": "已停止"})
        other.call.assert_not_called()

    def test_reopening_qr_before_and_after_expiration(self):
        t = self.team.get()
        t["apps"].clear()
        self.team.save(t)
        ready, release, closed = threading.Event(), threading.Event(), threading.Event()

        def pipe(emit):
            def call(cmd, **kw):
                emit(
                    dict(
                        type="qr",
                        image="data:image/png;base64,AA==",
                        seconds=5,
                        expiresAt=15000,
                        avatarPreset=False,
                    )
                )
                ready.set()
                release.wait(5)
                raise Rejected("QR_EXPIRED")

            return SimpleNamespace(call=call, close=closed.set)

        self.b.pipe = pipe
        with patch("bridge.time.time", return_value=10) as clock:
            self.b.start_pair("deputy")
            try:
                self.assertTrue(ready.wait(5))
                first = self.b.info("deputy")
                self.assertEqual(first["qrExpiresAt"], 15000)
                self.assertTrue(first["qr"])
                clock.return_value = 14.9
                self.assertEqual(first["qr"], self.b.info("deputy")["qr"])
                clock.return_value = 15
                expired = self.b.info("deputy")
                self.assertNotIn("qr", expired)
                self.assertTrue(expired["qrExpired"] and expired["waiting"])
            finally:
                release.set()
                self.assertTrue(closed.wait(5))
        self.assertFalse(self.b.info("deputy")["waiting"])
        self.assertEqual(self.b.info("deputy")["state"], "二维码已过期，请重新绑定")
