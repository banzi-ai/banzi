"""Isolated queue faults. All Codex and Feishu calls use synthetic transports."""

import sqlite3
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import test_dispatcher2 as base


class DispatcherRecovery(TestCase):
    setUp = base.DispatcherTest.setUp
    start_dispatcher = base.DispatcherTest.start_dispatcher
    pipe = base.DispatcherTest.pipe
    receive = base.DispatcherTest.receive
    pump = base.DispatcherTest.pump
    current = base.DispatcherTest.current
    helper = base.DispatcherTest.helper
    sent = base.DispatcherTest.sent

    def test_partial_member_records_cannot_block_intake_or_receive_help(self):
        chat = self.app.owner("deputy")
        t = self.team.get()
        current = t["members"]["deputy"]
        t["members"] = dict(deputy=current, creating={}, missing=dict(ready=True),
                            wrong=dict(id="another", ready=True))
        self.team.save(t)
        self.assertEqual(self.d.help.roster(t, chat), [])
        self.assertEqual(self.d.accept(chat, "ordinary", "hello"), "排队")
        self.assertNotIn("returnTo", self.d.batch(chat["cid"])[0])

    def test_bare_group_ping_keeps_verified_photos_across_restart(self):
        from uuid import uuid4

        stage = self.team.s.root / "接收" / self.binding["version"]
        stage.mkdir(parents=True, exist_ok=True)
        names = [str(uuid4()) + ext for ext in (".jpg", ".jpg", ".pdf", ".zip", ".mp4")]
        for n, name in enumerate(names):
            (stage / name).write_bytes(bytes([n]))
        proof = dict(ok=True, group=True, groupFileSource="recent", groupFiles=names, groupFileIssue="partial",
                     groupContext=[dict(at=2995, speaker="Other", text="Comment")])
        with patch.object(self.b.pipes["deputy"], "call", return_value=proof) as pipe:
            for _ in range(2):
                c = base.DispatcherTest.group_message(self, 42, text="[仅 @ 了你，未附问题]", mentionOnly=True)
        self.assertEqual(pipe.call_count, 1)
        self.start_dispatcher()
        job, = self.d.batch(c["cid"])
        self.assertNotIn("mentionOnly", job["origin"])
        self.assertEqual(job["groupFileSource"], "recent")
        self.assertEqual([(Path(c["cwd"]) / "附件" / p).read_bytes() for p in job["files"]],
                         [bytes([n]) for n in range(len(names))])
        note = self.d.note(c, job)
        self.assertIn("附本人发送的附件", note)
        self.assertIn("仅收到部分群附件", note)
        self.assertNotIn("未附问题", note)
        self.assertIn("Comment", note)
        self.pump(c)
        self.assertEqual(self.sent()[0]["message"], "om_group42")

    def test_transient_store_error_does_not_kill_the_only_poll_loop(self):
        chat = self.receive(who="owner")
        index = self.d._index_jobs
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, False, True]

        def snapshot():
            if self.d._index_jobs.call_count == 1:
                raise sqlite3.OperationalError("private path")
            return index()

        with (patch.object(self.d.help, "scan", side_effect=TypeError("private path")),
              patch.object(self.d, "_index_jobs", side_effect=snapshot),
              patch.object(self.d, "_start_worker", side_effect=lambda fn, *a: fn(*a)),
              patch.object(self.d.wake, "wait") as wait,
              self.assertLogs("messages", "WARNING") as logs):
            self.d.service(stop)
        self.assertEqual(wait.call_count, 4)
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn("private path", str(logs.output))
        self.assertEqual([r["text"] for r in self.sent()], ["已读"])
        self.assertEqual(self.d.batch(chat["cid"])[0]["status"], "已提交")
        self.assertEqual(sum(op == "turn/start" for op, _ in self.log), 1)

    def test_bad_row_invalidates_old_route_and_recovers_without_requeuing(self):
        store = self.d.s
        old = dict(cid="one", thread="thread", status="排队", routed=False)
        store.put("msg:one", old)
        self.d._index_jobs()
        self.assertIn("msg:one", self.d._intake)
        store.put("msg:one", dict(old, routed=True, status="已提交", turn="original"))
        store.put("msg:bad", dict(old, thread=[]))
        store.put("msg:two", dict(old, cid="two"))
        read = store.get

        def fail_one(k, *args):
            if k == "msg:one":
                raise OSError("secret")
            return read(k, *args)

        with (patch.object(store, "get", side_effect=fail_one),
              self.assertLogs("messages", "WARNING") as logs):
            rows = self.d._index_jobs()
            self.assertEqual(set(rows), {"msg:two"})
            self.assertEqual(self.d._intake, {"msg:two"})
        self.assertNotIn("secret", str(logs.output))
        self.assertNotIn("msg:one", str(logs.output))
        self.assertEqual(self.d._index_jobs()["msg:one"][2], "original")
        self.assertNotIn("msg:one", self.d._intake)
        store.put("msg:bad", dict(old, status="完成"))
        self.assertEqual(self.d._index_jobs()["msg:bad"][4], "完成")
        self.assertFalse(self.d._unread_rows)

    def test_broken_workspace_does_not_block_next_member(self):
        first = self.app.owner("deputy")
        second = self.app.owner(self.helper())
        directory = self.d.help.directory

        def broken(c):
            if c["cid"] == first["cid"]:
                raise AttributeError("secret")
            return directory(c)

        with (patch.object(self.d.help, "directory", side_effect=broken),
              self.assertLogs("messages", "WARNING")):
            self.d.help.scan()
        self.assertTrue((Path(second["cwd"]) / ".banzi-help" / "directory.json").is_file())

    def test_lost_delivery_write_does_not_replay_result(self):
        chat = self.receive(who="owner")
        self.pump(chat)
        turn = self.current(chat)
        turn["items"].append(dict(type="agentMessage", phase="final_answer", text="Done"))
        turn.update(status="completed", completedAt=turn["startedAt"] + 1)
        put = self.d.s.put

        def write(k, value):
            if k.startswith("msg:") and value["status"] in ("飞书已接受", "回执不明"):
                raise sqlite3.OperationalError("secret")
            return put(k, value)

        with (patch.object(self.d.s, "put", side_effect=write),
              self.assertLogs("messages", "WARNING")):
            self.d.work((chat["cid"], chat["thread"]))
        self.assertEqual(self.d.batch(chat["cid"])[0]["status"], "交付中")
        self.pump(chat, 3)
        self.assertEqual(self.d.batch(chat["cid"])[0]["status"], "回执不明")
        self.assertEqual([r["text"] for r in self.sent()], ["已读", "Done"])
        self.assertEqual(sum(op == "turn/start" for op, _ in self.log), 1)

    def test_worker_start_failure_does_not_block_next_job(self):
        a = self.app.owner("deputy")
        b = self.app.owner(self.helper())
        self.d.accept(a, "first", "First")
        self.d.accept(b, "second", "Second")
        created = Mock()
        with (patch("messages.threading.Thread", side_effect=[RuntimeError("secret"), created]),
              self.assertLogs("messages", "WARNING")):
            self.d._poll()
        created.start.assert_called_once()
        self.assertEqual([b["status"] for b in self.d.batch()], ["排队", "排队"])
