"""No personal data, live credentials, production state or Feishu calls."""

from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock

from bridge import Bridge, principal
from native import Unknown, key
import plan_reports as reports
from tests import test_horse_plans as horses


class PlanReports(TestCase):
    def setUp(self):
        f = self.f = horses.HorsePlans()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.s = f.team.s
        self.target = f.hire("Central", "牛")
        self.mid = self.target["member"]
        t = f.team.get()
        for mid, tag in [(self.mid, "hub"), (f.mid, "other")]:
            t["apps"][mid] = dict(
                version=tag,
                principal="on_" + tag,
                app=dict(client_id="cli_" + tag, user_info=dict(open_id="ou_" + tag)),
            )
            t["owners"].append(principal("on_" + tag))
        f.team.save(t)
        self.origin = dict(
            version="hub", person="owner", message="om_request", chat="oc_dm"
        )
        self.origin["from"] = "ou_hub"
        self.id = "msg:" + key(self.target["cid"], "飞书", "om_request")
        self.request = dict(
            id=self.id,
            via="飞书",
            cid=self.target["cid"],
            thread=self.target["thread"],
            origin=self.origin,
            status="飞书已接受",
            receipts=["om_ack"],
            files=[],
        )
        self.s.put(self.id, self.request)
        self.bridge = Bridge(f.team, f.d)
        self.pipe = Mock()
        self.pipe.call.return_value = dict(state="飞书已接受", receipt="om_report")
        self.bridge.pipes = {self.mid: self.pipe, f.mid: Mock()}
        self.bridge.status = {mid: dict(state="已连接") for mid in self.bridge.pipes}

    def enroll(self):
        self.assertTrue(reports.subscribe(self.s, self.id))

    def wake(self):
        self.f.tick()
        self.f.pump()
        self.f.answer(
            raw="**Today** Check progress.\n交付文件：private.txt\n[banzi-next 10:00]\n<oai-mem-citation>internal"
        )
        self.assertEqual(self.f.job()["status"], "完成")

    def flush(self, delta=timedelta()):
        reports.flush(self.bridge, self.f.t0 + delta)

    def test_owner_report_from_another_horse_after_restart(self):
        self.enroll()
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.assertEqual(self.s.get(rid)["status"], "排队")
        self.pipe.call.assert_not_called()
        other = Bridge(self.f.team, self.f.d)
        other.pipes = self.bridge.pipes
        other.status = self.bridge.status
        reports.flush(other, self.f.t0)
        self.flush()
        self.pipe.call.assert_called_once()
        args = self.pipe.call.call_args.kwargs
        self.assertEqual(args["to"], "ou_hub")
        self.assertEqual(
            args["planOwner"], dict(clientId="cli_hub", principal="on_hub")
        )
        self.assertEqual(args["token"], key(rid)[:32])
        self.assertNotIn("file", args)
        self.assertNotIn("message", args)
        for match in ("Brook", "工作计划", "**Today**", "10:00"):
            self.assertIn(match, args["text"])
        for match in ("private.txt", "internal", "banzi-next", "oai-mem-citation"):
            self.assertNotIn(match, args["text"])
        self.assertEqual(self.s.get(rid)["receipt"], "om_report")
        self.assertNotIn("text", self.s.get(rid))
        self.assertEqual(self.s.get(reports.PENDING), [])
        self.bridge.pipes[self.f.mid].call.assert_not_called()
        self.f.tick(self.f.t0.replace(hour=10, minute=0))
        self.f.pump()
        self.f.answer("tomorrow")
        self.flush()
        self.assertEqual(self.pipe.call.call_count, 2)
        self.assertIn("计划调整", self.pipe.call.call_args.kwargs["text"])
        self.assertNotEqual(self.pipe.call.call_args.kwargs["token"], args["token"])

    def test_reject_non_owner_or_wrong_binding(self):
        for other in [
            dict(via="web"),
            dict(status="已提交"),
            dict(receipts=[]),
            dict(files=["file"]),
            dict(thread="new"),
            *(
                dict(origin={**self.origin, **x})
                for x in (
                    {"from": "ou_other"},
                    {"person": "guest"},
                    {"version": "new"},
                    {"message": "om_forged"},
                )
            ),
        ]:
            self.s.put(self.id, {**self.request, **other})
            self.assertFalse(reports.subscribe(self.s, self.id))
        self.assertIsNone(self.s.get(reports.ROUTE))

    def test_no_retroactive_send_or_activation_from_old_job(self):
        self.f.tick()
        self.enroll()
        self.f.pump()
        self.f.answer("tomorrow")
        self.flush()
        self.pipe.call.assert_not_called()

    def test_interrupt_ignores_mixed_answers(self):
        self.enroll()
        self.f.tick()
        self.f.pump()
        turn = self.f.api.threads[self.f.c["thread"]]["turns"][-1]
        turn["items"].append(dict(type="userMessage", clientId="manual", content=[]))
        self.f.answer()
        self.flush()
        self.pipe.call.assert_not_called()

    def test_never_replay_claimed_or_uncertain_job(self):
        self.enroll()
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.s.put(rid, dict(self.s.get(rid), status="交付中"))
        self.flush()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")
        self.pipe.call.assert_not_called()

    def test_no_resend_when_timeout_or_missing_receipt(self):
        self.enroll()
        self.wake()
        self.pipe.call.side_effect = Unknown("timeout")
        (rid,) = self.s.get(reports.PENDING)
        self.flush()
        self.flush()
        self.pipe.call.assert_called_once()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")

    def test_pending_offline_reconnect_and_rebinding(self):
        self.enroll()
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.bridge.status[self.mid]["state"] = "连接中"
        self.flush()
        self.assertEqual(self.s.get(rid)["status"], "排队")
        self.bridge.status[self.mid]["state"] = "已连接"
        t = self.f.team.get()
        t["apps"][self.mid]["version"] = "replacement"
        self.f.team.save(t)
        self.flush()
        self.assertEqual(self.s.get(rid)["status"], "已停止")
        self.pipe.call.assert_not_called()

    def test_never_forward_paused_or_expired_plan(self):
        self.enroll()
        self.wake()
        self.f.handle(False)
        self.flush()
        self.f.handle(True)
        self.flush(timedelta(days=1))
        self.pipe.call.assert_not_called()

    def test_feishu_commands_enable_and_disable_without_model(self):
        d = self.f.d
        d.sender = Mock(return_value=("飞书已接受", ["om_reply"]))
        d.ack = None
        d.check = Mock(return_value=True)
        for code, text in enumerate(["开启计划汇报", "关闭计划汇报"]):
            origin = dict(self.origin, message="om_cmd" + str(code))
            d.accept(self.target, origin["message"], text, via="飞书", origin=origin)
            d.pump(self.target["cid"])
            self.assertEqual(bool(self.s.get(reports.ROUTE)), code == 0)
        self.assertEqual(d.sender.call_count, 2)
        self.assertEqual(self.f.api.read(self.target)["turns"], [])

    def test_no_duplicate_plan_but_new_check_time_counts(self):
        self.enroll()
        self.wake()
        b = self.f.job()
        state = self.s.get(horses.hp.slot(self.f.c))
        self.assertEqual(
            reports.stage(
                self.s,
                self.f.team.get(),
                self.f.c,
                dict(b, id="follow", follow=True),
                state,
                "**Today** Check progress.",
            ),
            {},
        )
        state["nextAt"] += 3600
        self.assertTrue(
            reports.stage(
                self.s,
                self.f.team.get(),
                self.f.c,
                dict(b, id="follow", follow=True),
                state,
                "**Today** Check progress.",
            )
        )

    def test_no_redirect_to_a_second_confirmed_scanner(self):
        self.enroll()
        origin = {
            "from": "ou_other",
            "chat": "oc_2",
            "message": "om_2",
            "person": "owner",
            "version": "other",
        }
        other = dict(
            self.request,
            cid=self.f.cid,
            thread=self.f.c["thread"],
            origin=origin,
            id="msg:" + key(self.f.cid, "飞书", "om_2"),
        )
        self.s.put(other["id"], other)
        self.assertFalse(reports.subscribe(self.s, other["id"]))
        self.assertEqual(self.s.get(reports.ROUTE)["mid"], self.mid)

    def test_missing_receipt_is_not_a_verified_submission(self):
        self.enroll()
        self.wake()
        self.pipe.call.return_value = dict(state="飞书已接受")
        (rid,) = self.s.get(reports.PENDING)
        self.flush()
        self.flush()
        self.pipe.call.assert_called_once()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")

    def test_drop_expired_plan(self):
        self.enroll()
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.f.tick(self.f.t0.replace(hour=10, minute=0))
        self.f.pump()
        self.f.answer(raw="**Today** Check progress.\n[banzi-next tomorrow]")
        self.assertEqual(len(self.s.get(reports.PENDING)), 2)
        self.flush(timedelta(days=1))
        self.assertFalse(self.s.get(reports.PENDING))
        self.assertEqual(self.s.get(rid)["status"], "已停止")
        self.pipe.call.assert_not_called()
