"""Check cleanup of intermediate forks using a synthetic app-server only."""

from copy import deepcopy
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import dialogs
import native
import provider_config
import settings


class ArchiveDuplicate(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(settings, "_standalone", True))
        self.enterContext(patch.object(provider_config, "active", return_value=None))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("live RPC")))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.member = dict(id="helper", ready=True, name="Example", archiveProject="project",
                           model="test", effort="medium")
        self.prepare()

    def prepare(self, visitor=False, group=False):
        mid = self.member["id"]
        uid = "e" * 64 if visitor else "owner"
        cwd = self.root / "项目" / (uid if visitor else "班长") / mid
        cwd.mkdir(exist_ok=True, parents=True)
        self.client = (native.Native(cwd, True, dict(name="profile", cwd=str(cwd))) if visitor
                       else native.Native(self.root))
        self.old = dict(member=mid, uid=uid, cid=uid + ":" + mid, cwd=str(cwd),
                        project=self.client.project(cwd.parent, "Test"), group=group,
                        thread="intermediate", continuedFrom="main")
        if visitor:
            self.old["verifiedProfile"] = "profile"
        self.new = dict(self.old, thread="latest")
        self.writer = self.client._connect()
        self.writer.call = Mock(side_effect=self.rpc)
        self.client._connect = Mock(return_value=self.writer)
        self.writer.close = Mock()
        self.calls, self.goals, self.resumed = [], {}, []
        self.hook = None

        def complete(tid):
            return dict(id=tid, status="completed", completedAt=5, items=[
                dict(type="userMessage", id="q", content=[dict(type="text", text="Test")]),
                dict(type="commandExecution", id="tool", status="completed"),
                dict(type="agentMessage", id="a", text="OK")])

        self.rows = {
            tid: dict(id=tid, name=dialogs.continued_name(self.member["name"], tid),
                      path=str(self.root / "sessions" / ("rollout-" + tid + ".jsonl")),
                      status=dict(type="notLoaded"), projectId="project", cwd=str(cwd),
                      ephemeral=False, originator="banzi_community", updatedAt=10,
                      forkedFromId=parent, turns=[complete("one")])
            for tid, parent in (("intermediate", "main"), ("latest", "intermediate"))
        }
        self.rows["latest"]["turns"].append(complete("two"))

    def rpc(self, method, **params):
        tid = params["threadId"]
        self.calls.append((method, tid))
        row = self.rows[tid]
        if method == "thread/read":
            data = dict(thread=row)
        elif method == "thread/queue/list":
            data = dict(data=[], nextCursor=None)
        elif method == "thread/goal/get":
            data = dict(goal=self.goals.get(tid))
        elif method == "thread/resume":
            self.resumed.append(tid)
            # The app-server advances updatedAt and Windows canonicalizes
            # the rollout path even if resume did not add a single item.
            row["updatedAt"] += 1
            data = dict(thread=row, cwd=row["cwd"], approvalPolicy="on-request",
                        activePermissionProfile=dict(id=":workspace"), approvalsReviewer="auto_review",
                        sandbox=dict(type="workspaceWrite", networkAccess=False),
                        runtimeWorkspaceRoots=[row["cwd"]])
        elif method == "thread/archive":
            self.assertEqual(params, {"threadId": "intermediate"})
            self.assertEqual(self.resumed, ["intermediate", "latest"])
            row["path"] = str(self.root / "archived_sessions" / Path(row["path"]).name)
            data = {}
        else:
            self.fail(method)
        data = deepcopy(data)
        if method == "thread/read" and tid in self.resumed:
            data["thread"]["path"] = "\\\\?\\" + row["path"]
        if self.hook:
            self.hook(method, tid, data)
        return data

    def run_cleanup(self):
        return self.client.archive_duplicate(self.member, self.old, self.new)

    def skipped(self):
        self.assertIs(self.run_cleanup(), False)
        self.assertFalse(any(m == "thread/archive" for m, _ in self.calls))

    def test_same_proof_for_owner_dm_and_group_no_second_archive(self):
        for visitor, group in ((False, False), (True, False), (True, True)):
            with self.subTest(visitor=visitor, group=group):
                self.prepare(visitor, group)
                self.assertIs(self.run_cleanup(), True)
                self.writer.close.assert_called_once()
                self.assertEqual(self.calls.count(("thread/archive", "intermediate")), 1)
                self.assertNotIn(("thread/archive", "latest"), self.calls)
                self.calls.clear()
                self.skipped()

    def test_original_active_and_unrelated_bindings_are_not_candidates(self):
        for patch_data in (dict(thread="main"), dict(thread="latest"), dict(uid="other"),
                           dict(continuedFrom="other"), dict(group=True), dict(dialog="other"),
                           dict(project="other"), dict(continuedFrom="")):
            with self.subTest(patch_data=patch_data), patch.dict(self.old, patch_data):
                self.skipped()
                self.client._connect.assert_not_called()
        for tid in self.rows:
            with patch.dict(self.client.writers, {tid: object()}):
                self.skipped()
                self.client._connect.assert_not_called()

    def test_moved_renamed_archived_or_active_threads_do_not_resume(self):
        for tid, row in self.rows.items():
            for patch_data in (
                dict(name="Custom"), dict(projectId="other"), dict(section={"id": "manual"}),
                dict(archived=True), dict(ephemeral=True), dict(originator="other"),
                dict(cwd=str(self.root)), dict(attachedToThreadId="other"), dict(path="other"),
                dict(parentThreadId="other"), dict(status=dict(type="active")),
                dict(canAcceptDirectInput=False), dict(nextCursor="next")
            ):
                with self.subTest(tid=tid, change=patch_data), patch.dict(row, patch_data):
                    self.skipped()
            with patch.dict(self.goals, {tid: dict(status="paused")}):
                self.skipped()
        with patch.dict(self.rows["latest"], forkedFromId="other"):
            self.skipped()
        self.assertEqual(self.resumed, [])

    def test_missing_partial_divergent_incomplete_and_new_desktop_history(self):
        for change in ("no_progress", "incomplete", "tool", "new_input", "truncated"):
            with self.subTest(change=change):
                self.prepare()
                turns = self.rows["latest"]["turns"]
                if change == "no_progress":
                    turns.pop()
                elif change == "incomplete":
                    turns[-1].update(status="interrupted", completedAt=None)
                elif change == "tool":
                    turns[0]["items"][1].update(status="failed")
                elif change == "truncated":
                    turns[0]["itemsView"] = "notLoaded"
                else:
                    self.rows["intermediate"]["turns"].append(dict(turns[-1], id="manual"))
                self.skipped()
                self.assertEqual(self.resumed, [])

    def test_lock_race_lost_connection_pending_queue_and_changed_history(self):
        for target in self.rows:
            for change in ("conflict", "disconnect", "queued", "renamed", "history", "goal"):
                with self.subTest(target=target, change=change):
                    self.prepare()

                    def hook(method, tid, data):
                        if target != tid or not self.resumed:
                            return
                        if change == "conflict" and method == "thread/resume":
                            raise native.OtherWriter()
                        if change == "disconnect":
                            raise native.Unknown()
                        if change == "queued" and method == "thread/queue/list":
                            data["nextCursor"] = "more"
                        if change == "goal" and method == "thread/goal/get":
                            data["goal"] = dict(status="active")
                        if method == "thread/read":
                            if change == "renamed":
                                data["thread"]["name"] = "new"
                            if change == "history":
                                data["thread"]["turns"][0]["items"] = []

                    self.hook = hook
                    self.skipped()
                    self.writer.close.assert_called_once()

    def test_lost_or_unverified_archive_is_unknown_without_retry(self):
        for mode in ("lost", "wrong_path", "not_confirmed"):
            with self.subTest(mode=mode):
                self.prepare()

                def hook(method, tid, data):
                    if method == "thread/archive":
                        if mode == "lost":
                            raise native.Unknown()
                        self.rows[tid]["path"] = ("archived_sessions/wrong.jsonl"
                                                  if mode == "wrong_path" else "sessions/live.jsonl")

                self.hook = hook
                with self.assertRaises(native.Unknown):
                    self.run_cleanup()
                self.assertEqual(self.calls.count(("thread/archive", "intermediate")), 1)
                self.writer.close.assert_called_once()
