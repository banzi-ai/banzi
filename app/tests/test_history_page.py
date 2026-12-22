"""History pagination using temporary storage and synthetic, local transports."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from demo import make_demo
from messages import Dispatcher
from native import Native, Rejected


def turn(n):
    return dict(
        id=str(n), status="completed",
        items=[
            dict(type="userMessage", id="u", content=[dict(type="text", text=f"Q{n}")]),
            dict(type="commandExecution", text="not visible"),
            dict(type="agentMessage", phase="commentary", text="not visible"),
            dict(type="agentMessage", id="a", phase="final_answer", text=f"A{n}"),
        ],
    )


class HistoryPage(TestCase):
    def test_pending_guest_attachment_shows_intake_time_without_changing_the_job(self):
        job = dict(status="排队", ack="待发送", via="飞书", files=["a/fixture.jpg"],
                   text="", created=1750000000, id="pending")
        with patch.object(self.d, "valid", return_value=True):
            item, = self.d._render(self.c, {}, True, [], [job])
            self.assertRegex(item["state"], r"^\d\d-\d\d \d\d:\d\d:\d\d · 飞书附件待核验，尚未提交$")
            self.assertEqual(item["files"], ["fixture.jpg"])
            self.assertEqual(job["status"], "排队")
            later, = self.d._render(self.c, {}, True, [], [dict(job, ack="飞书已接受", client="new")])
            self.assertTrue(later["state"].endswith(" · 排队"))
            hidden, = self.d._render(self.c, {}, True, [], [
                dict(job, text="withdrawn", mediaIssue="deleted", status="附件无法访问")])
            self.assertEqual((hidden["files"], hidden["text"]), ([], "【飞书】"))
            self.assertIn("已撤回", hidden["state"])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.team = make_demo(root / "BanziCommunity")
        self.addCleanup(self.team.s.db.close)
        self.c = self.team.get()["chats"]["owner:deputy"]
        self.d = Dispatcher(self.team)
        self.api = self.team.mockapi
        self.turns = self.api.threads[self.c["thread"]]["turns"]
        self.requests = []
        self.api.history_turns = self.fetch

    def fetch(self, c, *, cursor, limit):
        self.requests.append((cursor, limit))
        turns = self.api.threads[c["thread"]]["turns"]
        end = int(cursor) if cursor else len(turns)
        start = max(0, end - limit)
        return dict(data=turns[start:end][::-1], nextCursor=str(start) if start else None)

    def test_large_thread_fetches_one_chunk_and_keeps_anchor_on_append(self):
        self.turns.extend(map(turn, range(2000)))
        with patch.object(self.api, "read", side_effect=AssertionError("full thread read")):
            head = self.d.history_page(self.c)
            self.assertEqual(self.requests, [(None, 22)])
            self.assertEqual([head["items"][i]["text"] for i in (0, -1)], ["Q1980", "A1999"])
            older = self.d.history_page(self.c, before=head["next"])
            self.turns.extend(map(turn, range(2000, 2003)))
            earlier = self.d.history_page(self.c, before=older["next"])
            self.assertEqual(earlier["items"][-1]["text"], "A1959")
            self.assertEqual(len({i["key"] for p in (head, older, earlier) for i in p["items"]}), 120)

    def test_recent_head_joins_revision_then_older_pages_and_confirmed_failures(self):
        self.turns.extend(map(turn, range(2000)))
        for n in (5, 100, 900, 1977):
            self.d.accept(self.c, str(n), f"Q{n}")
            job = next(b for b in self.d.batch() if b["text"] == f"Q{n}")
            self.d.change(job, "明确失败", turn=str(n), client=f"c{n}")
        self.api.history_revision = Mock(return_value="r1")
        def head(api, chat, *, limit):
            return dict(self.fetch(chat, cursor=None, limit=limit), revision="r1")
        contains = Mock(return_value=True)
        with (
            patch.object(type(self.api), "history_head", create=True, new=head),
            patch.object(type(self.api), "history_contains", create=True, new=contains),
            patch.object(self.api, "read", side_effect=AssertionError("full thread read")),
        ):
            page = self.d.history_page(self.c, page_size=16)
            contains.assert_called_once_with(self.api, self.c, {"5", "100", "900", "1977"})
            self.api.history_revision.assert_not_called()
            self.assertTrue(self.d.history_page(self.c, page_size=16, known=page["revision"])["unchanged"])
            self.assertEqual(self.requests, [(None, 10)])
            older = self.d.history_page(self.c, page_size=40, before=page["next"])
            items = older["items"] + page["items"]
            self.assertEqual([i["text"] for i in items],
                             [f"{prefix}{n}" for n in range(1972, 2000) for prefix in "QA"])
        with (
            patch.object(type(self.api), "history_contains", create=True, return_value=False),
            patch.object(self.api, "read", wraps=self.api.read) as read,
        ):
            self.d.history_page(self.c, page_size=16)
            read.assert_called_once_with(self.c)

    def test_no_skips_in_long_turn_hidden_turns_or_legacy_read(self):
        self.turns.extend(map(turn, range(9)))
        self.turns[5]["items"] = []
        self.turns[3]["items"] *= 7
        expected = self.d.history(self.c)
        for use_legacy in (False, True):
            if use_legacy:
                del self.api.history_turns
            actual, before = [], ""
            for _ in range(24):
                page = self.d.history_page(self.c, page_size=3, before=before)
                actual = page["items"] + actual
                before = page["next"]
                if not before:
                    break
            self.assertFalse(before)
            self.assertEqual(len({i.pop("key") for i in actual}), len(expected))
            self.assertEqual(actual, expected)

    def test_poll_uses_revision_and_rechecks_queue_changes(self):
        self.api.history_revision = Mock(return_value="r1")
        self.turns.append(turn(1))
        result = self.d.history_page(self.c)
        rev = result["revision"]
        self.assertEqual(self.d.history_page(self.c, known=rev), dict(unchanged=True, revision=rev))
        self.assertEqual(len(self.requests), 1)
        self.d.accept(self.c, "id", "test")
        queued = self.d.history_page(self.c, known=rev)
        self.assertEqual(queued["items"][-1]["state"], "排队")
        job, = self.d.batch()
        self.d.change(job, "核实中", queue_id="ticket")
        changed = self.d.history_page(self.c, known=queued["revision"])
        self.assertEqual(changed["items"][-1]["key"], queued["items"][-1]["key"])
        self.assertIn("Codex", changed["items"][-1]["state"])
        self.api.history_revision.return_value = "r2"
        self.turns[0]["items"][-1]["text"] = "edited"
        updated = self.d.history_page(self.c, known=changed["revision"])
        self.assertEqual(updated["items"][1]["text"], "edited")
        self.assertEqual(updated["items"][1]["key"], result["items"][1]["key"])

    def test_only_validate_files_in_visible_range_and_never_cache_access(self):
        self.api.history_revision = lambda c: "same"
        self.turns.extend(map(turn, range(300)))
        for i, t in enumerate(self.turns):
            t["items"][-1]["text"] += f"\nOutput file: {i}.txt"
        with patch("messages.file_ok") as check:
            first = self.d.history_page(self.c, page_size=4)
            self.assertLessEqual(check.call_count, 4)
            self.assertEqual(first["items"][-1]["files"], ["299.txt"])
            check.side_effect = Rejected()
            second = self.d.history_page(self.c, page_size=4, known=first["revision"])
            self.assertEqual(second["items"][-1]["files"], [])

    def test_index_only_decrypts_new_or_relevant_jobs_after_warmup(self):
        s = self.team.s
        s.put_many({
            f"msg:{n}": dict(cid="other", thread="different", status="完成")
            for n in range(300)
        })
        self.d.history_page(self.c)
        with patch.object(s.codec, "unprotect", wraps=s.codec.unprotect) as decrypt:
            self.d.history_page(self.c)
            self.assertLessEqual(decrypt.call_count, 2)
        s.put("msg:0", dict(cid="other", thread="different", status="排队"))
        self.assertEqual(len(self.d.batch("other", states=self.d.IN_FLIGHT)), 1)
        self.assertFalse(self.d.batch(self.c["cid"]))

    def test_guest_files_are_labels_only_and_cursors_do_not_authorize_access(self):
        self.turns.append(turn(1))
        owner = self.d.history_page(self.c, page_size=1)
        t = self.team.get()
        guest = dict(self.c, uid="other", cid="other:deputy", thread="otherthread")
        t["chats"][guest["cid"]] = guest
        self.team.save(t)
        item = turn(1)
        item["items"][-1]["text"] = "answer\nOutput file: private/result.txt"
        self.api.threads[guest["thread"]] = dict(turns=[item])
        with self.assertRaises(Rejected):
            self.d.history_page(guest)
        with self.assertRaises(Rejected):
            self.d.history_page(dict(guest, thread=self.c["thread"]), owner_view=True)
        with self.assertRaises(Rejected):
            self.d.history_page(guest, owner_view=True, before=owner["next"])
        rows = self.d.history_page(guest, owner_view=True)["items"]
        self.assertEqual(rows[-1]["files"], ["result.txt"])
        self.assertNotIn("private", str(rows))

    def test_native_verifies_scope_and_uses_only_read_operations(self):
        native = Native(self.team.s.root)
        api = Mock()
        native.reader = api
        api.read.return_value = {"status": {"type": "notLoaded"}}
        api.call.return_value = dict(data=[turn(1)], itemsRevision="revision")
        self.assertTrue(native.history_revision(self.c))
        native.history_turns(self.c, cursor="cursor", limit=2)
        api.call.assert_called_with(
            "thread/turns/list", threadId=self.c["thread"], cursor="cursor",
            limit=2, sortDirection="desc", itemsView="full",
        )
        api.read.assert_called_with(self.c, False)
        api.call.side_effect = Rejected("unsupported")
        self.assertIsNone(native.history_turns(self.c))
        api.read.side_effect = Rejected("wrong workspace")
        with self.assertRaises(Rejected):
            native.history_turns(self.c)
        with self.assertRaises(Rejected):
            native.history_revision(self.c)
