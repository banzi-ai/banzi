"""Continuation diagnostics using an isolated store and synthetic messages."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import dialogs
from native import Rejected, Unknown
from team import Store


class ContinuationAudit(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.s = Store(root, SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(self.s.db.close)
        self.team = SimpleNamespace(s=self.s)
        self.chat = dict(cid="room:member", uid="room", member="member", group=True,
                         thread="original-000000", project="example", cwd="private-path")

    def message(self, status, **extra):
        job = dict(id="msg:example", client="private-client", cid=self.chat["cid"],
                   thread=self.chat["thread"], status=status, text="private-text",
                   files=["private-file"], **extra)
        self.s.put(job["id"], job)
        return job

    def test_all_causes_are_recorded_without_conversation_data(self):
        chat, team = self.chat, self.team
        slot, _ = dialogs._continuations(team, chat)
        self.s.put(slot, ["legacy-000001"])
        cases = [
            ("idle_writer_conflict", "idle", -32600),
            ("idle_queue_withdrawn", "idle", -32600),
            ("steer_declined", "active", None),
            ("queue_withdrawn", "active", None),
            ("context_window_exceeded", "failed", "contextWindowExceeded"),
            ("http_413", "failed", 413),
        ]
        for i, (reason, state, code) in enumerate(cases, 2):
            source = dialogs.execution(team, chat)
            target = f"thread-{i:06}"
            if state == "failed":
                job = self.message("已提交", turn="private-turn", recovery="creating",
                                   executionThread=source["thread"])
                dialogs.recover_failed(team, chat, source, target, job, "private-note",
                                       "private-marker", reason=reason)
            elif reason in ("queue_withdrawn", "idle_queue_withdrawn"):
                job = self.message("核实中", handoff="creating", queue_text="private-text",
                                   guideReason="private-error")
                dialogs.handoff(team, chat, source, target, [job], idle=state == "idle")
            else:
                job = self.message("提交中")
                dialogs.continue_idle(team, chat, source, target, [job], reason=reason)
            self.assertEqual(self.s.get(job["id"])["executionThread"], target)
            rows = dialogs.continuation_audit(team, chat)
            self.assertEqual(len(rows), i)
            self.assertEqual(rows[0], dict(source="000000", target="000001",
                                           reason="unknown", at=None, parentState=None, code=None))
            at = rows[-1]["at"]
            self.assertGreater(at, 0)
            self.assertEqual(rows[-1], dict(source=source["thread"][-6:], target=target[-6:],
                                            reason=reason, parentState=state, code=code, at=at))
        entries = {k: self.s.get(k) for k in self.s.keys("continuation-audit:")}
        self.assertEqual(len(entries), len(cases))
        for event in entries.values():
            self.assertEqual(set(event), {"reason", "at", "parentState", "code"})
        for private in ("private-", "thread-", "room", "member", "example"):
            self.assertNotIn(private, json.dumps([rows, entries]))

    def test_only_matching_binding_and_edge_can_load_an_event(self):
        chat, team = self.chat, self.team
        dialogs.continue_idle(team, chat, chat, "child", [self.message("提交中")],
                              reason="idle_writer_conflict")
        for alternative in (dict(project="changed"), dict(dialog="other"), dict(group=False),
                            dict(cid="owner:member", uid="owner"), dict(cwd="other")):
            other = dict(chat, **alternative)
            slot, _ = dialogs._continuations(team, other)
            self.s.put(slot, ["child"])
            self.assertEqual(dialogs.continuation_audit(team, other)[0]["reason"], "unknown")
        slot, _ = dialogs._continuations(team, chat)
        self.s.put(slot, ["intermediate", "child"])
        self.assertEqual([row["reason"] for row in dialogs.continuation_audit(team, chat)],
                         ["unknown", "unknown"])
        self.s.put(slot, ["child"])
        self.s.put(self.s.keys("continuation-audit:")[0], dict(reason=["invalid"]))
        self.assertEqual(dialogs.continuation_audit(team, chat)[0]["reason"], "unknown")

    def test_failed_transaction_leaves_no_event_or_successor(self):
        job = self.message("提交中")
        self.s.db.execute("""
            CREATE TRIGGER fail_job BEFORE INSERT ON kv WHEN NEW.k='msg:example'
            BEGIN SELECT RAISE(ABORT, 'test failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            dialogs.continue_idle(self.team, self.chat, self.chat, "child", [job],
                                  reason="idle_writer_conflict")
        self.assertEqual(self.s.keys("continuation-audit:"), [])
        self.assertEqual(dialogs.execution(self.team, self.chat), self.chat)
        self.assertNotIn("executionThread", job)
        self.assertEqual(self.s.get(job["id"]), job)
        with self.assertRaises(Rejected):
            dialogs.continue_idle(self.team, self.chat, self.chat, "child", [job],
                                  reason="private-error")
        self.assertEqual(self.s.keys("continuation-audit:"), [])

    def archive_fixture(self):
        self.enterContext(patch("settings.desktop", return_value=True))
        self.member = dict(id=self.chat["member"], ready=True, name="Sample")
        self.api = SimpleNamespace(archive_duplicate=Mock(return_value=True))

    def fork(self, tid, reason="idle_writer_conflict"):
        active = dialogs.execution(self.team, self.chat)
        dialogs.continue_idle(self.team, self.chat, active, tid, [self.message("提交中")],
                              reason=reason)

    def archive(self, *delivered):
        return dialogs.archive_one(self.team, self.chat, self.member, self.api, set(delivered))

    def test_archive_only_removes_confirmed_duplicate_from_active_chain(self):
        self.archive_fixture()
        team, chat = self.team, self.chat
        self.fork("older")
        self.assertFalse(self.archive(chat["thread"], "older"))
        self.api.archive_duplicate.assert_not_called()
        older = dialogs.execution(team, chat)
        self.fork("latest")
        latest = dialogs.execution(team, chat)
        rows = dialogs.continuation_audit(team, chat)
        self.assertTrue(self.archive(chat["thread"], "older", "latest"))
        self.api.archive_duplicate.assert_called_once()
        self.assertEqual(self.api.archive_duplicate.call_args.args[1:], (older, latest))
        self.assertEqual(dialogs._continuations(team, chat)[1], ["latest"])
        self.assertEqual(dialogs.continuation_audit(team, chat), rows)
        self.assertEqual(dialogs.execution_for_receipt(team, chat, "older"), older)
        self.assertEqual(dialogs.execution(team, chat), latest)
        self.assertFalse(self.archive(chat["thread"], "older", "latest"))
        self.api.archive_duplicate.assert_called_once()

    def test_community_archive_requires_a_matching_managed_project(self):
        import local_sidebar
        self.archive_fixture()
        self.enterContext(patch("settings.desktop", return_value=False))
        self.fork("older")
        older = local_sidebar._slot(dialogs.execution(self.team, self.chat))
        self.fork("latest")
        latest = local_sidebar._slot(dialogs.execution(self.team, self.chat))
        placement = dict(section="section", project="managed")
        self.s.put(local_sidebar.SECTION, dict(id="section"))
        self.s.put(older, placement)
        self.assertFalse(self.archive("older", "latest"))
        for value in ("manual", dict(placement, flat=True), dict(placement, project="outside"),
                      dict(placement, section="unmanaged")):
            self.s.put(latest, value)
            self.assertFalse(self.archive("older", "latest"))
        self.api.archive_duplicate.assert_not_called()
        self.s.put(latest, placement)
        self.assertTrue(self.archive("older", "latest"))
        self.assertEqual(self.api.archive_duplicate.call_args.args[0]["archiveProject"], "managed")

    def test_archive_requires_both_deliveries_and_a_delivered_head(self):
        self.archive_fixture()
        self.fork("older")
        source = dialogs.execution(self.team, self.chat)
        job = self.message("核实中", handoff="creating", queue_text="follow-up")
        dialogs.handoff(self.team, self.chat, source, "next", [job], idle=True)
        child = dialogs.execution(self.team, self.chat)
        self.fork("head", "steer_declined")
        all_ids = {"older", "next", "head"}
        for missing in all_ids:
            self.assertFalse(self.archive(*(all_ids - {missing})))
        self.api.archive_duplicate.assert_not_called()
        self.api.archive_duplicate.return_value = False
        self.assertFalse(self.archive(*all_ids))
        self.assertEqual(self.api.archive_duplicate.call_args.args[1:], (source, child))
        self.assertEqual(dialogs._continuations(self.team, self.chat)[1], ["older", "next", "head"])
        self.api.archive_duplicate.return_value = True
        self.assertTrue(self.archive(*all_ids))
        self.assertEqual(dialogs._continuations(self.team, self.chat)[1], ["next", "head"])

    def test_archive_never_guesses_from_missing_active_or_size_recovery_records(self):
        self.archive_fixture()
        slot, _ = dialogs._continuations(self.team, self.chat)
        self.s.put(slot, ["legacy", "manual"])
        self.fork("steered", "steer_declined")
        active = dialogs.execution(self.team, self.chat)
        job = self.message("核实中", handoff="creating", queue_text="follow-up")
        dialogs.handoff(self.team, self.chat, active, "withdrawn", [job])
        active = dialogs.execution(self.team, self.chat)
        job = self.message("已提交", turn="prior", recovery="creating", executionThread="withdrawn")
        dialogs.recover_failed(self.team, self.chat, active, "small", job, "note", "marker",
                               reason="http_413")
        self.assertFalse(self.archive("legacy", "manual", "steered", "withdrawn", "small"))
        self.api.archive_duplicate.assert_not_called()

    def test_one_attempt_per_pass_and_no_replay_on_uncertain_archive(self):
        self.archive_fixture()
        for tid in ("older", "next", "head"):
            self.fork(tid)
        self.api.archive_duplicate.side_effect = Unknown("response lost")
        self.assertFalse(self.archive("older", "next", "head"))
        self.api.archive_duplicate.assert_called_once()
        first = self.api.archive_duplicate.call_args.args[1]["thread"]
        self.assertIn(first, ("older", "next"))
        self.assertFalse(self.archive("older", "next", "head"))
        self.assertFalse(self.archive("older", "next", "head"))
        attempts = [call.args[1]["thread"] for call in self.api.archive_duplicate.call_args_list]
        self.assertEqual(attempts.count(first), 1)
        self.assertNotIn("head", attempts)
        self.assertEqual(dialogs._continuations(self.team, self.chat)[1], ["older", "next", "head"])
