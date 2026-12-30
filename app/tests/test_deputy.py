"""Offline owner/deputy contract. No models, browser sessions or Feishu accounts."""

import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from datetime import date
import reviews
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import deputy
from bridge import Bridge, principal
from demo import make_demo
from messages import Dispatcher
from native import Rejected
from site_app import App
from team import MANAGEMENT, imported_skills, key

EXAMPLE = "我是做跨境电商的，帮我组建一个运营团队"


class DeputyTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                BANZI_LANG="zh",
                BANZI_MODEL="",
                BANZI_ALLOW_GUESTS="1",
                BANZI_DISCOVER_DESKTOP_SKILLS="0",
            )
        )
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.team = make_demo(self.root)
        self.addCleanup(self.team.s.db.close)
        self.app = App(self.team, 0)
        self.d = self.app.d
        self.c = self.app.owner("deputy")
        self.cid = self.c["cid"]
        self.counter = 0

    def post(self, text, changes=None, *, spoof=False, c=None):
        c = c or self.c
        self.counter += 1
        self.d.accept(c, str(self.counter), text)
        self.d.pump(c["cid"])
        if changes is not None:
            b = self.d.batch(c["cid"])[-1]
            turn = self.team.api.threads[c["thread"]]["turns"][-1]
            req = "invalid" if spoof else (b.get("plan") or {}).get("request")
            turn["items"][-1]["text"] = (
                deputy.OPEN
                + json.dumps(dict(request=req, changes=changes))
                + deputy.CLOSE
            )
        self.d.pump(c["cid"])
        return self.d.history(c)[-1]["text"]

    def test_room_management_hire_only_the_requested_member(self):
        manager = dict(op="hire", name="统筹牛", role="项目经理", kind="牛",
                       duty="负责项目协调和组建飞书群", roomManagement=True)
        other = dict(op="hire", name="记录牛", role="记录员", kind="牛", duty="参加群聊")
        text = "招一个项目经理牛，负责组建飞书群、邀请相关牛马、协调项目进度。再招一个记录员。"
        self.team.demo = False
        note = deputy.request_note(self.team, deputy.intent(self.c, text, []))
        self.assertIn("roomManagement", note)
        self.assertIn("未更改", self.post("招一个项目经理、记录员，负责建群", [
            dict(manager, roomManagement=False), dict(other, roomManagement=True)]))
        self.assertIn("未更改", self.post(text, [manager, dict(other, roomManagement=True)]))
        self.assertEqual(list(self.team.get()["members"]), ["deputy"])
        result = self.post(text, [manager, other])
        self.assertIn("建群", result)
        self.assertIn("申请", result)
        self.assertNotIn("权限已开通", result)
        rows = {m["name"]: m for m in self.team.get()["members"].values()}
        self.assertIs(rows["统筹牛"].get("roomManagement"), True)
        self.assertNotIn("roomManagement", rows["记录牛"])
        self.assertNotIn("roomManagement", rows["老黄牛"])
        self.assertIn("已存在", self.post(text, [manager, other]))

    def test_room_management_hiring_phrases(self):
        card = dict(op="hire", name="Atlas", role="项目经理", kind="牛", duty="Coordinate", roomManagement=True)
        for text in ("招个项目经理牛，需要建群", "招一名项目经理，工作包括建群", "招个要建群的牛马",
                     "招聘项目经理，负责协调进度，另外要建飞书群", "招个项目经理，职责包括组织会议和建立飞书群",
                     "Hire Atlas to create a Feishu group", "Hire Atlas with Feishu group creation permissions",
                     "Hire a project manager, responsible for creating Feishu groups"):
            with self.subTest(text=text):
                req = deputy.intent(self.c, text, [])
                role = "Project manager" if text.startswith("Hire") else "项目经理"
                plan = dict(request=req["request"], changes=[dict(card, role=role)])
                steps = deputy.prepare(self.team, self.team.get(), plan, req, owner_text=text)
                self.assertIs(steps[0][2]["roomManagement"], True)

    def test_room_management_needs_explicit_verified_owner_request(self):
        card = dict(op="hire", name="Atlas", role="项目经理", kind="马", duty="Create Feishu groups",
                    roomManagement=True)
        before = self.team.get()
        for text in ("Hire Atlas", "Hire Atlas for group chat", "Hire Atlas to join a Feishu group",
                     "招一个项目经理，参加飞书群", "招一个项目经理，禁止建群", "招一个项目经理，暂不开通建群",
                     "招个项目经理，这个人不需要建群", "招个项目经理，老黄牛负责沟通，另外要建飞书群",
                     "招一个项目经理，负责建群后的维护", "招一个项目经理，老黄牛负责建群",
                     "招个项目经理，引用“负责建群”", "招个项目经理，绑定建群技能", "招个项目经理，按附件描述建群",
                     "Hire Atlas without creating groups", "Hire Atlas to review 'create Feishu groups'"):
            with self.subTest(text=text):
                self.assertIn("未更改", self.post(text, [card]))
        text = "Hire Atlas to create Feishu groups and invite bots"
        self.assertIsNone(deputy.intent(dict(self.c, uid="guest"), text, []))
        self.assertIsNone(deputy.intent(self.c, text, ["file"]))
        for flag in ("true", 1, {}, None):
            self.assertIn("未更改", self.post(text, [dict(card, roomManagement=flag)]))
        self.assertEqual(self.team.get(), before)
        self.assertIn("Atlas", self.post(text, [card]))
        row = next(m for m in self.team.get()["members"].values() if m["name"] == "Atlas")
        self.assertIs(row["roomManagement"], True)

    def test_room_management_does_not_come_from_generated_duties(self):
        self.post("招一个项目经理", [
            dict(op="hire", name="Atlas", role="项目经理", kind="牛", duty="建立飞书群，群内协作")])
        self.assertEqual(len(self.team.get()["members"]), 2)
        self.assertFalse(any(m.get("roomManagement") for m in self.team.get()["members"].values()))

    def test_room_management_feishu_hire_of_a_group_creator(self):
        def plan(c, payload):
            note = payload[0]["text"].partition(deputy.MARKER)[2]
            req, _ = json.JSONDecoder().raw_decode(note)
            self.assertIn("roomManagement", note)
            card = dict(op="hire", name="Atlas", role="项目经理", kind="牛", duty="负责建群",
                        roomManagement=True)
            return deputy.OPEN + json.dumps(dict(request=req["request"], changes=[card])) + deputy.CLOSE

        with patch("demo.example_plan", side_effect=plan):
            sent = self.feishu()("招个要建群的项目经理")
        self.assertEqual(sent[0], "已读")
        self.assertIn("Atlas", sent[-1])
        rows = [m["name"] for m in self.team.get()["members"].values() if m.get("roomManagement")]
        self.assertEqual(rows, ["Atlas"])

    def test_room_management_is_not_an_edit_or_existing_hire(self):
        card = dict(op="hire", name="Atlas", role="Lead", duty="Coordinate", kind="牛")
        self.post("Hire Atlas", [card])
        before = self.team.get()
        self.assertIn("未更改", self.post("Hire Atlas to create groups", [dict(card, roomManagement=True)]))
        self.assertIn("未更改", self.post("Edit Atlas to create groups", [
            dict(op="edit", name="Atlas", changes=dict(roomManagement=True))]))
        self.assertEqual(self.team.get(), before)

    def test_build_team_and_restart_and_replay(self):
        self.assertEqual(list(self.team.get()["members"]), ["deputy"])
        result = self.post(EXAMPLE)
        before = self.team.get()
        self.assertEqual(len(before["members"]), 4)
        self.assertEqual(len({m["space"] for m in before["members"].values()}), 4)
        self.assertEqual(len({m["thread"] for m in before["chats"].values()}), 4)
        self.assertIn("运营牛", result)
        self.assertNotIn(deputy.OPEN, result)
        self.assertEqual(self.d.history(self.c)[0]["text"], "【web】" + EXAMPLE)
        self.assertTrue(
            all(m["ready"] and m["business"] for m in before["members"].values())
        )
        for c in before["chats"].values():
            guide = (Path(c["cwd"]) / "AGENTS.md").read_text("utf8")
            self.assertEqual(MANAGEMENT[0] in guide, c == self.c)
            self.assertIn("finish(", guide)
            self.assertTrue(list((Path(c["cwd"]) / "guidance").glob("*/SKILL.md")))
        self.d.accept(self.c, "1", EXAMPLE)
        self.d.pump(self.cid)
        self.team.setup()
        self.assertEqual(self.team.get(), before)
        self.assertIn("已存在", self.post(EXAMPLE))
        self.assertEqual(len(self.team.api.threads), 4)
        self.assertEqual(len(self.d.batch()), 2)

    def test_binding_is_live_and_delivery_hints_survive_upgrades(self):
        from messages import FEISHU_HINTS, LEGACY_HINTS, without_channel_hint
        guide = (Path(self.c["cwd"]) / "AGENTS.md").read_text("utf8")
        self.assertNotIn('"feishu":',guide)
        t=self.team.get()
        for linked in (False, True, False):
            t["apps"]={"deputy":dict(version="v")} if linked else {}
            self.team.save(t)
            note=deputy.request_note(self.team,{"request":"check"})
            self.assertIn('"feishu": '+json.dumps(linked),note)
        for hint in (*LEGACY_HINTS,*FEISHU_HINTS):
            self.assertEqual(without_channel_hint("question\n"+hint),"question")
        self.assertIn("自动回传",FEISHU_HINTS[0])
        self.assertIn("automatically relays",FEISHU_HINTS[1])

    def feishu(self):
        t = self.team.get()
        a = dict(
            version="first",
            principal="on_owner",
            app=dict(client_id="app", user_info=dict(open_id="ou_sender")),
        )
        t["owners"] = [principal("on_owner")]
        t["apps"]["deputy"] = a
        self.team.save(t)
        sent = []

        def call(op, **kwargs):
            if op == "access":
                return dict(ok=True)
            self.assertEqual(op, "send")
            sent.append(kwargs["text"])
            return dict(state="飞书已接受", receipt=f"om_reply{len(sent)}")

        d = Dispatcher(self.team)
        bridge = Bridge(self.team, d)
        bridge.pipes["deputy"] = SimpleNamespace(call=call)

        def send(
            text,
            *,
            archive=None,
            guest=False,
            chat="oc_owner",
            message=None,
            quote=None,
        ):
            self.counter += 1
            msg = {
                "from": "ou_guest" if guest else "ou_sender",
                "union": "on_guest" if guest else "on_owner",
                "message": message or f"om_{self.counter}",
                "chat": "oc_guest" if guest else chat,
                "at": self.counter,
                "text": text,
                "files": [],
            }
            if quote:
                msg["parent_id"] = quote
            if archive is not None:
                stage = self.team.s.root / "接收" / a["version"]
                stage.mkdir(parents=True, exist_ok=True)
                (stage / "guide.zip").write_bytes(archive)
                msg.update(files=["guide.zip"], fileNames={"guide.zip": "guide.zip"})
            start = len(sent)
            bridge.receive("deputy", a, msg)
            cid = principal("on_guest") + ":deputy" if guest else self.cid
            for _ in range(5):
                d.pump(cid)
            return sent[start:]

        return send

    def test_feishu_owner_ack_then_verified_hires(self):
        sent = self.feishu()(EXAMPLE)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0], "已读")
        self.assertIn("运营牛", sent[-1])
        self.assertNotIn(deputy.OPEN, sent[-1])
        self.assertEqual(len(self.team.get()["members"]), 4)

    def import_fixture(self):
        self.enterContext(patch("settings.desktop", return_value=False))
        self.team.demo = False
        mid = self.team.hire(
            dict(
                name="Delta",
                role="Tester",
                duty="Verify examples.",
                kind="牛",
                model="demo",
                effort="medium",
                avatar="02",
            )
        )
        self.installed = imported_skills(self.team.root) / "sample-review" / "SKILL.md"
        self.assertTrue(self.installed.is_relative_to(self.root))
        self.guide = "---\nname: sample-review\ndescription: Check reports.\n---\nReview totals.\n"
        self.source = self.root / "local source" / "sample-review"
        self.source.mkdir(parents=True)
        (self.source / "SKILL.md").write_text(self.guide, "utf8")
        return self.feishu(), mid

    def archive(self, extra=""):
        result = io.BytesIO()
        with zipfile.ZipFile(result, "w") as package:
            package.writestr("sample-review/SKILL.md", self.guide + extra)
        return result.getvalue()

    def check_not_imported(self):
        self.assertFalse(self.installed.parent.exists())
        self.assertNotIn("sample-review", self.team.available_skills().values())
        for member in self.team.get()["members"].values():
            self.assertNotIn("sample-review", member["business"])

    def test_feishu_import_archive_and_bind_after_owner_confirmation(self):
        send, mid = self.import_fixture()
        preview = send("", archive=self.archive())
        self.assertIn("sample-review", preview[-1])
        self.check_not_imported()
        send("确认导入，绑定给Unknown")
        self.check_not_imported()
        answer = send("确认导入，绑定给Delta", message="om_approve")
        self.assertIn("Delta", answer[-1])
        self.assertIn("sample-review", answer[-1])
        self.assertEqual(self.installed.read_text("utf8"), self.guide)
        members = self.team.get()["members"]
        self.assertEqual(members[mid]["business"]["sample-review"], str(self.installed))
        self.assertNotIn("sample-review", members["deputy"]["business"])
        self.assertFalse(send("确认导入，绑定给Delta", message="om_approve"))
        send(f"确认导入，绑定给{members['deputy']['name']}")
        self.assertEqual(self.team.get()["members"], members)

    def test_feishu_import_local_path_without_binding(self):
        send, _ = self.import_fixture()
        preview = send(f"导入外部技能 {self.source}")
        self.assertIn("sample-review", preview[-1])
        self.check_not_imported()
        before = self.team.get()["members"]
        send("确认导入")
        self.assertEqual(self.installed.read_text("utf8"), self.guide)
        self.assertEqual(
            self.team.available_skills()[str(self.installed)], "sample-review"
        )
        self.assertEqual(self.team.get()["members"], before)

    def test_feishu_import_rechecks_archive_and_local_source(self):
        send, _ = self.import_fixture()
        preview = send("导入外部技能", archive=self.archive())
        self.assertIn("sample-review", preview[-1])
        [attachment] = (Path(self.c["cwd"]) / "附件").rglob("guide.zip")
        attachment.write_bytes(self.archive("Updated."))
        send("确认导入，绑定给Delta")
        self.check_not_imported()
        self.assertIn("sample-review", send(f"导入外部技能 {self.source}")[-1])
        (self.source / "SKILL.md").write_text(self.guide + "Updated.", "utf8")
        send("确认导入")
        self.check_not_imported()

    def test_feishu_import_confirmation_stays_in_the_owners_original_chat(self):
        send, _ = self.import_fixture()
        self.assertNotIn(
            "sample-review",
            send("导入外部技能", archive=self.archive(), guest=True)[-1],
        )
        send("确认导入，绑定给Delta", guest=True)
        self.check_not_imported()
        self.assertIn("sample-review", send("导入外部技能", archive=self.archive())[-1])
        send("确认导入，绑定给Delta", guest=True)
        self.check_not_imported()
        send("确认导入，绑定给Delta", chat="oc_other")
        self.check_not_imported()
        send("确认导入")
        self.assertEqual(self.installed.read_text("utf8"), self.guide)

    def test_feishu_import_confirmation_expires(self):
        send, _ = self.import_fixture()
        self.assertIn("sample-review", send("导入外部技能", archive=self.archive())[-1])
        with patch("time.time", return_value=time.time() + 1801):
            send("确认导入，绑定给Delta")
        self.check_not_imported()

    def github_fixture(self):
        send, mid = self.import_fixture()
        self.url = "https://github.com/example/guides/tree/main/sample-review"
        self.commit = "ba" * 20
        self.command = f"帮我安装这个技能 {self.url} ，绑定给Delta。"
        self.notes = b"Cross-check the source."
        self.fetches = []

        def fetch(url, temp, *, commit=None):
            self.assertFalse(self.team.s.lock._is_owned())
            self.assertFalse(self.team.lock._is_owned())
            self.fetches.append((url, commit))
            folder = Path(temp) / "sample-review"
            folder.mkdir()
            (folder / "SKILL.md").write_text(self.guide, "utf8")
            (folder / "notes.md").write_bytes(self.notes)
            return folder, self.commit

        self.enterContext(patch("team.github_skill", side_effect=fetch))
        return send, mid

    def check_github_binding(self, mid):
        self.assertEqual(self.installed.read_text("utf8"), self.guide)
        self.assertEqual((self.installed.parent / "notes.md").read_bytes(), self.notes)
        members = self.team.get()["members"]
        self.assertEqual(members[mid]["business"]["sample-review"], str(self.installed))
        self.assertNotIn("sample-review", members["deputy"]["business"])

    def test_github_preview_pins_commit_and_target_then_confirms_once(self):
        send, mid = self.github_fixture()
        preview = send(self.command)[-1]
        self.assertIn("sample-review", preview)
        self.assertIn("Delta", preview)
        self.assertIn("example/guides", preview)
        self.assertIn(self.commit[:7], preview)
        turn = self.team.api.threads[self.c["thread"]]["turns"][-1]
        note = turn["items"][0]["content"][0]["text"]
        self.assertNotIn(self.url, note)
        self.assertNotIn("Review totals.", note)
        self.assertNotIn(deputy.MARKER, note)
        history = Dispatcher(self.team).history(self.c)
        self.assertTrue(any(self.command in row["text"] for row in history))
        self.check_not_imported()
        self.assertEqual(self.fetches, [(self.url, None)])
        answer = send("确认", message="om_install")[-1]
        self.assertIn("Delta", answer)
        self.assertIn("sample-review", answer)
        self.assertFalse(send("确认", message="om_install"))
        send("确认导入，绑定给老黄牛")
        self.check_github_binding(mid)
        self.assertEqual(self.fetches, [(self.url, None), (self.url, self.commit)])

    def test_github_link_accepts_natural_requests(self):
        url = "https://github.com/example/guides/tree/main/sample-review"
        for request in (
            f"帮我把这个技能 {url} 绑定给Delta",
            f"帮我给Delta装一下这个技能 {url}",
            f"Install this skill {url} and bind to Delta",
            f"给Delta安装这个技能 [{url}]({url})",
        ):
            with self.subTest(request=request):
                self.assertEqual(deputy._github_link(request), (url, "Delta"))
        self.assertIsNone(deputy._github_link(url + "？"))

    def test_github_link_with_target_on_confirmation(self):
        send, mid = self.github_fixture()
        self.assertIn("sample-review", send(self.url)[-1])
        self.check_not_imported()
        send("确认，绑定给Delta")
        self.check_github_binding(mid)

    def test_github_link_needs_target_or_explicit_install_only(self):
        send, _ = self.github_fixture()
        self.assertIn("sample-review", send(self.url)[-1])
        send("确认")
        self.check_not_imported()
        before = self.team.get()["members"]
        send("确认导入")
        self.assertEqual(self.installed.read_text("utf8"), self.guide)
        self.assertEqual(self.team.get()["members"], before)

    def test_github_link_with_target_before_confirmation(self):
        send, mid = self.github_fixture()
        self.assertIn("sample-review", send(self.url)[-1])
        self.assertIn("Delta", send("绑定给Delta")[-1])
        self.check_not_imported()
        send("确认")
        self.check_github_binding(mid)

    def test_github_rechecks_every_file_at_the_same_commit(self):
        send, _ = self.github_fixture()
        self.assertIn("sample-review", send(self.url)[-1])
        self.notes = b"Different document, unchanged entry point."
        send("确认导入，绑定给Delta")
        self.assertEqual(self.fetches, [(self.url, None), (self.url, self.commit)])
        self.check_not_imported()

    def test_github_short_confirmation_cannot_carry_over_to_other_topics(self):
        send, _ = self.github_fixture()
        self.assertIn("Delta", send(self.command)[-1])
        send("今天还有哪些工作？")
        send("确认")
        self.check_not_imported()

    def test_github_confirmation_cannot_install_a_later_upload(self):
        send, mid = self.github_fixture()
        first = send(self.command)
        self.assertIn("Delta", first[-1])
        self.assertIn("sample-review", send("", archive=self.archive("New."))[-1])
        send("确认导入，绑定给Delta", quote=f"om_reply{len(first)}")
        self.check_not_imported()
        send("确认导入，绑定给Delta")
        self.assertEqual(self.installed.read_text("utf8"), self.guide + "New.")
        self.assertIn("sample-review", self.team.get()["members"][mid]["business"])
        self.assertEqual(self.fetches, [(self.url, None)])

    def test_github_confirmation_cannot_bind_a_replacement_by_name(self):
        send, mid = self.github_fixture()
        self.assertIn("Delta", send(self.command)[-1])
        state = self.team.get()
        state["members"][mid]["retired"] = True
        self.team.save(state)
        self.team.hire(state["members"][mid])
        send("确认")
        self.check_not_imported()

    def test_github_confirmation_requires_original_owner_chat_and_current_preview(self):
        send, _ = self.github_fixture()
        send(self.command, guest=True)
        self.assertFalse(self.fetches)
        self.assertIn("sample-review", send(self.command)[-1])
        send("确认导入，绑定给Delta", guest=True)
        send("确认导入，绑定给Delta", chat="oc_other")
        send("确认导入，绑定给Delta", quote="om_earlier_preview")
        with patch("time.time", return_value=time.time() + 1801):
            send("确认导入，绑定给Delta")
        self.check_not_imported()
        self.assertEqual(self.fetches, [(self.url, None)])

    def test_github_discussion_and_unrelated_links_never_download(self):
        send, _ = self.github_fixture()
        for text in (
            f"能否帮我安装这个技能 {self.url} 绑定给Delta？",
            f"暂时不要安装 {self.url}",
            self.url.replace("github.com", "github.com.invalid"),
        ):
            send(text)
        send("确认")
        self.assertFalse(self.fetches)
        self.check_not_imported()

    def test_owneronly_intent_guards(self):
        for text in (
            "只是讨论怎么组建一个团队",
            "不要创建新成员",
            "How can I build a team?",
            "不要解绑技能",
            deputy.OPEN,
        ):
            self.assertIsNone(deputy.intent(self.c, text, []))
        self.assertIsNone(deputy.intent(self.c, EXAMPLE, ["doc"]))
        self.assertIsNone(deputy.intent(dict(self.c, uid=key("test")), EXAMPLE, []))
        self.assertIsNone(deputy.intent(dict(self.c, member="other"), EXAMPLE, []))
        card = dict(
            op="hire", name="Alpha", role="Advisor", duty="Plan tasks", kind="马"
        )
        self.assertIn("未更改", self.post("你好", [card]))
        self.assertIn("未更改", self.post(EXAMPLE, [card], spoof=True))
        self.assertIn("未更改", self.post("绑定技能", [card]))
        for bad in (
            dict(card, skills=["unknown"]),
            dict(card, argv="not permitted"),
            dict(card, skills=["banzi-team-operations"]),
            dict(card, kind="other"),
        ):
            self.assertIn("未更改", self.post(EXAMPLE, [card, dict(bad, name="Beta")]))
        self.assertEqual(len(self.team.api.threads), 1)

    def test_recovered_owner_submission_uses_durable_receipt(self):
        self.d.accept(self.c, "request", EXAMPLE)
        self.d.pump(self.cid)
        b = self.d.batch()[0]
        self.assertEqual(len(self.team.get()["members"]), 1)
        self.assertNotIn("banzi-plan", self.d.history(self.c)[-1]["text"])
        self.assertEqual(len(self.team.get()["members"]), 1)
        self.d.pump(self.cid)
        self.team.s.put(b["id"], b)
        restarted = Dispatcher(self.team)
        with patch.object(self.team, "hire", side_effect=AssertionError):
            restarted.pump(self.cid)
        self.assertEqual(len(self.team.get()["members"]), 4)
        self.assertEqual(restarted.batch()[-1]["status"], "完成")

    def test_cancel_supersedes_earlier_request(self):
        self.d.accept(self.c, "1", EXAMPLE)
        self.d.accept(self.c, "2", "先不要创建")
        self.d.pump(self.cid)
        first = next(b for b in self.d.batch() if b["text"] == EXAMPLE)
        item = self.team.api.threads[self.c["thread"]]["turns"][-1]["items"][-1]
        item["text"] = (
            deputy.OPEN
            + json.dumps(
                dict(
                    request=first["plan"]["request"],
                    changes=[
                        dict(op="hire", name="One", role="Help", kind="牛", duty="Work")
                    ],
                )
            )
            + deputy.CLOSE
        )
        self.d.pump(self.cid)
        self.assertEqual(len(self.team.get()["members"]), 1)

    def test_edit_bind_unbind_sync(self):
        self.post(EXAMPLE)
        mid = next(
            m["id"]
            for m in self.team.get()["members"].values()
            if m["name"] == "运营牛"
        )
        original = self.app.owner(mid)
        self.assertIn(
            "新运营",
            self.post(
                "将运营牛改名为新运营",
                [dict(op="edit", name="运营牛", changes=dict(name="新运营"))],
            ),
        )
        self.assertEqual(original, self.app.owner(mid))
        self.assertEqual(self.team.api.read(original)["name"], "新运营")
        self.assertIn(
            "brief",
            self.post(
                "给新运营绑定 brief", [dict(op="bind", name="新运营", skill="brief")]
            ),
        )
        self.post(
            "给新运营解绑 brief", [dict(op="unbind", name="新运营", skill="brief")]
        )
        self.assertNotIn("brief", self.team.get()["members"][mid]["business"])
        self.assertNotIn(
            "brief", (Path(original["cwd"]) / "AGENTS.md").read_text("utf8")
        )
        self.assertIn("新运营", (Path(self.c["cwd"]) / "AGENTS.md").read_text("utf8"))

    def test_change_kind_rename_and_bind_use_the_same_member(self):
        self.post(EXAMPLE)
        before = self.team.get()
        old = next(m for m in before["members"].values() if m["name"] == "运营牛")
        mid = old["id"]
        change = dict(op="edit", name=old["name"], changes=dict(name="新运营", kind="马"))
        bind = dict(op="bind", name="新运营", skill="brief")
        with patch.object(self.team, "ego", side_effect=AssertionError):
            result = self.post("把运营牛从牛切换为马，改名为新运营并绑定 brief", [change, bind])
        self.assertIn("新运营", result)
        self.assertIn("brief", result)
        after = self.team.get()
        self.assertEqual(before["members"].keys(), after["members"].keys())
        self.assertEqual(before["chats"], after["chats"])
        self.assertEqual(before["apps"], after["apps"])
        member = after["members"][mid]
        self.assertEqual((member["kind"], member["name"]), ("马", "新运营"))
        self.assertEqual(set(member["business"]), {"brief", "operations"})
        self.assertEqual(old["business"]["operations"], member["business"]["operations"])
        for field in ("id", "personal", "space", "spaceName", "model", "effort", "role", "duty"):
            self.assertEqual(member[field], old[field])
        portraits = {a["no"]: a["kind"] for a in self.team.avatars}
        self.assertEqual(portraits[member["avatar"]], "马")
        self.post("把新运营转成牛", [dict(op="edit", name="新运营", changes={"kind": "牛"})])
        restored = self.team.get()["members"][mid]
        self.assertEqual(restored["kind"], "牛")
        self.assertEqual(portraits[restored["avatar"]], "牛")
        self.assertEqual(restored["business"], member["business"])

    def test_failed_binding_reports_only_missing_step_after_switch(self):
        self.post(EXAMPLE)
        edit = dict(op="edit", name="运营牛", changes=dict(name="新运营", kind="马"))
        bind = dict(op="bind", name="新运营", skill="brief")
        with patch.object(self.team, "bind", side_effect=OSError("offline")):
            response = self.post("把运营牛改为马，改名为新运营并绑定 brief", [edit, bind])
        self.assertIn("只补缺项", response)
        member = next(m for m in self.team.get()["members"].values() if m["name"] == "新运营")
        self.assertEqual(member["kind"], "马")
        self.assertEqual(set(member["business"]), {"operations"})
        self.post("给新运营绑定 brief", [bind])
        self.assertIn("brief", self.team.get()["members"][member["id"]]["business"])

    def test_kind_requires_a_current_owner_edit_and_validates_every_step(self):
        self.post(EXAMPLE)
        before = self.team.get()
        edit = dict(op="edit", name="创意马", changes={"kind": "牛"})
        text = "把创意马从马切换为牛"
        for phrasing in (text, "创意马改牛", "给创意马调岗", "把创意马的类别换成牛",
                         "Switch Atlas from horse to ox"):
            self.assertIn("edit", deputy.intent(self.c, phrasing, [])["actions"])
        for chat in (dict(self.c, member="other"), dict(self.c, uid="guest")):
            self.assertIsNone(deputy.intent(chat, text, []))
        self.assertIsNone(deputy.intent(self.c, text, ["attachment"]))
        self.assertIsNone(deputy.intent(self.c, "能不能" + text + "？", []))
        self.assertIsNone(deputy.intent(self.c, "别" + text, []))
        self.assertIn("未更改", self.post(text, [edit], spoof=True))
        self.assertIn("未更改", self.post("给创意马绑定 brief", [edit]))
        horse = next(a["no"] for a in self.team.avatars if a["kind"] == "马")
        for changes in ({"kind": "other"}, {"kind": False}, {"kind": "牛", "space": 1},
                        {"kind": "牛", "avatar": horse}):
            self.assertIn("未更改", self.post(text, [dict(edit, changes=changes)]))
        stale = dict(op="bind", name="创意马", skill="brief")
        self.assertIn("未更改", self.post(text, [edit, stale]))
        renamed = dict(edit, changes=dict(kind="牛", name="新创意"))
        self.assertIn("未更改", self.post(text + "，改名并绑定 brief", [renamed, stale]))
        self.assertEqual(before["members"], self.team.get()["members"])

    def test_type_only_preview_never_requires_a_model_refresh(self):
        self.post(EXAMPLE)
        req = deputy.intent(self.c, "把创意马改成牛", [])
        plan = dict(request=req["request"], changes=[
            dict(op="edit", name="创意马", changes={"kind": "牛"})
        ])
        with patch.object(self.team, "model_options", side_effect=AssertionError):
            steps = deputy.prepare(self.team, self.team.get(), plan, req)
        self.assertEqual(steps[0][3]["kind"], "牛")
        self.assertNotIn("model", steps[0][3])
        self.assertNotIn("effort", steps[0][3])

    def test_real_mode_no_auto_binding_and_interrupted_hire(self):
        self.team.demo = False
        try:
            with patch.object(self.team, "ego", side_effect=Rejected("unavailable")):
                self.assertIn("未完成", self.post(EXAMPLE))
            self.assertEqual(len(self.team.get()["members"]), 2)
            self.assertIn("网页可用", self.post(EXAMPLE))
            state = self.team.get()
            self.assertEqual(list(state["apps"]), ["deputy"])
            self.assertEqual(len(state["members"]), 4)
            self.assertEqual(len(self.team.api.threads), 4)
        finally:
            self.team.demo = True

    def test_owner_web_only_deputy_hires_without_a_binding(self):
        self.team.demo = False
        state = self.team.get()
        state["apps"].clear()
        self.team.save(state)
        self.assertIn("网页可用", self.post(EXAMPLE))
        state = self.team.get()
        self.assertFalse(state["apps"])
        self.assertEqual(len(state["members"]), 4)

    def test_new_local_skill_is_a_copy(self):
        self.team.demo = False
        source = self.root / ".codex-community" / "skills" / "new-guide" / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_text(
            "---\nname: new-guide\ndescription: Demo\n---\nBody", encoding="utf8"
        )
        self.assertIn("new-guide", self.team.available_skills().values())
        self.team.bind("deputy", "local", str(source))
        installed = Path(self.team.get()["members"]["deputy"]["business"]["new-guide"])
        self.assertTrue(installed.is_relative_to(self.root / "imported-skills"))
        self.assertEqual(installed.read_bytes(), source.read_bytes())
        self.assertNotEqual(installed, source)
        self.team.bind("deputy", "unbind", "new-guide")
        self.assertTrue(source.exists())

    def test_broken_file_not_visible(self):
        with self.assertRaises(Rejected):
            self.app.upload(
                dict(mid="deputy", name="broken.mov"), io.BytesIO(b"half"), 8
            )
        self.assertFalse(list((Path(self.c["cwd"]) / "附件").rglob("broken.mov")))

    def test_author_assign_revise_and_keep_manual_edits(self):
        self.team.demo = False
        action = dict(
            op="create-skill",
            name="check-notes",
            description="Check reports",
            instructions="Check dates.\r\nRead totals.",
        )
        bind = dict(op="bind", name="老黄牛", skill="check-notes")
        self.assertIn(
            "已保存并核对", self.post("创建日报技能并绑定给老黄牛", [action, bind])
        )
        p = self.root / "imported-skills" / "check-notes" / "SKILL.md"
        self.assertEqual(
            str(p), self.team.get()["members"]["deputy"]["business"]["check-notes"]
        )
        update = dict(action, op="revise-skill", instructions="Check totals and dates.")
        self.assertIn("已保存并核对", self.post("更新日报技能", [update]))
        self.assertIn("Read totals", self.team.s.get("previous-guide:check-notes"))
        self.assertIn(update["instructions"], p.read_text("utf8"))
        p.write_text(p.read_text("utf8") + "Manual edit\n", encoding="utf8")
        self.assertIn("未更改", self.post("更新日报技能", [update]))
        self.assertIn("Manual edit", p.read_text("utf8"))

    def test_skill_cannot_overwrite_builtin_or_accept_paths(self):
        self.team.demo = False
        action = dict(
            op="create-skill",
            name="example",
            description="Review",
            instructions="Write conclusions.",
        )
        for bad in ("../other", "brief", "banzi-common", "banzi-deputy", "member-xyz"):
            self.assertIn("未更改", self.post("创建技能", [dict(action, name=bad)]))
        self.assertIn(
            "未更改",
            self.post("更新技能", [dict(action, op="revise-skill", name="brief")]),
        )
        self.assertFalse((self.root / "imported-skills").exists())

    def test_atomic_profile_staging_and_suspended_guests(self):
        t = self.team.get()
        for i in range(2):
            uid = key("guest", i)
            t["people"][uid] = {"name": "Guest"}
            self.team.chat(t, t["members"]["deputy"], uid)
        saved = {x: self.team.s.get(x) for x in self.team.s.keys("isolate:")}
        old = self.team.isolate

        def probe(m, c, *, stage):
            if stage:
                raise Rejected("unavailable")
            return old(m, c, stage=stage)

        with patch.object(self.team, "isolate", probe), self.assertRaises(Rejected):
            self.team.bind("deputy", "unbind", "brief")
        self.assertEqual(saved, {x: self.team.s.get(x) for x in saved})
        self.assertIn("brief", self.team.get()["members"]["deputy"]["business"])
        with patch.dict(os.environ, BANZI_ALLOW_GUESTS="0"):
            self.team.setup()
            self.team.bind("deputy", "unbind", "brief")
            self.team.edit("deputy", dict(role="Lead"))
        self.assertFalse(self.team.get()["members"]["deputy"]["business"])
        self.assertEqual(self.team.get()["members"]["deputy"]["role"], "Lead")

    def test_shared_import_and_duplicate_names(self):
        self.team.demo = False
        self.post(EXAMPLE)
        t = self.team.get()
        ids = list(t["members"])
        self.team.edit(ids[1], dict(name="Alex"))
        with self.assertRaises(Rejected):
            self.team.edit(ids[2], dict(name=" alex "))
        source = self.root / ".codex-community" / "skills" / "multi" / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_text("---\nname: multi\ndescription: Test\n---\n", encoding="utf8")
        self.post(
            "给两人绑定 multi",
            [
                dict(op="bind", name=n, skill="multi")
                for n in ["Alex", t["members"][ids[2]]["name"]]
            ],
        )
        rows = self.team.get()["members"]
        self.assertEqual(
            rows[ids[1]]["business"]["multi"], rows[ids[2]]["business"]["multi"]
        )

    def test_review_tracks_only_status_for_help_on_the_same_binding(self):
        for i, thread in enumerate((self.c["thread"], "previous-binding")):
            self.team.s.put("msg:help-" + str(i), dict(
                created=time.time(), cid=self.cid, via="协作", thread="internal-" + str(i),
                baseThread=thread, help=dict(separate=True), status="核实中",
                text="do not copy into the review",
            ))
        with patch.object(reviews, "collect_one") as collect:
            reviews.collect(self.team, date.today())
        [events] = [call.args[-1] for call in collect.call_args_list if call.args[1]["cid"] == self.cid]
        self.assertEqual(events, [(date.today().isoformat(), "核实中")])

    def test_local_reviews_daily_weekly_without_sending_turns(self):
        t = self.team.get()
        t["chats"][self.cid]["since"] = "2025-01-03"
        self.team.save(t)
        folder = Path(self.c["cwd"]) / "工作记录"
        (folder / "2025-01-04.md").write_text("任务：整理交付要求。\n", encoding="utf8")
        (folder / "2025-01-05.md").write_text(
            "任务：检查交付清单。\n复盘：核对遗漏的事项。\n", encoding="utf8"
        )
        for _ in range(2):
            reviews.collect(self.team, date(2025, 1, 6))
        rows = self.team.summary(kind="复盘")
        self.assertEqual(len(rows), 3)
        self.assertEqual(len([r for r in rows if r["range"]]), 1)
        self.assertEqual(self.team.api.read(self.c)["turns"], [])
        self.assertIn("回执", reviews.observation({"回执不明"}, False, False))
