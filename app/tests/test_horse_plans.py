"""Synthetic members, temporary databases and in-process transports only."""

from datetime import datetime, timedelta
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import horse_plans as hp
import messages
import operations
import reviews
from demo import make_demo
from native import Busy, Rejected, Unknown
from site_app import App, owner_chat_key


class HorsePlans(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        self.enterContext(patch("settings.desktop", return_value=False))
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.team = t = make_demo(Path(tmp).resolve() / "BanziCommunity")
        self.addCleanup(t.s.db.close)
        self.app = App(t, 0)
        self.d = self.app.d
        self.c = self.hire("Brook")
        self.cid = self.c["cid"]
        self.mid = self.c["member"]
        self.api = t.api
        self.api.writers = {}
        self.api.send_collaboration = Mock(side_effect=self.api.send)
        self.d.sender = Mock(side_effect=AssertionError)
        self.t0 = datetime(2026, 3, 2, 8, 30)
        self.clock = self.enterContext(patch.object(hp, "datetime", wraps=datetime))
        self.clock.now.return_value = self.t0
        t.demo = self.app.demo = False

    def hire(self, name, kind="马"):
        avatar = next(x["no"] for x in self.team.avatars if x["kind"] == kind)
        mid = self.team.hire(
            dict(
                name=name,
                role="Planner",
                duty="Review examples",
                kind=kind,
                model="demo",
                effort="medium",
                avatar=avatar,
            )
        )
        return self.team.get()["chats"]["owner:" + mid]

    def tick(self, now=None):
        if now:
            self.clock.now.return_value = now
        hp.tick(self.d)

    def job(self):
        return self.team.s.get(self.team.s.get(hp.slot(self.c))["job"])

    def handle(self, on, **other):
        args = dict(
            mid=self.mid, enabled=on, ownerChatKey=owner_chat_key(self.mid, self.c)
        )
        args.update(other)
        return self.app.handle("owner", "autonomy", args)["autonomy"]

    def pump(self):
        self.d.pump(self.cid)

    def answer(self, value="10:00", raw=None):
        turn = self.api.threads[self.c["thread"]]["turns"][-1]
        turn["items"][-1]["text"] = (
            raw
            if raw is not None
            else (
                "Reviewed evidence. Target 30, remaining 10. I will test 10 today. "
                "Based on last week, I expect 8 passes and a remaining gap of 2. "
                "Check at 16:00 and test 4 more if needed.\n[banzi-next " + value + "]"
            )
        )
        self.pump()

    def test_day_week_and_followup_survive_restart(self):
        self.tick()
        self.assertEqual(len(self.d.batch()), 1)
        self.assertIn("本周计划", self.job()["text"])
        self.pump()
        self.assertEqual(hp.info(self.team, self.c)["status"], "working")
        self.d = messages.Dispatcher(self.team)
        self.tick()
        self.answer()
        due = self.t0.replace(hour=10, minute=0)
        self.assertEqual(hp.info(self.team, self.c)["nextAt"], int(due.timestamp()))
        self.tick(due - timedelta(seconds=1))
        self.assertEqual(len(self.d.batch()), 1)
        self.tick(due)
        self.tick()
        self.assertEqual(len(self.d.batch()), 2)
        self.assertIn("日内复查", self.job()["text"])
        self.assertNotIn("本周计划", self.job()["text"])
        self.pump()
        self.answer("tomorrow")
        self.tick()
        self.assertEqual(self.api.send_collaboration.call_count, 2)
        self.assertEqual(hp.info(self.team, self.c)["status"], "done")
        self.assertTrue(all(b["thread"] == self.c["thread"] for b in self.d.batch()))
        body = str(self.d.history(self.c))
        self.assertNotIn("banzi-next", body)
        self.assertIn("Reviewed evidence", body)
        self.tick(self.t0 + timedelta(days=1))
        self.assertNotIn("本周计划", self.job()["text"])
        self.pump()
        self.answer("blocked")
        self.tick(self.t0 + timedelta(days=8))
        self.assertIn("本周计划", self.job()["text"])
        self.assertEqual(len(self.d.batch()), 4)

    def test_demo_ox_and_guest_do_not_run(self):
        self.team.demo = True
        self.tick()
        self.assertFalse(self.d.batch())
        self.team.demo = False
        self.hire("Reed", "牛")
        second = self.hire("Lake")
        t = self.team.get()
        uid = "a" * 64
        cid = uid + ":" + self.mid
        t["chats"][cid] = dict(self.c, uid=uid, cid=cid, thread="guest")
        self.team.save(t)
        self.tick()
        self.assertEqual({b["cid"] for b in self.d.batch()}, {self.cid, second["cid"]})
        self.pump()
        self.answer("blocked")
        self.d.sender.assert_not_called()

    def test_profile_exposes_progress_only_for_owner_horse(self):
        self.hire("Reed", "牛")
        self.app.roles = ("owner", "management")

        def progress(role):
            return {
                row["id"]: row["autonomy"]["status"]
                for row in self.app.handle(role, "members", {})["rows"]
                if "autonomy" in row
            }

        self.assertEqual(progress("owner"), {self.mid: "waiting"})
        self.handle(False)
        self.assertEqual(progress("owner"), {self.mid: "paused"})
        self.assertFalse(progress("management"))
        self.app.demo = True
        self.assertFalse(progress("owner"))

    def test_controls_require_exact_owner_and_never_grant_authority_to_a_message(self):
        for args in (
            {"enabled": 1},
            {"enabled": True, "ownerChatKey": "unrelated"},
            {"enabled": True, "extra": 1},
        ):
            with self.assertRaises(Rejected):
                self.handle(args.pop("enabled"), **args)
        self.app.roles = ("owner", "management")
        with self.assertRaises(Rejected):
            self.app.handle(
                "management",
                "autonomy",
                dict(
                    mid=self.mid,
                    enabled=True,
                    ownerChatKey=owner_chat_key(self.mid, self.c),
                ),
            )
        with self.assertRaises(Rejected):
            self.d.accept(self.c, "manual", "x", via=hp.VIA)
        self.assertFalse(self.handle(False)["enabled"])
        self.tick()
        self.assertFalse(self.d.batch())
        self.handle(True)
        self.tick()
        self.handle(False)
        self.pump()
        self.assertEqual(self.job()["status"], "已停止")
        self.handle(True)
        self.tick()
        self.pump()
        self.answer("paused")
        self.assertFalse(hp.info(self.team, self.c)["enabled"])
        self.assertNotEqual(self.handle(True)["status"], "paused")
        self.tick()
        self.assertEqual(self.api.send_collaboration.call_count, 1)

    def test_pause_during_work_keeps_receipt(self):
        self.tick()
        self.pump()
        self.handle(False)
        self.answer("tomorrow")
        self.tick(self.t0 + timedelta(days=1))
        self.assertEqual(self.job()["status"], "完成")
        self.assertEqual(hp.info(self.team, self.c)["status"], "paused")
        self.assertEqual(self.api.send_collaboration.call_count, 1)

    def test_no_stale_day_or_reassigned_job(self):
        self.tick()
        self.tick(self.t0 + timedelta(days=1))
        self.pump()
        self.api.send_collaboration.assert_not_called()
        self.tick()
        t = self.team.get()
        t["members"][self.mid]["kind"] = "牛"
        self.team.save(t)
        self.pump()
        self.api.send_collaboration.assert_not_called()

    def test_sent_job_never_overwritten_when_goal_changes(self):
        self.tick()
        self.pump()
        original = self.job()
        t = self.team.get()
        t["members"][self.mid]["duty"] = "Different"
        self.team.save(t)
        self.pump()
        self.tick()
        self.assertEqual(self.job()["turn"], original["turn"])
        self.assertEqual(len(self.d.batch()), 1)
        self.assertEqual(self.job()["status"], "已停止")

    def test_busy_defers_without_steering_or_holding_queue(self):
        self.api.writers[self.c["thread"]] = True
        self.tick()
        self.assertFalse(self.d.batch())
        self.api.writers.clear()
        self.api.send_collaboration.side_effect = Busy()
        self.tick()
        with patch("messages.time.time", return_value=self.t0.timestamp()):
            self.pump()
        self.assertFalse(self.d.batch(states=self.d.IN_FLIGHT))
        self.api.send_collaboration.side_effect = self.api.send
        self.tick(self.t0 + timedelta(minutes=3))
        self.pump()
        self.answer("tomorrow")
        self.assertEqual(len(self.api.read(self.c)["turns"]), 1)

    def test_user_priority_no_batching(self):
        self.tick()
        self.d.accept(self.c, "user", "Manual")
        self.pump()
        self.api.send_collaboration.assert_not_called()
        self.assertEqual(len(self.api.read(self.c)["turns"]), 1)
        self.pump()
        self.answer("blocked")
        self.assertEqual(len(self.api.read(self.c)["turns"]), 2)
        self.assertEqual(hp.info(self.team, self.c)["status"], "blocked")

    def test_late_receipt_is_checked_without_resubmission(self):
        self.api.send_collaboration.side_effect = Unknown()
        self.tick()
        self.pump()
        with patch("messages.time.time", return_value=self.t0.timestamp() + 610):
            self.pump()
        b = self.job()
        self.assertEqual(b["status"], "回执不明")
        self.api.send({}, self.c, [{"type": "text", "text": "receipt"}], b["client"])
        self.tick(self.t0 + timedelta(minutes=21))
        self.answer("tomorrow")
        self.assertEqual(self.job()["status"], "完成")
        self.assertEqual(self.api.send_collaboration.call_count, 1)

    def test_steered_turn_cannot_schedule_from_user_response(self):
        self.tick()
        self.pump()
        items = self.api.threads[self.c["thread"]]["turns"][-1]["items"]
        items.insert(1, dict(type="userMessage", clientId="other", content=[]))
        self.answer()
        self.assertEqual(hp.info(self.team, self.c)["status"], "blocked")
        self.tick(self.t0 + timedelta(hours=4))
        self.assertEqual(len(self.d.batch()), 1)

    def test_no_control_from_empty_invalid_or_extra_input(self):
        self.tick()
        self.pump()
        self.answer(raw="Result\n[banzi-next 09:00]\n[banzi-next 20:00]")
        self.assertEqual(hp.info(self.team, self.c)["status"], "failed")
        self.tick(self.t0 + timedelta(hours=3))
        self.assertEqual(len(self.d.batch()), 1)
        self.assertFalse(hp.NEXT.fullmatch("[banzi-next 25:00]"))

    def legacy(self, marker="10:00"):
        self.tick()
        self.pump()
        self.answer(marker)
        state = self.team.s.get(hp.slot(self.c))
        state.pop("forecastDay")
        job = self.job()
        job.pop("forecast")
        self.team.s.put_many({hp.slot(self.c): state, job["id"]: job})

    def test_previous_plan_revised_once_preserves_existing_follow_up(self):
        self.legacy()
        self.tick()
        self.assertEqual(self.job()["revision"], "refresh")
        self.assertIn("禁止执行", self.job()["text"])
        self.assertIn("10:00", self.job()["text"])
        self.pump()
        self.answer("tomorrow")
        self.d = messages.Dispatcher(self.team)
        self.tick()
        self.assertEqual(len(self.d.batch()), 2)
        self.tick(self.t0.replace(hour=10, minute=0))
        self.assertNotIn("revision", self.job())
        self.assertEqual(len(self.d.batch()), 3)

    def test_one_repair_only_for_incomplete_plan_with_busy_and_restart(self):
        self.legacy("tomorrow")
        self.tick()
        self.assertEqual(self.job()["revision"], "refresh")
        self.pump()
        self.answer(raw="I checked yesterday.\n[banzi-next tomorrow]")
        self.tick()
        self.assertEqual(self.job()["revision"], "repair")
        self.assertIn("重点补充", self.job()["text"])
        self.api.send_collaboration.side_effect = Busy()
        with patch("messages.time.time", return_value=self.t0.timestamp()):
            self.pump()
        self.d = messages.Dispatcher(self.team)
        self.api.send_collaboration.side_effect = self.api.send
        self.tick(self.t0 + timedelta(minutes=3))
        self.assertEqual(self.job()["revision"], "repair")
        self.pump()
        self.answer(raw="Not enough.\n[banzi-next tomorrow]")
        self.tick()
        self.assertEqual(len(self.d.batch()), 3)
        self.assertEqual(len(self.api.read(self.c)["turns"]), 3)

    def test_waiting_does_not_force_an_action_or_an_extra_revision(self):
        self.tick()
        prompt = self.job()["text"]
        self.assertIn("既有预约和回执", prompt)
        self.assertIn("本次唤醒不增加授权", prompt)
        self.assertNotIn("立即推进至少一步", prompt)
        self.assertNotIn("先完成能落地的草案", prompt)
        self.assertIn("没有合适动作", prompt)
        self.pump()
        self.answer(raw="验收记录还没出，无法预测。等记录更新再判断。\n[banzi-next blocked]")
        self.assertNotIn("repair", self.job())
        self.assertEqual(hp.info(self.team, self.c)["status"], "blocked")
        self.d = messages.Dispatcher(self.team)
        for minute in (0, 15, 120, 800):
            self.tick(self.t0 + timedelta(minutes=minute))
        self.assertEqual(len(self.d.batch()), 1)
        self.tick(self.t0 + timedelta(days=1))
        self.assertEqual(len(self.d.batch()), 2)
        self.assertFalse(self.job()["follow"])
        self.assertNotIn("revision", self.job())

    def test_old_waiting_plan_ignores_stale_repair_and_refresh(self):
        self.legacy("blocked")
        job = self.job()
        self.team.s.put(job["id"], dict(job, repair=["具体行动"]))
        self.tick()
        self.assertEqual(len(self.d.batch()), 1)
        self.team.s.put(job["id"], job)
        self.tick(self.t0 + timedelta(hours=4))
        self.assertEqual(len(self.d.batch()), 1)

    def test_waiting_during_edit_cancels_unproductive_follow_up(self):
        self.legacy()
        self.tick()
        self.assertEqual(self.job()["revision"], "refresh")
        self.pump()
        self.answer(raw="审批尚未完成，今天不会有结果。审批完成后再评估。\n[banzi-next blocked]")
        self.assertEqual(hp.info(self.team, self.c)["status"], "blocked")
        self.assertNotIn("nextAt", self.team.s.get(hp.slot(self.c)))
        self.tick(self.t0.replace(hour=10, minute=0))
        self.assertEqual(len(self.d.batch()), 2)

    def test_specific_evidence_due_today_keeps_one_approved_review(self):
        self.tick()
        self.pump()
        self.answer(raw="数据尚未同步，暂无可靠预测。10:00 复查新报表。\n[banzi-next 10:00]")
        self.tick()
        self.assertEqual(len(self.d.batch()), 1)
        self.assertEqual(hp.info(self.team, self.c)["status"], "scheduled")
        self.tick(self.t0.replace(hour=10, minute=0))
        self.assertTrue(self.job()["follow"])
        self.assertNotIn("revision", self.job())
        self.pump()
        self.answer(raw="报表还没有更新。等待恢复后再判断。\n[banzi-next blocked]")
        self.tick(self.t0.replace(hour=18, minute=0))
        self.assertEqual(len(self.d.batch()), 2)

    def test_paused_old_plan_and_busy_user_receive_no_refresh(self):
        self.legacy("tomorrow")
        self.api.writers[self.c["thread"]] = True
        self.tick()
        self.api.writers.clear()
        self.handle(False)
        self.tick()
        self.assertEqual(len(self.d.batch()), 1)

    def test_forecast_not_repaired_after_manual_steer_or_if_no_goal(self):
        self.tick()
        self.pump()
        self.answer(raw="暂无有效目标。\n[banzi-next blocked]")
        self.tick()
        self.assertEqual(len(self.d.batch()), 1)

    def test_failed_revision_does_not_erase_due_check(self):
        self.legacy()
        self.tick()
        self.assertEqual(self.job()["revision"], "refresh")
        self.pump()
        self.answer(raw="Malformed revision")
        self.assertEqual(self.job()["status"], "明确失败")
        self.tick(self.t0.replace(hour=10, minute=0))
        self.assertNotIn("revision", self.job())
        self.assertTrue(self.job()["follow"])
        self.assertEqual(len(self.d.batch()), 3)

    def test_managed_owner_not_marked_done_by_template_collector(self):
        self.tick()
        folder = Path(self.c["cwd"]) / "工作记录"
        p = folder / "2026-03-02.md"
        p.write_text("任务：完成核对。\n", encoding="utf8")
        t = self.team.get()
        t["members"][self.mid]["created"] = "2026-03-02"
        t["chats"][self.cid]["since"] = "2026-03-02"
        self.team.save(t)
        next_day = (self.t0 + timedelta(days=1)).date()
        reviews.collect(self.team, next_day)
        self.assertNotIn("复盘", p.read_text("utf8"))
        self.assertFalse(
            [x for x in operations.pending(self.team, next_day) if x["cid"] == self.cid]
        )

    def test_shutdown_and_closed_update_gate_do_not_admit(self):
        stop = Mock()
        stop.wait.return_value = False
        stop.is_set.return_value = False
        gate = Mock()
        gate.enter.return_value = False
        hp.serve(self.d, stop, gate)
        self.assertFalse(self.d.batch())
        gate.leave.assert_not_called()
