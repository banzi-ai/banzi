"""No personal data, live credentials, production state or Feishu calls."""

from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from bridge import Bridge, principal
from native import Unknown, key
import plan_reports as reports
from tests import test_horse_plans as horses


PLAN = """**目标与差距** 周日目标是验收 100 份，现有 70 份，尚差 30 份。
**今日行动** 先修复两处错误再提交余下 25 份。
**预计结果** 今天可增加 20 至 24 份，到期预计 90 至 94 份，仍差 6 至 10 份。
**测算依据** 近五次通过率在 80% 至 96%。
**验收与调整** 17:00 验收，少于 20 份就先补齐高频缺项再提。"""
SHARED = "内部说明不外发。\n[banzi-report]\n" + PLAN + "\n[/banzi-report]"


class PlanReports(TestCase):
    def setUp(self):
        f = self.f = horses.HorsePlans()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.object(reports, "is_guest_enabled", return_value=True))
        self.s = f.team.s
        self.mid = f.mid
        self.bridge = Bridge(f.team, f.d)
        self.pipe = self.bind(f.mid, "brook")
        self.central = f.hire("Central", "牛")
        self.hub = self.bind(self.central["member"], "hub")
        self.s.put(
            "plan-report-destination",
            dict(
                mid=self.central["member"],
                pin=reports.destination(f.team.get(), self.central["member"]),
                selection="old",
            ),
        )
        self.commands = 0
        f.d.sender = Mock(return_value=("飞书已接受", ["om_reply"]))
        f.d.ack = None
        f.d.check = Mock(return_value=True)

    def bind(self, mid, tag):
        t = self.f.team.get()
        t["apps"][mid] = dict(
            version=tag,
            principal="on_" + tag,
            app=dict(client_id="cli_" + tag, user_info=dict(open_id="ou_" + tag)),
        )
        t["owners"].append(principal("on_" + tag))
        self.f.team.save(t)
        pipe = Mock()
        pipe.call.return_value = dict(state="飞书已接受", receipt="om_report")
        self.bridge.pipes[mid] = pipe
        self.bridge.status[mid] = dict(state="已连接")
        return pipe

    def add_guest(self, tag="reed", name="Reed", alias="River", **extra):
        t = self.f.team.get()
        uid = principal("on_" + tag)
        who = "ou_" + tag
        cid = uid + ":" + self.mid
        t["people"][uid] = {"name": name, self.mid: who}
        t.setdefault("viewNames", {})[uid] = alias
        t["chats"][cid] = dict(self.f.c, uid=uid, cid=cid, thread="thread-" + tag)
        self.f.team.save(t)
        dm = {
            "chat": "oc_" + tag,
            "from": who,
            "union": "on_" + tag,
            "cid": cid,
            "at": 1200,
            "nameMessage": "om_" + tag,
            **extra,
        }
        self.s.put("dialog:brook:" + key(dm["chat"], who), dm)
        return dm

    def command(self, text, **edits):
        d = self.f.d
        self.commands += 1
        origin = {
            "from": "ou_brook",
            "person": "owner",
            "version": "brook",
            "chat": "oc_owner",
            "message": "om_cmd" + str(self.commands),
            **edits,
        }
        d.accept(self.f.c, origin["message"], text, via="飞书", origin=origin)
        d.pump(self.f.cid)
        self.assertEqual(d.sender.call_count, self.commands)
        return d.sender.call_args.args[1]

    def recipient(self):
        return reports.recipient(self.s, self.f.team.get(), self.mid)

    def answer(self, c, body=PLAN, due="10:00"):
        self.f.d.pump(c["cid"])
        turn = self.f.api.threads[c["thread"]]["turns"][-1]
        turn["items"][-1]["text"] = (
            f"{body}\n[banzi-next {due}]\n<oai-mem-citation>internal"
        )
        self.f.d.pump(c["cid"])

    def wake(self, body=PLAN):
        self.f.tick()
        self.answer(self.f.c, body)
        self.assertEqual(self.f.job()["status"], "完成")

    def flush(self, delta=timedelta()):
        reports.flush(self.bridge, self.f.t0 + delta)
        self.hub.call.assert_not_called()

    def test_each_horse_uses_own_app_even_with_legacy_team_subscription(self):
        lake = self.f.hire("Lake")
        pipe = self.bind(lake["member"], "lake")
        self.wake()
        self.answer(lake)
        self.flush()
        for p, tag in [(self.pipe, "brook"), (pipe, "lake")]:
            p.call.assert_called_once()
            args = p.call.call_args.kwargs
            self.assertEqual(args["to"], "ou_" + tag)
            self.assertEqual(
                args["planOwner"], dict(clientId="cli_" + tag, principal="on_" + tag)
            )
            self.assertIn(tag.title(), args["text"])
            self.assertNotIn("planGuest", args)
        self.assertIsNone(
            reports.recipient(self.s, self.f.team.get(), self.central["member"])
        )

    def test_owner_report_after_restart(self):
        self.wake(PLAN + "\n交付文件：private.txt")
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
        self.assertEqual(args["token"], key(rid)[:32])
        self.assertNotIn("file", args)
        self.assertNotIn("message", args)
        for match in ("Brook", "工作计划", "**预计结果**", "10:00"):
            self.assertIn(match, args["text"])
        for match in ("private.txt", "internal", "banzi-next", "oai-mem-citation"):
            self.assertNotIn(match, args["text"])
        self.assertEqual(self.s.get(rid)["receipt"], "om_report")
        self.assertNotIn("text", self.s.get(rid))
        self.assertEqual(self.s.get(reports.PENDING), [])
        self.f.tick(self.f.t0.replace(hour=10, minute=0))
        self.answer(self.f.c, PLAN.replace("17:00", "18:00"), "tomorrow")
        self.flush()
        self.assertEqual(self.pipe.call.call_count, 2)
        self.assertIn("计划调整", self.pipe.call.call_args.kwargs["text"])
        self.assertNotEqual(self.pipe.call.call_args.kwargs["token"], args["token"])

    def test_unbound_horse_keeps_work_local_without_retroactive_send(self):
        t = self.f.team.get()
        del t["apps"][self.mid]
        self.f.team.save(t)
        self.assertIsNone(self.recipient())
        self.wake()
        self.assertFalse(self.s.get(reports.PENDING))
        new = self.bind(self.mid, "other")
        self.flush()
        self.pipe.call.assert_not_called()
        new.call.assert_not_called()

    def test_cannot_borrow_forecast_from_private_body(self):
        self.add_guest()
        self.command("以后都汇报给River")
        self.wake(PLAN + "\n[banzi-report]\nCheck later.\n[/banzi-report]")
        self.assertTrue(self.f.job()["repair"])
        self.f.tick()
        self.assertEqual(self.f.job()["revision"], "repair")
        self.answer(
            self.f.c, PLAN + "\n[banzi-report]\nStill incomplete.\n[/banzi-report]"
        )
        self.f.tick()
        self.flush()
        self.pipe.call.assert_not_called()
        self.assertEqual(self.f.job()["revision"], "repair")

    def test_waiting_report_is_shared_once_without_requesting_an_action(self):
        self.add_guest()
        self.command("计划汇报给River")
        self.f.tick()
        reason = "缺少结果，无法可靠预测。验收后再判断。"
        self.answer(self.f.c, f"内部资料\n[banzi-report]\n{reason}\n[/banzi-report]", "blocked")
        self.assertNotIn("repair", self.f.job())
        self.f.tick()
        self.flush()
        self.flush()
        self.pipe.call.assert_called_once()
        args = self.pipe.call.call_args.kwargs
        self.assertEqual(args["to"], "ou_reed")
        self.assertIn(reason, args["text"])
        for private in ("内部资料", "计划仍待补充", "banzi-next", "下次复查"):
            self.assertNotIn(private, args["text"])

    def test_waiting_without_shareable_body_never_sends_private_text_or_replans(self):
        self.add_guest()
        self.command("计划汇报给River")
        self.f.tick()
        self.answer(self.f.c, "内部资料，等待审核。", "blocked")
        self.f.tick()
        self.flush()
        self.pipe.call.assert_not_called()
        self.assertNotIn("repair", self.f.job())
        self.assertNotIn("revision", self.f.job())

    def test_teammate_alias_only_sends_shareable_segment(self):
        self.add_guest()
        self.command("计划汇报给River")
        self.assertEqual(self.recipient()["kind"], "guest")
        self.wake(SHARED)
        self.flush()
        self.pipe.call.assert_called_once()
        args = self.pipe.call.call_args.kwargs
        self.assertEqual(args["to"], "ou_reed")
        self.assertEqual(
            args["planGuest"],
            dict(
                clientId="cli_brook",
                principal="on_brook",
                chat="oc_reed",
                message="om_reed",
                at=1200,
            ),
        )
        for k in ("planOwner", "file", "chat", "message"):
            self.assertNotIn(k, args)
        self.assertIn("**预计结果**", args["text"])
        for secret in ("内部说明", "banzi-report", "internal", "banzi-next"):
            self.assertNotIn(secret, args["text"])

    def test_guest_name_and_restore_owner_without_model(self):
        self.add_guest(message="om_exact")
        self.command("计划汇报给Reed")
        self.assertEqual(self.recipient()["message"], "om_exact")
        self.command("计划汇报给班长")
        self.assertEqual(self.recipient()["kind"], "owner")
        self.assertFalse(self.f.api.read(self.f.c)["turns"])
        self.wake()
        self.flush()
        self.assertEqual(self.pipe.call.call_args.kwargs["to"], "ou_brook")

    def test_unknown_ambiguous_and_unverified_names_keep_previous_choice(self):
        self.add_guest()
        self.command("计划汇报给River")
        target = self.recipient()
        self.assertEqual(target["to"], "ou_reed")
        self.add_guest("reed2", "Reed", "Spring")
        for name in ("Reed", "Unknown", "ou_reed2"):
            self.command("计划汇报给" + name)
            self.assertEqual(self.recipient(), target)
        self.assertFalse(self.f.api.read(self.f.c)["turns"])

    def test_switch_or_revoke_cancels_pending_guest_report(self):
        dm = self.add_guest()
        self.command("计划汇报给River")
        self.wake(SHARED)
        (rid,) = self.s.get(reports.PENDING)
        t = self.f.team.get()
        t["revoked"].append(dm["cid"])
        self.f.team.save(t)
        self.assertIsNone(self.recipient())
        self.flush()
        self.assertEqual(self.s.get(rid)["status"], "已停止")
        self.pipe.call.assert_not_called()

    def test_guest_never_receives_unmarked_or_ambiguous_text(self):
        self.add_guest()
        self.command("计划汇报给River")
        self.wake(SHARED)
        b = self.f.job()
        for body in (
            PLAN,
            SHARED + SHARED,
            SHARED.replace("[/banzi-report]", ""),
            SHARED.replace("**预计结果**", "【飞书】"),
            SHARED.replace("**预计结果**", "[banzi-next tomorrow]"),
        ):
            self.assertFalse(
                reports.stage(
                    self.s, self.f.team.get(), self.f.c, dict(b, id="new"), {}, body
                )
            )

    def test_owner_change_cannot_leak_an_earlier_plan(self):
        self.add_guest()
        self.wake()
        self.command("计划汇报给Reed")
        self.flush()
        self.pipe.call.assert_not_called()

    def test_guest_preference_does_not_affect_another_horse(self):
        lake = self.f.hire("Lake")
        pipe = self.bind(lake["member"], "lake")
        self.add_guest()
        self.command("计划汇报给Reed")
        self.wake(SHARED)
        self.answer(lake)
        self.flush()
        self.assertEqual(self.pipe.call.call_args.kwargs["to"], "ou_reed")
        self.assertEqual(pipe.call.call_args.kwargs["to"], "ou_lake")

    def test_only_original_scanner_can_change_report_destination(self):
        dm = self.add_guest()
        d = self.f.d
        # Desktop admits more than one verified owner, but a different
        # account must not reconfigure the original scanner's destination.
        with patch("settings.desktop", return_value=True):
            self.command("计划汇报给River", **{"from": "ou_hub"})
        self.assertEqual(self.recipient()["kind"], "owner")
        guest = self.f.team.get()["chats"][dm["cid"]]
        for c, via, files in [
            (guest, "飞书", []),
            (self.f.c, "web", []),
            (self.f.c, "飞书", ["file"]),
        ]:
            b = dict(via=via, files=files, text="计划汇报给River")
            self.assertFalse(reports.control(d, c, b))
        self.wake(PLAN + "\n计划汇报给River")
        self.assertEqual(self.recipient()["kind"], "owner")
        self.flush()
        self.assertEqual(self.pipe.call.call_args.kwargs["to"], "ou_brook")

    def test_ambiguous_dms_never_select_a_recipient(self):
        self.add_guest()
        self.add_guest(chat="oc_another", message="om_another")
        self.command("计划汇报给Reed")
        self.assertEqual(self.recipient()["kind"], "owner")
        self.assertFalse(self.s.get(reports.pref(self.mid)))

    def test_guest_access_disabled_before_delivery_never_falls_back(self):
        self.add_guest()
        self.command("计划汇报给Reed")
        self.wake(SHARED)
        with patch.object(reports, "is_guest_enabled", return_value=False):
            self.assertIsNone(self.recipient())
            self.flush()
        self.flush()
        self.pipe.call.assert_not_called()

    def test_guest_rebinding_requires_explicit_new_recipient(self):
        self.add_guest()
        self.command("计划汇报给Reed")
        self.wake(SHARED)
        replacement = self.bind(self.mid, "new")
        self.assertIsNone(self.recipient())
        self.flush()
        self.pipe.call.assert_not_called()
        replacement.call.assert_not_called()

    def test_interrupt_ignores_mixed_answers(self):
        self.f.tick()
        self.f.pump()
        turn = self.f.api.threads[self.f.c["thread"]]["turns"][-1]
        turn["items"].append(dict(type="userMessage", clientId="manual", content=[]))
        self.f.answer(raw=PLAN + "\n[banzi-next tomorrow]")
        self.flush()
        self.pipe.call.assert_not_called()

    def test_never_replay_claimed_or_uncertain_job(self):
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.s.put(rid, dict(self.s.get(rid), status="交付中"))
        self.flush()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")
        self.pipe.call.assert_not_called()

    def test_no_resend_when_timeout_or_missing_receipt(self):
        self.wake()
        self.pipe.call.side_effect = Unknown("timeout")
        (rid,) = self.s.get(reports.PENDING)
        self.flush()
        self.flush()
        self.pipe.call.assert_called_once()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")

    def test_pending_offline_reconnect_and_rebinding(self):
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

    def test_never_forward_paused_plan(self):
        self.wake()
        self.f.handle(False)
        self.flush()
        self.f.handle(True)
        self.flush()
        self.pipe.call.assert_not_called()

    def test_feishu_commands_enable_and_disable_without_model(self):
        self.command("关闭计划汇报")
        self.assertIsNone(self.recipient())
        self.command("开启计划汇报")
        self.assertEqual(self.recipient()["kind"], "owner")
        self.assertFalse(self.f.api.read(self.f.c)["turns"])

    def test_no_duplicate_plan_but_new_check_time_counts(self):
        self.wake()
        b = self.f.job()
        state = self.s.get(horses.hp.slot(self.f.c))
        self.assertFalse(
            reports.stage(
                self.s,
                self.f.team.get(),
                self.f.c,
                dict(b, id="follow", follow=True),
                state,
                PLAN,
            )
        )
        state["nextAt"] += 3600
        self.assertTrue(
            reports.stage(
                self.s,
                self.f.team.get(),
                self.f.c,
                dict(b, id="follow", follow=True),
                state,
                PLAN,
            )
        )

    def test_missing_receipt_is_not_a_verified_submission(self):
        self.wake()
        self.pipe.call.return_value = dict(state="飞书已接受")
        (rid,) = self.s.get(reports.PENDING)
        self.flush()
        self.flush()
        self.pipe.call.assert_called_once()
        self.assertEqual(self.s.get(rid)["status"], "回执不明")

    def test_drop_expired_plan(self):
        self.wake()
        (rid,) = self.s.get(reports.PENDING)
        self.flush(timedelta(days=1))
        self.assertFalse(self.s.get(reports.PENDING))
        self.assertEqual(self.s.get(rid)["status"], "已停止")
        self.pipe.call.assert_not_called()
