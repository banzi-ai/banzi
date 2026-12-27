"""Local examples only. No agents, network calls or stored conversations."""

import os
from unittest import TestCase
from unittest.mock import patch

import forecast


class Forecast(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))

    def test_guide_covers_the_decision_and_uncertainty(self):
        prompt = forecast.instructions(False)
        for cue in (
            "日均",
            "贡献",
            "达成率",
            "保守",
            "待批",
            "补差",
            "不编造",
            "复查时间",
        ):
            self.assertIn(cue, prompt)
        self.assertIn("上次预测", forecast.instructions(True))
        with patch.dict(os.environ, BANZI_LANG="en"):
            self.assertIn("incremental", forecast.instructions(False))
            self.assertIn("last forecast", forecast.instructions(True))

    def test_chinese_work_plan(self):
        body = """
        **目标与差距** 周日目标是验收 100 份，现有 70 份，尚差 30 份。
        **今日行动** 先修复两处错误再提交余下 25 份。
        **预计结果** 今天可增加 20 至 24 份，到期预计 90 至 94 份，仍差 6 至 10 份。
        **测算依据** 近五次通过率在 80% 至 96%。
        **验收与调整** 17:00 验收，少于 20 份就先补齐高频缺项再提。
        """
        self.assertEqual(forecast.assess(body), [])

    def test_qualitative_plan_without_headings(self):
        body = (
            "目标是能在离线状态打开预览页。根据昨天的复现记录，"
            "今天先修复资源引用，预计能交付离线版，剩余步骤是兼容性测试。"
            "下午三点用新环境验收，打不开就回退。"
        )
        self.assertEqual(forecast.assess(body), [])

    def test_english_natural_and_multiline_plans(self):
        with patch.dict(os.environ, BANZI_LANG="en"):
            body = (
                "## Target and gap\nFinish the outline by Friday. Two sections remain.\n"
                "**Actions**\nDraft both sections.\n"
                "**Forecast**\nA full draft ready for review by noon.\n"
                "**Basis**\nTwo hours available, one per section.\n"
                "**Review and adjust**\nCheck section coverage at 14:00. Cut optional examples if late."
            )
            self.assertEqual(forecast.assess(body), [])
            self.assertEqual(
                forecast.assess(
                    "Our target is 30 verified items. I will test 10 today. "
                    "Based on last week, I expect 8 passes and a remaining gap of 3. "
                    "Check again at noon and test 4 more if needed."
                ),
                [],
            )

    def test_no_fabricated_numbers_when_evidence_is_missing(self):
        body = (
            "目标是减少返工。目前缺少验收记录，无法预测下降比例。"
            "上午先整理可核查的样例，预计交付一份分类表。"
            "16:00 检查能否逐条回溯，缺项单列。"
        )
        self.assertEqual(forecast.assess(body), [])

    def test_review_only_does_not_count_as_prediction(self):
        body = "目标还差 15 份，今天整理日报，14:30 复查进度。"
        self.assertIn("预计贡献及能否达标", forecast.assess(body))
        self.assertIn("测算依据或缺少的证据", forecast.assess(body))

    def test_waiting_reports_support_event_or_time_based_review(self):
        for report in (
            "目标周五交付。数据未更新，暂无可靠预测。数据更新后再判断。",
            "等待验收结果，预计明日才有反馈，明早复查。",
            "没有合适的补差办法，条件恢复后重新判断。",
            "The review is pending. Reassess once the decision arrives.",
            "No useful action today. Check tomorrow when the report arrives.",
        ):
            with self.subTest(report=report):
                self.assertEqual(forecast.assess(report), [])
        self.assertEqual(forecast.assess("原任务仍在审批，批复时再议。", waiting=True), [])
        self.assertTrue(forecast.assess("", waiting=True))
        self.assertTrue(forecast.assess("待定"))
        self.assertIn("预计贡献及能否达标", forecast.assess("周五目标 20 份。明早复查。"))

    def test_a_plan_can_be_valid_without_new_work(self):
        body = "目标 30 份。按历史通过率预计到期 32 份。周五复查是否达标。"
        self.assertEqual(forecast.assess(body), [])

    def test_no_credit_for_empty_labels_or_schedule(self):
        body = "**目标与差距**\n**今日行动**\n**预计结果**\n待定\n**测算依据**\n**验收与调整**\n[banzi-next 10:00]"
        self.assertEqual(forecast.assess(body), forecast.assess(""))
        self.assertIn(
            "验收时间和标准", forecast.assess("明细待检查\n[banzi-next 10:00]")
        )
        self.assertIn(
            "预计贡献及能否达标",
            forecast.assess("今日计划<oai-mem-citation>预计新增 5 份"),
        )

    def test_known_shortfall_needs_an_incremental_action(self):
        body = "目标 60，先制作样品。按历史均值预计达到 40，仍差 20。17:00 验收。"
        self.assertEqual(forecast.assess(body), ["差额及补差动作"])
        self.assertEqual(forecast.assess(body + "追加一轮可补 10 份，余下待批。"), [])

    def test_numeric_goal_is_not_a_forecast(self):
        body = "目标 60 份，先核对昨日完成清单，预计表现不错。18:00 复查。"
        self.assertIn("预计贡献及能否达标", forecast.assess(body))
        body = "目标 60 份。预计结果：待定\n验收：待定\n依据：暂无\n行动：无"
        self.assertIn("预计贡献及能否达标", forecast.assess(body))

    def test_target_date_is_not_a_review_time(self):
        self.assertIn("验收时间和标准", forecast.assess("目标周五完成\n到时再复核。"))

    def test_revision_is_specific_bounded_and_read_only(self):
        missing = forecast.assess("今日完成验证，下午复核。")
        prompt = forecast.revision(missing + ["untrusted extra input"])
        self.assertNotIn("untrusted extra input", prompt)
        self.assertIn("重点补充", prompt)
        self.assertIn("禁止执行或重做", prompt)
        self.assertIn("仅重拟", forecast.revision([]))
        self.assertNotIn("banzi-next", prompt)
        with patch.dict(os.environ, BANZI_LANG="en"):
            self.assertIn("Do not execute", forecast.revision([]))
            self.assertIn("expected contribution", forecast.revision(missing))
