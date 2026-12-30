"""Synthetic traffic only. Verify routing, delivery and access, including restart."""

from pathlib import Path
import threading
import time
from unittest import TestCase
from unittest.mock import patch

import dialogs
from messages import file_ok
from native import Rejected, Unknown, key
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

    def test_help_thread_pinned_across_restart_and_hidden_from_web(self):
        c = self.app.owner("deputy")
        rid, other = ("msg:" + key(n) for n in (1, 2))
        first = dialogs.create_help(self.team, c, rid)
        second = dialogs.create_help(self.team, c, other)
        self.assertEqual(len({chat["thread"] for chat in (c, first, second)}), 3)
        self.assertEqual(self.children(c), [first, second])
        self.start_dispatcher()
        with patch.object(self.team.mockapi, "create", side_effect=AssertionError):
            self.assertEqual(dialogs.create_help(self.team, c, rid), first)
            self.assertEqual(
                dialogs.select_help(self.team, c, first["dialog"], rid), first
            )
            with self.assertRaises(Rejected):
                dialogs.select_help(self.team, c, second["dialog"], rid)
        self.assertEqual(self.app.owner("deputy"), c)
        self.assertFalse(dialogs.matches(self.team, c, first))
        self.assertTrue(dialogs.matches(self.team, c, first, include_help=True))
        self.assertEqual([r["key"] for r in self.d.dialogs.listing(c)], [""])
        for child in (first, second):
            metadata = self.team.mockapi.read(child)
            self.assertEqual(metadata["turns"], [])
            member = self.team.get()["members"]["deputy"]
            expected = member["name"] + " · 协作 · " + child["dialog"][:5]
            self.assertEqual(metadata["name"], expected)
            self.assertEqual(dialogs.codex_name(self.team, member, child), expected)
            renamed = dialogs.named(self.team, dict(member, name="New"), child)
            self.assertEqual(renamed["name"], "New · 协作 · " + child["dialog"][:5])
            for act in ("history", "post"):
                with self.assertRaises(Rejected):
                    self.app.handle("owner", act, dict(
                        mid="deputy", dialog=child["dialog"], text="Hi", id="one", files=[]
                    ))
        self.assertFalse(self.log)

    def test_mac_help_marker_is_derived_on_each_lookup_and_never_stored(self):
        base = self.app.owner("deputy")
        rid = "msg:" + key("mac-internal")
        with patch.object(dialogs, "sys") as runtime:
            runtime.platform = "darwin"
            ordinary = dialogs.create(self.team, base, "协作")
            helper = dialogs.create_help(self.team, base, rid)
            self.assertNotIn("internalHelp", ordinary)
            self.assertIs(helper["internalHelp"], True)
            self.assertEqual(self.children(base), [ordinary, helper])
            self.assertEqual(dialogs.select_help(self.team, base, helper["dialog"], rid), helper)
            self.assertEqual(dialogs.create_help(self.team, base, rid), helper)
            self.assertTrue(dialogs._successor(helper, "other")["internalHelp"])
            self.assertNotIn("internalHelp", self.team.s.get(dialogs._help_slot(base))[helper["dialog"]])
            runtime.platform = "win32"
            self.assertNotIn("internalHelp", dialogs.select_help(self.team, base, helper["dialog"], rid))
        self.assertEqual(self.app.owner("deputy"), base)

    def test_help_preserves_guest_picker_and_ignores_stale_quotes(self):
        c = self.send(1, "新开对话，准备会议")
        (public,) = self.children(c)
        rid = "msg:" + key("example")
        child = dialogs.create_help(self.team, c, rid)
        expected = dict(c, dialog=child["dialog"], thread=child["thread"])
        if dialogs.sys.platform == "darwin":
            expected["internalHelp"] = True
        self.assertEqual(child, expected)
        self.assertNotIn("internalHelp", public)
        self.assertNotIn("internalHelp", self.team.s.get(dialogs._help_slot(c))[child["dialog"]])
        with self.assertRaises(Rejected):
            dialogs.select(self.team, c, child["dialog"])
        other = self.receive(2, who="B")
        with self.assertRaises(Rejected):
            dialogs.create_help(self.team, other, rid)
        with self.assertRaises(Rejected):
            dialogs.select_help(self.team, other, child["dialog"], rid)
        self.assertFalse(self.children(other))
        scope = dialogs._scope(c, self.d.batch(c["cid"])[0])
        self.team.s.put(dialogs._link(scope, "om_bad"), child["dialog"])
        self.send(3, "继续", parent_id="om_bad")
        self.assertEqual(self.log[-1][1]["threadId"], public["thread"])
        self.send(4, "查看对话列表")
        self.assertNotIn("协作", self.sent()[-1]["text"])
        self.send(5, "切换到协作对话")
        self.send(6, "好")
        self.assertEqual(self.log[-1][1]["threadId"], public["thread"])
        self.assertFalse(self.team.mockapi.read(child)["turns"])

    def test_help_in_group_is_internal_and_still_archivable_after_revocation(self):
        room = base.DispatcherTest.group_message(self)
        rid = "msg:" + key("room")
        child = dialogs.create_help(self.team, room, rid)
        self.assertTrue(child["group"])
        self.assertEqual(child["uid"], room["uid"])
        self.assertEqual(child["project"], room["project"])
        self.assertEqual(child["verifiedProfile"], room["verifiedProfile"])
        self.assertEqual(dialogs.select_help(self.team, room, child["dialog"], rid), child)
        self.assertEqual(len(self.d.dialogs.listing(room)), 1)
        with self.assertRaises(Rejected):
            dialogs.create(self.team, room)
        with self.assertRaises(Rejected):
            dialogs.select(self.team, room, child["dialog"])
        self.pump(room)
        self.assertEqual(self.log[-1][1]["threadId"], room["thread"])
        state = self.team.get()
        state["revoked"].append(room["cid"])
        state["members"][room["member"]]["retired"] = True
        self.team.save(state)
        self.assertEqual(self.children(room), [child])
        with self.assertRaises(Rejected):
            dialogs.select_help(self.team, room, child["dialog"], rid)

    def test_help_lost_response_never_recreates_or_claims_an_ordinary_thread(self):
        c = self.app.owner("deputy")
        rid = "msg:" + key("unconfirmed")
        public = dialogs.create(self.team, c, request=rid)
        with patch.object(self.team.mockapi, "read", side_effect=Unknown()):
            with self.assertRaises(Unknown):
                dialogs.create_help(self.team, c, rid)
        self.start_dispatcher()
        with patch.object(self.team.mockapi, "create", side_effect=AssertionError):
            with self.assertRaises(Rejected):
                dialogs.create_help(self.team, c, rid)
            with self.assertRaises(Rejected):
                dialogs.select_help(self.team, c, public["dialog"], rid)
        self.assertEqual(self.children(c), [public])

    def test_help_requires_empty_history_and_exact_stored_thread(self):
        c = self.app.owner("deputy")
        read = self.team.mockapi.read

        def mismatched(chat, full):
            self.assertTrue(full)
            return dict(read(chat), turns=[dict(id="other")])

        with patch.object(self.team.mockapi, "read", side_effect=mismatched):
            with self.assertRaises(Rejected):
                dialogs.create_help(self.team, c, "msg:" + key("stale"))
        self.assertFalse(self.children(c))
        rid = "msg:" + key("new")
        child = dialogs.create_help(self.team, c, rid)
        public = dialogs.create(self.team, c)
        slot = dialogs._help_slot(c)
        index = self.team.s.get(slot)
        index[child["dialog"]]["thread"] = public["thread"]
        self.team.s.put(slot, index)
        with self.assertRaises(Rejected):
            dialogs.select_help(self.team, c, child["dialog"], rid)
        with self.assertRaises(Rejected):
            dialogs.create_help(self.team, c, rid)

    def test_help_parallel_create_reservation_and_binding_change(self):
        c = self.app.owner("deputy")
        rid = "msg:" + key("once")
        create = self.team.mockapi.create

        def during_create(*args):
            with self.assertRaises(Rejected):
                dialogs.create_help(self.team, c, rid)
            return create(*args)

        with patch.object(self.team.mockapi, "create", side_effect=during_create) as rpc:
            child = dialogs.create_help(self.team, c, rid)
        rpc.assert_called_once()
        state = self.team.get()
        updated = state["chats"][c["cid"]]
        updated["project"] = "changed"
        self.team.save(state)
        for base_chat in (c, updated):
            with self.assertRaises(Rejected):
                dialogs.select_help(self.team, base_chat, child["dialog"], rid)
            with self.assertRaises(Rejected):
                dialogs.create_help(self.team, base_chat, rid)

    def test_explicit_parallel_work_and_reply_fast_first(self):
        c = self.send(1, "帮我分析本月的办公开支")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(2, "新开个对话，本周新增多少订阅")
        (child,) = self.children(c)
        self.assertNotEqual(child["thread"], c["thread"])
        self.assertEqual(child["cwd"], c["cwd"])
        self.assertEqual([s["text"] for s in self.sent()], ["已读", "已读"])
        self.finish(child, "订阅已核对")
        self.assertEqual(self.current(c)["status"], "inProgress")
        self.assertEqual(self.sent()[-1]["message"], "om_2")
        self.assertEqual(self.sent()[-1]["text"], "订阅已核对")
        self.start_dispatcher()
        self.finish(c, "开支已核对")
        self.assertEqual(self.sent()[-1]["message"], "om_1")
        self.assertEqual(self.sent()[-1]["text"], "开支已核对")
        self.assertEqual(len(self.sent()), 4)
        self.send(2, "新开个对话，本周新增多少订阅")
        self.assertEqual(len(self.sent()), 4)
        self.assertEqual(len(self.children(c)), 1)
        self.assertEqual(self.team.get()["chats"][c["cid"]], c)

    def test_owner_reply_keeps_authored_heading_without_legacy_title(self):
        c = self.send(1, "昨天的会议", who="owner")
        self.finish(c)
        (child,) = self.children(self.send(2, "另开一个对话，本周订阅", who="owner"))
        self.start_dispatcher()
        answer = "【统计结果】\n**本周订阅**已核对"
        self.finish(child, answer)
        self.assertEqual(self.sent()[-1]["text"], answer)
        self.assertEqual(self.sent()[-1]["message"], "om_2")
        self.assertEqual(len(self.d.dialogs.listing(c)), 2)
        self.send(3, "下周安排", who="owner", parent_id="om_1")
        self.assertEqual(self.log[-1][1]["threadId"], c["thread"])
        self.finish(c, "安排已更新")
        self.assertEqual(self.sent()[-1]["text"], "安排已更新")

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

    def test_ordinary_followup_keeps_context_without_inference(self):
        c = self.send(1, "汇总会议数据")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(2, "另外按地区拆开")
        self.assertFalse(self.children(c))
        self.assertEqual(self.log[-1][0], "turn/steer")
        self.finish(c, "表格")
        self.assertEqual([r["text"] for r in self.sent()], ["已读", "已读", "表格"])

    def assert_keeps_thread(self, c, request, who="A"):
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(2, request, who=who)
        self.assertFalse(self.children(c))
        self.assertIn(request, self.current(c)["items"][-1]["content"][-1]["text"])
        self.assertEqual(self.log[-1][1]["threadId"], c["thread"])
        self.assertEqual(self.sent()[-1]["text"], "已读")
        self.assertNotIn("recent", dialogs._data(self.team, c)[""])
        self.assertNotIn("documents", dialogs._data(self.team, c)[""])

    def test_linked_project_in_same_batch(self):
        c = self.receive(1, WINTER)
        self.assert_keeps_thread(c, LINK + " " + SPRING)
        (batch,) = self.current(c)["items"]
        self.assertEqual(len(batch["content"]), 2)
        self.assertIn(WINTER, batch["content"][0]["text"])

    def test_owner_linked_project_while_busy(self):
        c = self.send(1, WINTER, who="owner")
        self.assert_keeps_thread(c, LINK + "\n" + SPRING, who="owner")
        self.assertEqual(self.log[-1][0], "turn/steer")
        self.finish(c, "材料已修改")
        self.assertEqual(self.sent()[-1]["message"], "om_2")

    def test_linked_project_after_completion(self):
        c = self.send(1, WINTER)
        self.finish(c, "冬季材料已修改")
        self.start_dispatcher()
        self.assert_keeps_thread(c, LINK + " " + SPRING)
        self.assertEqual(len(self.team.mockapi.read(c)["turns"]), 2)

    def test_named_project_without_link(self):
        c = self.send(1, WINTER)
        self.assert_keeps_thread(c, "另外这是《春季活动》的资料，按同样规格继续做全套")

    def test_linked_project_redelivery_after_restart(self):
        c = self.send(1, WINTER)
        request = LINK + " " + SPRING
        self.assert_keeps_thread(c, request)
        before = len(self.log)
        self.start_dispatcher()
        self.send(2, request)
        self.assertEqual(len(self.log), before)
        self.assertFalse(self.children(c))
        self.assertEqual(len(self.current(c)["items"]), 2)
        self.finish(c, "材料已修改")
        self.assertEqual([s["message"] for s in self.sent()[2:]], ["om_2"])

    def test_separate_project_without_link(self):
        c = self.send(1, WINTER)
        self.assert_keeps_thread(c, "另一个项目，帮我拟一份夏季活动方案")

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

    def test_title_does_not_leak_links_or_credentials(self):
        for private in ("api_key=example", "Bearer example", LINK):
            self.assertFalse(dialogs._title("另一个项目，" + private + " 先检查接口"))
        c = self.send(1, "新开个对话，" + LINK + " " + SPRING)
        (child,) = self.children(c)
        self.assertNotIn("https", str(dialogs._data(self.team, c)))
        self.assertIn(LINK, str(self.current(child)))

    def test_project_clues_and_similar_phrases_are_plain_messages(self):
        c = self.send(1, WINTER)
        with patch("banzi_inference.infer", side_effect=AssertionError):
            for n, text in enumerate(
                (
                    "另一个问题，这个怎么改",
                    "另外这是春季活动的资料，整理好后发给我",
                    "新建对话框为什么没出现",
                    "切换到直播页",
                    "回到昨天的问题",
                    "New project, compare growth by region.",
                ),
                2,
            ):
                self.send(n, text)
                self.assertEqual(self.log[-1][1]["threadId"], c["thread"])
                self.assertIn(text, self.current(c)["items"][-1]["content"][0]["text"])
        self.assertFalse(self.children(c))

    def test_linked_brief_with_no_space_and_distinct_resource_ids(self):
        c = self.send(1, LINK.split("?")[0] + "?id=1 整理冬季活动资料")
        self.assert_keeps_thread(c, LINK + "&id=2" + SPRING)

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

    def test_ambiguous_followup_stays_on_selected_chat_without_prompt(self):
        c = self.send(1, "昨日会议")
        (child,) = self.children(self.send(2, "新开个对话，今天排期"))
        self.start_dispatcher()
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(3, "按地区拆开")
        self.assertEqual(len(self.current(c)["items"]), 1)
        self.assertIn(
            "按地区拆开", self.current(child)["items"][-1]["content"][0]["text"]
        )
        self.assertEqual([r["text"] for r in self.sent()], ["已读"] * 3)
        self.assertEqual(self.log[-1][0], "turn/steer")

    def test_old_clarification_cannot_replay_or_redirect_numeric_reply(self):
        c = self.send(1, "原会话")
        (child,) = self.children(self.send(2, "新开个对话，新会话"))
        job = self.d.batch(c["cid"])[0]
        scope = dialogs._scope(c, job)
        # Simulate a delivered clarification from an older build.
        old = dict(job, id="old-question", control=True, status="飞书已接受")
        self.team.s.put(old["id"], old)
        self.team.s.put(
            "clarify:" + scope,
            dict(
                job=old["id"],
                choices={"": "原会话", child["dialog"]: "新会话"},
                receipts=["om_previous"],
                expires=time.time() + 1800,
            ),
        )
        self.start_dispatcher()
        self.send(3, "1")
        self.assertEqual(self.log[-1][1]["threadId"], child["thread"])
        self.assertEqual(self.team.s.get(old["id"]), old)
        self.assertEqual(len(self.current(c)["items"]), 1)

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
        with patch.object(self.d.dialogs, "listing", side_effect=AssertionError):
            picker = call("conversations", includeDialogs=False)["items"]
        self.assertEqual(picker, [
            {k: v for k, v in row.items() if k != "dialogs"} for row in people
        ])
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

    def test_legacy_web_auto_flag_cannot_move_conversation(self):
        c = self.app.owner("deputy")
        with patch("banzi_inference.infer", side_effect=AssertionError):
            for i, text in enumerate((WINTER, SPRING, "新开个对话，看看明天")):
                self.app.handle(
                    "owner",
                    "post",
                    dict(mid="deputy", text=text, files=[], auto=True, id=str(i)),
                )
                self.pump(c)
        self.assertFalse(self.children(c))
        self.assertEqual(len(self.current(c)["items"]), 3)

    def test_group_pinned_to_base_despite_commands_stale_routes_or_quotes(self):
        c = dict(cid="group:deputy", uid="group", thread="group", group=True)
        other = "a" * 32
        self.team.s.put(
            dialogs._slot(c), {other: dict(thread="unrelated", title="private")}
        )
        self.assertEqual(dialogs.all_chats(self.team, c), [c])
        with self.assertRaises(Rejected):
            dialogs.create(self.team, c, "topic")
        with self.assertRaises(Rejected):
            dialogs.select(self.team, c, other)
        with (
            patch.object(self.team, "get", return_value={"chats": {c["cid"]: c}}),
            patch.object(self.d, "valid", return_value=True),
            patch.object(self.d.dialogs, "_reply", side_effect=AssertionError),
            patch("banzi_inference.infer", side_effect=AssertionError),
        ):
            for i, text in enumerate(
                ("新开个对话", "切回原对话", "查看历史对话", "/new", SPRING)
            ):
                o = {
                    "group": True,
                    "message": f"om_group{i}",
                    "parent_id": "om_prior",
                    "chat": "oc_group",
                    "from": f"ou_member{i}",
                }
                b = dict(
                    cid=c["cid"],
                    id=o["message"],
                    thread=c["thread"],
                    via="飞书",
                    origin=o,
                    text=text,
                    files=[],
                    routed=False,
                )
                scope = dialogs._scope(c, b)
                self.team.s.put("current:" + scope, other)
                self.team.s.put(dialogs._link(scope, "om_prior"), other)
                self.team.s.put(b["id"], b)
                self.d.dialogs.route(c, b)
                self.assertTrue(b["routed"])
                self.assertEqual((b["thread"], b["dialog"]), (c["thread"], ""))
                self.assertEqual(self.team.s.get(b["id"])["text"], text)
                self.d.dialogs.remember(b, ["om_sent"])
                self.assertIsNone(self.team.s.get(dialogs._link(scope, "om_sent")))
                self.assertIsNone(self.team.s.get(dialogs._link(scope, b["id"])))
                self.assertEqual(self.team.s.get("current:" + scope), other)

    def test_group_origin_mismatch_stops_before_routing(self):
        for is_group in (True, False):
            with patch.object(self.d, "change") as change:
                b = dict(origin={"group": not is_group})
                self.d.dialogs.route(dict(group=is_group), b)
                change.assert_called_once_with(b, "已停止")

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
        self.assertTrue(all(s["text"] == "已读" for s in self.sent()))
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

    def test_busy_work_does_not_duplicate_actions_or_prompt(self):
        c = self.send(1, "整理上周数据")
        (child,) = self.children(self.send(2, "新开个对话，查看今日业绩"))
        with patch("banzi_inference.infer", side_effect=AssertionError):
            self.send(3, "发布第二份草稿")
        before = len(self.log)
        self.send(3, "发布第二份草稿")
        self.assertEqual(len(self.log), before)
        self.assertEqual(self.sent()[-1]["text"], "已读")
        self.assertEqual(len(self.current(c)["items"]), 1)
        self.assertEqual(len(self.current(child)["items"]), 2)
        self.finish(child, "处理完成")
        self.assertEqual(self.sent()[-1]["message"], "om_3")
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
