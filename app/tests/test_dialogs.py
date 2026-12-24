"""Synthetic traffic only. Verify routing, delivery and access, including restart."""

from pathlib import Path
import threading
import time
from unittest import TestCase
from unittest.mock import patch

import dialogs
from messages import file_ok
from native import Rejected
from tests import test_dispatcher2 as base


WINTER = "按上面的建议修改冬季活动材料"
LINK = "https://docs.example.invalid/wiki/spring?from=share"
SPRING = "另外这是春季活动的方案 用同样的规格继续做全套"


class Dialogs(TestCase):
    setUp = base.DispatcherTest.setUp
    start_dispatcher = base.DispatcherTest.start_dispatcher
    pipe = base.DispatcherTest.pipe
    receive = base.DispatcherTest.receive
    pump = base.DispatcherTest.pump
    current = base.DispatcherTest.current
    finish = base.DispatcherTest.finish
    sent = base.DispatcherTest.sent

    def send(self, n, text, who="A", **extra):
        c = self.receive(n, text, who, **extra)
        self.pump(c)
        return c

    def children(self, c):
        return dialogs.all_chats(self.team, c)[1:]

    def test_classify_busy_separate_and_reply_fast_first(self):
        c = self.send(1, "帮我分析本月的办公开支")
        with patch(
            "banzi_inference.infer", return_value={"action": "new", "index": 0}
        ) as infer:
            self.send(2, "本周新增多少订阅")
        self.assertEqual(
            infer.call_args.args[2]["dialogs"][0]["recent"], ["帮我分析本月的办公开支"]
        )
        (child,) = self.children(c)
        self.assertNotEqual(child["thread"], c["thread"])
        self.assertEqual(child["cwd"], c["cwd"])
        self.assertEqual([s["text"] for s in self.sent()], ["收到", "收到"])
        self.finish(child, "订阅已核对")
        self.assertEqual(self.current(c)["status"], "inProgress")
        self.assertEqual(self.sent()[-1]["message"], "om_2")
        self.assertIn("订阅已核对", self.sent()[-1]["text"])
        self.start_dispatcher()
        self.finish(c, "开支已核对")
        self.assertEqual(self.sent()[-1]["message"], "om_1")
        self.assertEqual(len(self.sent()), 4)
        self.send(2, "本周新增多少订阅")
        self.assertEqual(len(self.sent()), 4)
        self.assertEqual(len(self.children(c)), 1)
        self.assertEqual(self.team.get()["chats"][c["cid"]], c)

    def test_reply_to_ack_body_and_seed_after_restart(self):
        c = self.send(1, "分析会议数据")
        ack = self.sent()[0]
        self.assertEqual(ack["message"], "om_1")
        (child,) = self.children(self.send(2, "另开一个对话，看看本周订阅"))
        self.finish(child, "先交订阅")
        child_receipt = self.d.batch(c["cid"])[-1]["receipts"][0]
        self.start_dispatcher()
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(3, "按地区拆开", parent_id="om_receipt1")
            self.assertEqual(self.log[-1][1]["threadId"], c["thread"])
            self.send(4, "按渠道拆开", parent_id=child_receipt, root_id="om_1")
            self.assertEqual(self.log[-1][1]["threadId"], child["thread"])
            self.send(5, "加上昨日", parent_id="om_1")
            self.assertEqual(self.log[-1][1]["threadId"], c["thread"])
        other = self.send(6, "按渠道拆开", who="B", parent_id="om_2")
        self.assertNotEqual(other["thread"], child["thread"])
        self.assertFalse(self.children(other))

    def test_ordinary_followup_and_inference_timeout_keep_context(self):
        c = self.send(1, "汇总会议数据")
        with patch("banzi_inference.infer", return_value=None):
            self.send(2, "另外按地区拆开")
        self.assertFalse(self.children(c))
        self.assertEqual(self.log[-1][0], "turn/steer")
        self.finish(c, "表格")
        self.assertEqual([r["text"] for r in self.sent()], ["收到", "收到", "表格"])

    def check_separate_project(self, c, request, who="A"):
        with patch("banzi_inference.infer", return_value=None) as infer:
            self.send(2, request, who=who)
        children = self.children(c)
        self.assertEqual(len(children), 1)
        infer.assert_not_called()
        child = children[0]
        self.assertNotEqual(c["thread"], child["thread"])
        self.assertNotIn("春季活动", str(self.current(c)))
        self.assertNotIn(LINK, str(self.current(c)))
        text = self.current(child)["items"][0]["content"][0]["text"]
        self.assertIn(request, text)
        self.assertNotIn(WINTER, text)
        titles = {r["key"]: r["title"] for r in self.d.dialogs.listing(c)}
        member = self.team.get()["members"]["deputy"]
        for title in (
            titles[child["dialog"]],
            dialogs.codex_name(self.team, member, child),
        ):
            self.assertIn("春季活动", title)
            self.assertNotIn("https", title)
            self.assertNotIn("from=share", title)
        self.finish(child, "春季方案已完成")
        self.assertEqual(self.sent()[-1]["message"], "om_2")

    def test_linked_project_in_same_batch(self):
        c = self.receive(1, WINTER)
        self.check_separate_project(c, LINK + " " + SPRING)
        self.assertEqual(self.current(c)["status"], "inProgress")

    def test_owner_linked_project_while_busy(self):
        c = self.send(1, WINTER, who="owner")
        self.check_separate_project(c, LINK + "\n" + SPRING, who="owner")
        self.assertEqual(self.current(c)["status"], "inProgress")
        self.finish(c, "冬季材料已修改")
        self.assertEqual(self.sent()[-1]["message"], "om_1")

    def test_linked_project_after_completion(self):
        c = self.send(1, WINTER)
        self.finish(c, "冬季材料已修改")
        self.start_dispatcher()
        self.check_separate_project(c, LINK + " " + SPRING)
        self.assertEqual(len(self.team.mockapi.read(c)["turns"]), 1)

    def test_named_project_without_link(self):
        c = self.send(1, WINTER)
        self.check_separate_project(
            c, "另外这是《春季活动》的资料，按同样规格继续做全套"
        )
        self.assertEqual(self.current(c)["status"], "inProgress")

    def test_linked_project_redelivery_after_restart(self):
        c = self.send(1, WINTER)
        request = LINK + " " + SPRING
        self.check_separate_project(c, request)
        (child,) = self.children(c)
        before = len(self.log)
        self.start_dispatcher()
        self.send(2, request)
        self.assertEqual(len(self.log), before)
        self.assertEqual(self.children(c), [child])
        self.assertEqual(len(self.team.mockapi.read(child)["turns"]), 1)
        self.finish(c, "冬季材料已修改")
        self.assertEqual([s["message"] for s in self.sent()[2:]], ["om_2", "om_1"])

    def test_separate_project_without_link_or_inference(self):
        c = self.send(1, WINTER)
        with patch("banzi_inference.infer", return_value=None) as infer:
            self.send(2, "另一个项目，帮我拟一份夏季活动方案")
        children = self.children(c)
        self.assertEqual(len(children), 1)
        infer.assert_not_called()
        self.assertIn("夏季活动", str(self.current(children[0])))
        self.assertNotIn("夏季活动", str(self.current(c)))

    def test_same_document_shared_again_keeps_context(self):
        c = self.send(1, LINK + " 整理这份材料")
        with patch("banzi_inference.infer", return_value=None):
            self.send(2, LINK.replace("from=share", "from=copy") + " " + SPRING)
            self.send(3, LINK + " " + SPRING)
        self.assertFalse(self.children(c))
        self.assertEqual(len(self.current(c)["items"]), 3)

    def test_linked_supplement_keeps_context(self):
        c = self.send(1, WINTER)
        with patch("banzi_inference.infer", return_value=None):
            self.send(2, LINK + " 另外这是补充资料，按上面的建议继续修改")
        self.assertFalse(self.children(c))
        self.assertIn(LINK, str(self.current(c)))

    def test_same_subject_different_material_keeps_context(self):
        c = self.send(1, "先做《春季活动》的海报")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(2, LINK + " " + SPRING)
        self.assertFalse(self.children(c))
        self.assertEqual(self.log[-1][0], "turn/steer")

    def test_linked_brief_does_not_leak_link_or_credentials(self):
        for private in ("api_key=example", "Bearer example"):
            msg = "另一个项目，" + LINK + " " + private + " 先检查接口"
            self.assertFalse(dialogs._new_topic(msg))
        c = self.send(1, WINTER)
        long_link = LINK + "&utm_source=" + "x" * 180
        self.check_separate_project(c, long_link + " " + SPRING)
        (child,) = self.children(c)
        entry = dialogs._data(self.team, c)[child["dialog"]]
        self.assertNotIn("https", str(entry))
        self.assertIn("春季活动", entry["recent"][0])

    def test_no_forced_split_for_status_question_or_dependent_message(self):
        for body in (
            "另外这是春季活动的资料，做完了吗",
            "另一个问题，这个怎么改",
            "另一个项目，按照前一个的格式写方案",
            "另外这是春季活动的资料，改成按上面说的做",
            "另外这是春季活动的资料，整理好后发给我",
        ):
            with self.subTest(body=body):
                self.assertFalse(dialogs._new_topic(LINK + " " + body))

    def test_linked_brief_with_no_space_and_distinct_resource_ids(self):
        c = self.send(1, LINK.split("?")[0] + "?id=1 整理冬季活动资料")
        self.check_separate_project(c, LINK + "&id=2" + SPRING)

    def test_linked_project_preserves_quoted_thread(self):
        c = self.send(1, WINTER)
        (child,) = self.children(self.send(2, "新开个对话，核对排期"))
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(3, LINK + " " + SPRING, parent_id="om_1")
        self.assertEqual(self.children(c), [child])
        self.assertIn(LINK, str(self.current(c)))
        self.assertNotIn(LINK, str(self.current(child)))

    def test_linked_project_preserves_manual_web_target(self):
        c = self.app.owner("deputy")
        child = dialogs.create(self.team, c, "活动策划")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            for i, text in enumerate((WINTER, LINK + " " + SPRING)):
                self.app.handle(
                    "owner",
                    "post",
                    dict(
                        mid="deputy",
                        dialog=child["dialog"],
                        text=text,
                        files=[],
                        id=str(i),
                    ),
                )
                self.pump(c)
        self.assertEqual(self.children(c), [child])
        self.assertEqual(len(self.current(child)["items"]), 2)
        self.assertIn(LINK, str(self.current(child)))

    def test_doubt_waits_for_selection_without_resend(self):
        c = self.send(1, "昨日会议")
        self.send(2, "新开个对话，今天排期")
        before = len(self.current(c)["items"])
        self.send(3, "按地区拆开")
        self.assertIn("昨日会议", self.sent()[-1]["text"])
        self.assertEqual(len(self.current(c)["items"]), before)
        self.start_dispatcher()
        self.send(4, "昨日会议")
        self.assertEqual(len(self.current(c)["items"]), before + 1)
        self.assertIn("按地区拆开", self.current(c)["items"][-1]["content"][0]["text"])
        self.pump(c)
        self.assertEqual(len(self.current(c)["items"]), before + 1)

    def test_new_thread_stays_active_after_previous_reply(self):
        c = self.send(1, "昨日会议")
        (child,) = self.children(self.send(2, "新开个对话，今天排期"))
        self.finish(c, "先回会议")
        self.send(3, "好")
        self.assertEqual(self.log[-1][1]["threadId"], child["thread"])
        self.send(4, "看看有哪些对话")
        self.assertIn("今天排期", self.sent()[-1]["text"])
        self.send(5, "切回昨日会议")
        self.send(6, "继续")
        self.assertEqual(self.log[-1][1]["threadId"], c["thread"])

    def test_owner_create_history_manual_target_and_no_cross_user(self):
        c = self.send(1, "最近一周数据")
        (child,) = self.children(self.send(2, "新建对话，帮我写个计划"))
        api = self.app.handle

        def call(act, **x):
            return api("owner", act, dict(mid="deputy", **x))

        people = call("conversations")["items"]
        guest = people[1]["key"]
        self.assertEqual(len(people[1]["dialogs"]), 2)
        key = call("new-dialog")["key"]
        for act in ("new-dialog", "post"):
            with self.assertRaises(Rejected):
                call(act, conversation=guest, dialog=child["dialog"])
        with self.assertRaises(Rejected):
            call("history", conversation=guest, dialog=key)
        with self.assertRaises(Rejected):
            call("history", dialog=child["dialog"])
        view = call("history", conversation=guest, dialog=child["dialog"])
        self.assertNotIn("最近一周数据", str(view))
        self.assertIn("计划", str(view))
        owner = self.app.owner("deputy")
        call("post", dialog=key, id="one", files=[], text="只在这条对话里")
        self.pump(owner)
        self.assertIn("只在这条", str(call("history", dialog=key, pageSize=8)))
        self.assertNotIn("只在这条", str(call("history", pageSize=8)))
        self.assertNotIn("只在这条", str(self.d.history(c, owner_view=True)))
        self.assertEqual(len(self.children(owner)), 1)

    def test_web_auto_selects_only_when_requested(self):
        c = self.app.owner("deputy")
        for i in range(3):
            with patch(
                "banzi_inference.infer", return_value={"action": "new", "index": 0}
            ) as infer:
                self.app.handle(
                    "owner",
                    "post",
                    dict(
                        mid="deputy",
                        text=f"查看表格{i}",
                        files=[],
                        auto=i == 1,
                        id=str(i),
                    ),
                )
                self.pump(c)
                self.assertEqual(infer.call_count, int(i == 1))
        (child,) = self.children(c)
        view = self.app.handle("owner", "conversations", dict(mid="deputy"))
        self.assertEqual(view["webRequest"], "1")
        self.assertEqual(view["webDialog"], child["dialog"])
        self.assertEqual(len(self.current(c)["items"]), 2)
        self.assertEqual(len(self.current(child)["items"]), 1)

    def test_child_access_revoked_and_output_guard(self):
        c = self.send(1, "核对数据")
        (child,) = self.children(self.send(2, "新建对话，帮我准备文件"))
        home = Path(child["cwd"]) / "交付"
        (home / "f.txt").write_text("a")
        with self.assertRaises(Rejected):
            file_ok(child, "交付", "f.txt")
        folder = home / child["dialog"]
        folder.mkdir(exist_ok=True)
        (folder / "f.txt").write_text("b")
        self.assertEqual(
            file_ok(child, "交付", child["dialog"] + "/f.txt").read_text(), "b"
        )
        t = self.team.get()
        t["revoked"].append(c["cid"])
        self.team.save(t)
        self.finish(child, "不要投递")
        self.assertTrue(all(s["text"] == "收到" for s in self.sent()))
        self.assertEqual({j["status"] for j in self.d.batch(c["cid"])}, {"已停止"})

    def test_stale_parent_cannot_adopt_old_thread(self):
        c = self.send(1, "查看本周")
        (child,) = self.children(self.send(2, "新建对话，查看上周"))
        new = dict(c, thread="unrelated")
        self.assertFalse(dialogs.matches(self.team, new, child))
        with self.assertRaises(Rejected):
            dialogs.select(self.team, new, child["dialog"])

    def test_same_draft_edit_waits_but_queries_do_not(self):
        c = self.send(1, "修改春季海报")
        (child,) = self.children(self.send(2, "新开个对话，发布春季海报"))
        self.assertEqual(self.team.mockapi.read(child)["turns"], [])
        self.finish(c, "已校对")
        self.assertTrue(self.team.mockapi.read(child)["turns"])
        self.assertFalse(dialogs.write_target("查询发布数量"))

    def test_rename_previously_created_dialog(self):
        c = self.app.owner("deputy")
        child = dialogs.create(self.team, c, "test")
        m = self.team.get()["members"]["deputy"]
        self.assertIn("test", dialogs.codex_name(self.team, m, child))
        self.assertEqual(dialogs.codex_name(self.team, m, c), m["name"])

    def test_missing_inference_and_busy_do_not_duplicate_files_or_actions(self):
        c = self.send(1, "整理上周数据")
        self.send(2, "新开个对话，查看今日业绩")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(3, "发布第二份草稿")
        before = len(self.log)
        prompt = self.sent()[-1]
        self.assertIn("回复序号", prompt["text"])
        self.send(4, "1")
        self.assertGreater(len(self.log), before)
        self.finish(self.children(c)[0], "处理完成")
        self.assertEqual(self.sent()[-1]["message"], "om_3")
        self.assertNotEqual(self.sent()[-1]["token"], prompt["token"])
        self.assertEqual(len({p["token"] for p in self.sent()}), len(self.sent()))

    def test_duplicate_empty_titles_are_switchable(self):
        c = self.send(1, "新开个对话")
        self.send(2, "新开个对话")
        view = self.d.dialogs.listing(c)
        self.assertEqual(len({r["title"] for r in view}), 3)
        self.send(3, "切回新对话")
        self.send(4, "开始")
        self.assertEqual(self.log[-1][1]["threadId"], self.children(c)[0]["thread"])

    def test_dispatch_service_does_not_wait_for_other_work(self):
        stop = threading.Event()
        # A mock send is observable before its delivery receipt reaches SQLite.
        # Join each dispatcher child before the fixture closes the connection.
        children = []
        def track(**kwargs):
            child = threading.Thread(**kwargs)
            children.append(child)
            return child
        self.enterContext(patch("messages.threading", wraps=threading, Thread=track))
        worker = threading.Thread(target=self.d.service, args=(stop,), daemon=True)
        worker.start()

        def wait_for(predicate):
            deadline = time.monotonic() + 10
            while not predicate() and time.monotonic() < deadline:
                time.sleep(0.03)
            self.assertTrue(predicate())

        try:
            c = self.receive(1, "汇总本月数据")
            wait_for(lambda: len(self.team.mockapi.read(c)["turns"]) == 1)
            self.receive(2, "新开个对话，查看明天天气")
            wait_for(
                lambda: len(self.children(c)) == 1
                and self.team.mockapi.read(self.children(c)[0])["turns"]
            )
            (child,) = self.children(c)
            turn = self.current(child)
            turn["items"].append(
                dict(type="agentMessage", phase="final_answer", text="晴天")
            )
            turn.update(status="completed", completedAt=time.time())
            self.d.wake.set()
            wait_for(lambda: len(self.sent()) == 3)
            self.assertEqual(self.sent()[-1]["message"], "om_2")
            self.assertEqual(self.current(c)["status"], "inProgress")
        finally:
            stop.set()
            self.d.wake.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            for child in children:
                child.join(5)
                self.assertFalse(child.is_alive())
