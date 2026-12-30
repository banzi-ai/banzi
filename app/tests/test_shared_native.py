"""Offline worker tests. Only generated workspaces and simulated stdio traffic."""

import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch


HERE = Path(__file__).resolve().parent.parent
HOST = HERE / "native.py"


def load(path):
    config = types.ModuleType("settings")
    config.tr = lambda a, b: a
    config.desktop = lambda: True
    config.VERSION = "0.2.0-alpha.1"
    runtime = types.ModuleType("codex_runtime")
    runtime.child_environment = lambda exe, env: dict(env)
    runtime.is_outdated = lambda exe: False
    module = types.ModuleType("offline_writer")
    with patch.dict(sys.modules, settings=config, codex_runtime=runtime):
        exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    return module


def new_id():
    return str(uuid.uuid4())


class _WriterFixture:
    def setUp(self):
        self.ctx = ExitStack()
        self.addCleanup(self.ctx.close)
        # Windows may return an 8.3 alias for TEMP. Fixtures must use the same
        # canonical root as launch.prepare and the live binding checks.
        root = Path(self.ctx.enter_context(tempfile.TemporaryDirectory())).resolve(strict=True)
        self.ctx.enter_context(patch.dict(os.environ, HOME=str(root), LOCALAPPDATA=str(root), USERPROFILE=str(root)))
        self.root = root
        self.host = h = load(HOST)
        self.n = n = load(HOST)
        # Same shared exception, context and connection identities as live_units.
        for name in ("Rejected", "Unknown", "Busy", "OtherWriter", "GuidePending", "_task_connection"):
            setattr(n, name, getattr(h, name))
        n._HostConnection = h._Connection
        n._Connection = type("VersionWriter", (n._Connection, h._Connection), {})
        self.ctx.enter_context(h.task_writer(n._Connection))
        self.ctx.enter_context(patch.object(n.threading, "Thread"))
        self.spawn = self.ctx.enter_context(patch.object(n.subprocess, "Popen"))
        self.spawn.return_value.poll.return_value = None
        self.mock_exe = self.ctx.enter_context(patch.object(n, "codex_executable", return_value="native.exe"))
        self.exe = Path(sys.executable).resolve()
        self.script = root / "transport.py"
        self.argv = (str(self.exe), "-I", "-B", "-X", "utf8", str(self.script))
        if self._testMethodName != "test_descriptor":
            self.adapter = self.ctx.enter_context(patch.object(n, "_shared_adapter", return_value=self.argv))
        self.api = h.Native(root)
        self.api.report_bridge = Mock()
        self.api._enqueue = self.api._idle_handoff = Mock(side_effect=AssertionError("unexpected fallback"))
        self.calls = []
        self.requests = []
        self.errors = {}
        self.active = None
        self.gateway = None
        self.resume_extra = {}
        self.meta_extra = {}
        self.chat_for(uuid.uuid4().hex)

        def write(conn, proc, obj):
            method = obj["method"]
            self.calls.append(method)
            self.requests.append(obj)
            if self.gateway:
                self.gateway.client(json.dumps(obj))
            if method == "initialized":
                return
            if method == "initialize" and conn._shared:
                self.assertEqual(obj["params"]["capabilities"], {"experimentalApi": True})
            result = {}
            thread = dict(id=self.tid, projectId=self.c["project"], cwd=self.cwd, turns=[],
                          status={"type": "idle"})
            if self.active:
                thread.update(status={"type": "active"}, turns=[dict(id=self.active, status="inProgress")])
            thread.update(self.meta_extra)
            if method == "config/read":
                self.assertEqual(obj["params"], {"includeLayers": False})
                result = dict(config={"features": {"hooks": False}, "notify": False})
            elif method == "thread/read":
                result = dict(thread=thread)
            elif method == "thread/resume":
                result = dict(thread=thread, model="mock", cwd=self.cwd, runtimeWorkspaceRoots=[self.cwd],
                              sandbox=dict(type="workspaceWrite", networkAccess=False),
                              activePermissionProfile=dict(id=":workspace"),
                              approvalPolicy="on-request", approvalsReviewer="auto_review")
                result.update(self.resume_extra)
            elif method == "thread/queue/list":
                result = dict(data=[], nextCursor=None)
            elif method == "turn/start":
                self.active = new_id()
                result = dict(turn={"id": self.active})
            elif method == "turn/steer":
                result = dict(turnId=self.active)
            reply = self.errors.get(method, dict(result=result))
            if self.gateway:
                if method == "config/read":
                    reply["result"]["config"]["unrelated"] = "must-not-cross"
                reply = json.loads(self.gateway.server(json.dumps(dict(reply, id=obj["id"]))))
                if method == "config/read":
                    self.assertNotIn("unrelated", reply["result"]["config"])
            conn.wait[obj["id"]].put(reply)

        self.ctx.enter_context(patch.object(n._Connection, "_write", write))

    def chat_for(self, mid):
        cwd = self.root / "项目" / "班长" / mid
        cwd.mkdir(parents=True, exist_ok=True)
        self.cwd, self.tid = str(cwd), new_id()
        self.m = dict(id=mid, model="mock", effort=None, ready=True)
        self.c = dict(member=mid, cid="owner:" + mid, uid="owner", project="mock-project",
                      cwd=self.cwd, thread=self.tid)

    def send(self, kind="send"):
        note = "【协作】synthetic" if kind == "send_collaboration" else "【飞书】synthetic"
        payload = [dict(type="text", text=note, text_elements=[])]
        return getattr(self.api, kind)(self.m, self.c, payload, new_id())

    def standalone(self, *, project=None, local=True):
        import provider_config

        self.ctx.enter_context(patch.object(self.n.settings, "desktop", return_value=False))
        self.ctx.enter_context(patch.object(self.host.settings, "desktop", return_value=False))
        self.home = self.root / ".codex"
        self.home.mkdir()
        self.root = self.root / "BanziCommunity"
        dedicated = self.root / ".codex-community"
        dedicated.mkdir(parents=True)
        self.ctx.enter_context(patch.dict(os.environ, CODEX_HOME=str(dedicated), BANZI_SHARED_DESKTOP="1",
                                         PRIVATE_TOKEN="mock", OPENAI_API_KEY="mock"))
        self.ctx.enter_context(patch.object(provider_config, "_current", None))
        self.ctx.enter_context(patch.object(provider_config, "_local",
                                            (dedicated, self.home) if local else None))
        self.route = self.ctx.enter_context(patch.object(self.n, "_verified_route", return_value=True))
        self.api = self.host.Native(self.root)
        self.chat_for("deputy")
        self.c["project"] = "local-" + self.n.key(str(Path(self.cwd).parent))
        self.meta_extra.update(projectId=project)

    def visualizations(self, codex):
        pv = codex / "visualizations" / "2026" / "01" / "02" / self.tid
        pv.mkdir(parents=True)
        session = codex / "sessions" / ("rollout-" + self.tid + ".jsonl")
        session.parent.mkdir()
        roots = [self.cwd, str(pv)]
        saved = dict(model="mock", cwd=self.cwd, runtime_workspace_roots=roots,
                     permission_profile=dict(network="restricted", file_system=dict(type="restricted",
                         entries=[dict(access="write", path=dict(type="path", path=p)) for p in roots])),
                     approval_policy="on-request", approvals_reviewer="auto_review",
                     active_permission_profile=dict(id=":workspace"))
        session.write_text(json.dumps(dict(type="event_msg",
                           payload=dict(type="thread_settings_applied", thread_settings=saved))), "utf8")
        self.meta_extra.update(path=str(session))
        self.resume_extra.update(runtimeWorkspaceRoots=roots,
                                 sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=roots))
        return session


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class SharedWriter(_WriterFixture, unittest.TestCase):
    def test_community_gateway_exchange(self):
        try:
            from shared_gateway import Worker
        except ModuleNotFoundError as exc:
            if exc.name.split(".")[0] in {"psutil", "websockets"}:
                self.skipTest("Optional desktop gateway not installed in test environment")
            raise
        self.standalone(project="server-project")
        self.gateway = Worker(dict(self.c, standalone=True), home=self.home)
        self.assertEqual(self.send()[1], "已提交")
        self.assertEqual(self.send(), (self.active, "插话"))
        self.assertEqual(self.calls[:4], ["initialize", "initialized", "config/read", "thread/read"])
        self.assertEqual(self.calls.count("turn/start"), 1)
        self.assertEqual(self.calls.count("turn/steer"), 1)
        self.assertEqual(self.gateway.project, "server-project")
        self.assertEqual(self.gateway.active, self.active)
        self.assertTrue(self.gateway.local_policy_checked)

    def test_local_owner_without_server_project(self):
        self.standalone()
        self.assertEqual(self.send()[1], "已提交")
        self.assertEqual(self.spawn.call_args.args[0], [*self.argv, "--thread", self.tid])
        env = self.spawn.call_args.kwargs["env"]
        self.assertNotIn("PRIVATE_TOKEN", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("CODEX_HOME", env)
        init = next(o["params"] for o in self.requests if o["method"] == "initialize")
        self.assertEqual(init["clientInfo"]["name"], "banzi_community")
        args = next(o["params"] for o in self.requests if o["method"] == "thread/resume")
        self.assertEqual(args["config"], {"model_provider": "openai", "features.hooks": False,
                                          "notify": []})
        self.assertNotIn("projectId", args)
        self.assertEqual(self.send(), (self.active, "插话"))
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()

    def test_local_owner_with_existing_project(self):
        self.standalone(project="already-assigned")
        self.active = new_id()
        self.assertEqual(self.send(), (self.active, "插话"))
        self.meta_extra.update(projectId="changed")
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls.count("turn/steer"), 1)
        self.assertNotIn("turn/start", self.calls)
        self.assertNotIn("thread/metadata/update", self.calls)

    def test_local_grouping_cannot_become_a_codex_project(self):
        self.standalone()
        self.meta_extra.update(projectId=self.c["project"])
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertNotIn("thread/resume", self.calls)
        self.c["project"] = "local-wrong"
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertNotIn("turn/start", self.calls)

    def test_local_hook_guard(self):
        self.standalone()
        for cfg in ({}, {"features": {"hooks": True}, "notify": False},
                    {"features": {"hooks": False}, "notify": True}):
            self.errors = {"config/read": {"result": {"config": cfg}}}
            with self.assertRaises(self.n.Rejected):
                self.send()
        self.assertNotIn("thread/read", self.calls)
        self.assertNotIn("turn/start", self.calls)
        self.mock_exe.assert_not_called()

    def test_server_project_cannot_change_during_resume(self):
        self.standalone(project="original")
        self.resume_extra.update(thread=dict(id=self.tid, cwd=self.cwd, projectId=None))
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertNotIn("turn/start", self.calls)

    def test_verified_api_preserves_route_and_never_passes_key_to_adapter(self):
        import provider_config

        self.standalone()
        api = provider_config.Provider("https://fixture.invalid/v1", "custom", "medium", "fixture-only")
        with patch.object(provider_config, "_current", api):
            self.assertEqual(self.send()[1], "已提交")
            self.route.assert_called_with(self.home, api)
            resume = next(x["params"] for x in self.requests if x["method"] == "thread/resume")
            self.assertEqual(resume["config"]["model_provider"], "banzi_api")
            self.assertNotIn(api.key, repr(self.spawn.call_args))
            self.assertNotIn(api.key, repr(self.requests))

    def test_wrong_provider_blocks_before_input(self):
        self.standalone()
        self.route.return_value = False
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.spawn.assert_not_called()
        self.assertFalse(self.requests)

    def test_unconfigured_test_connection_never_uses_shared(self):
        self.standalone(local=False)
        self.assertEqual(self.send()[1], "已提交")
        self.adapter.assert_not_called()
        self.assertEqual(self.spawn.call_args.args[0][:4], ["native.exe", "app-server", "--listen", "stdio://"])
        self.assertEqual(self.spawn.call_args.kwargs["env"]["CODEX_HOME"], str(self.root / ".codex-community"))

    def test_nonmatching_session_never_uses_shared(self):
        import provider_config

        self.standalone()
        for extra in ({"group": True}, {"uid": "other"}):
            self.n._Connection(self.root)._prepare_writer(self.m, dict(self.c, **extra))
        self.n._Connection(self.root, True)._prepare_writer(self.m, self.c)
        with patch.dict(os.environ, BANZI_SHARED_DESKTOP="0"):
            self.n._Connection(self.root)._prepare_writer(self.m, self.c)
        with patch.object(provider_config, "_current", object()):
            self.n._Connection(self.root)._prepare_writer(self.m, self.c)
        with patch.object(provider_config, "_local", (self.root / ".codex-community", self.root)):
            self.n._Connection(self.root)._prepare_writer(self.m, self.c)
        self.adapter.assert_not_called()
        self.spawn.assert_not_called()

    def test_multimember_and_fresh(self):
        for mid, kind in (("deputy", "send"), (uuid.uuid4().hex, "send_collaboration"),
                          ("legacy-member", "send_fresh")):
            self.chat_for(mid)
            if kind != "send":
                self.c["dialog"] = uuid.uuid4().hex
            if kind == "send_fresh":
                self.c["continuedFrom"] = new_id()
            self.active = None
            turn, action = self.send(kind)
            self.assertEqual((turn, action), (self.active, "已提交"))
            self.assertEqual(self.spawn.call_args.args[0], [*self.argv, "--thread", self.tid])
            self.assertIsInstance(self.api.writers[self.tid], self.n._Connection)
        self.assertEqual(len(self.api.writers), 3)
        self.assertEqual(self.calls.count("turn/start"), 3)
        self.mock_exe.assert_not_called()

    def test_view_steer_and_watch(self):
        view = object.__new__(self.n.Native)
        view.__dict__ = vars(self.api)
        host = self.api
        self.api = view
        self.c.update(continuedFrom=new_id(), dialog=uuid.uuid4().hex)
        self.meta_extra.update(forkedFromId=new_id())
        self.active = new_id()
        self.assertEqual(self.send(), (self.active, "插话"))
        w = host.writers[self.tid]
        self.assertIsNone(w._respond(w.proc, dict(method="item/permissions/requestApproval",
                                                 id="a", params=dict(threadId=self.tid))))
        with self.assertRaises(self.n.Rejected):
            w.call("thread/read", threadId=new_id())
        with self.assertRaises(self.n.Rejected):
            w.call("thread/fork", threadId=self.tid)
        with self.assertRaises(self.n.Rejected):
            w.read(dict(self.c, dialog=uuid.uuid4().hex))
        self.adapter.return_value = None
        self.assertEqual(self.send(), (self.active, "插话"))
        self.spawn.assert_called_once()
        self.adapter.assert_called_once()
        for tid in (new_id(), self.tid):
            w._notice(w.proc, dict(method="turn/completed",
                                   params=dict(threadId=tid, turn=dict(id=self.active, status="completed"))))
            self.assertEqual(w.confirmed(self.tid), tid == self.tid)
        self.api._watch(self.c, w)
        self.assertNotIn(self.tid, host.writers)
        self.assertEqual(self.calls.count("turn/steer"), 2)
        self.assertNotIn("turn/start", self.calls)

    def test_inflight_native_and_reader(self):
        self.adapter.return_value = None
        self.send()
        self.adapter.return_value = self.argv
        self.assertEqual(self.send(), (self.active, "插话"))
        self.assertEqual(self.spawn.call_args.args[0], ["native.exe", "app-server", "--listen", "stdio://"])
        self.assertIsNone(self.api.writers[self.tid]._shared)
        r = self.n.Native(self.root).reader
        r.read(self.c)
        self.assertIsNone(r._shared)
        self.adapter.assert_called_once()

    def test_ineligible(self):
        for guest, desktop, extra in ((True, True, {}), (False, False, {}), (False, True, {"group": True}),
                                      (False, True, {"uid": "guest"})):
            with patch.object(self.n.settings, "desktop", return_value=desktop):
                self.n._Connection(self.root, guest)._prepare_writer(self.m, dict(self.c, **extra))
        self.adapter.assert_not_called()
        for extra in (dict(thread="invalid"), dict(member="../outside"), dict(archived=True),
                      dict(cid="owner:other"), dict(verifiedProfile="guest"), dict(cwd=str(self.root)),
                      dict(project=""), dict(continuedFrom=self.tid)):
            with self.assertRaises(self.n.Rejected):
                self.n._Connection(self.root)._prepare_writer(self.m, dict(self.c, **extra))
        for extra in (dict(ready=False), dict(retired=True), dict(id="different")):
            with self.assertRaises(self.n.Rejected):
                self.n._Connection(self.root)._prepare_writer(dict(self.m, **extra), self.c)
        self.spawn.assert_not_called()

    def test_rejection_no_fork_or_retry(self):
        for method, kind in (("thread/resume", "send"), ("thread/resume", "send_collaboration"),
                             ("turn/start", "send"), ("turn/steer", "send")):
            self.calls.clear()
            self.errors = {method: dict(error=dict(code=-32600, message="already has an active writer"))}
            self.active = new_id() if method == "turn/steer" else None
            with self.assertRaises(self.n.Rejected) as err:
                self.send(kind)
            self.assertIs(type(err.exception), self.n.Rejected)
            self.assertEqual(self.calls.count(method), 1)
            self.assertEqual(self.calls[-1], method)
        self.api._enqueue.assert_not_called()
        self.mock_exe.assert_not_called()

    def test_lost_receipt(self):
        self.errors["turn/start"] = None
        with self.assertRaises(self.n.Unknown):
            self.send()
        w = self.api.writers[self.tid]
        self.assertTrue(w.pending_client)
        w.proc = None
        with self.assertRaises(self.n.Unknown):
            w.read(self.c)
        self.spawn.assert_called_once()
        self.assertEqual(self.calls.count("turn/start"), 1)

    def test_stale_receipt(self):
        self.errors["turn/start"] = dict(result=dict(turn=dict(id=new_id(), threadId=new_id())))
        with self.assertRaises(self.n.Unknown):
            self.send()
        self.assertTrue(self.api.writers[self.tid].pending_client)

    def test_missing_transport(self):
        self.spawn.side_effect = FileNotFoundError()
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()

    def test_scope_fails_before_input(self):
        for extra in (dict(projectId="unrelated"), dict(id=new_id()), dict(archived=True),
                      dict(attachedToThreadId=new_id()), dict(cwd=str(self.root))):
            self.meta_extra = extra
            with self.assertRaises(self.n.Rejected):
                self.send()
        self.assertNotIn("thread/resume", self.calls)
        self.meta_extra = {}
        for extra in (dict(approvalPolicy="never"), dict(approvalsReviewer="user"),
                      dict(runtimeWorkspaceRoots=[self.cwd, str(self.root)]),
                      dict(sandbox=dict(type="workspaceWrite", networkAccess=True))):
            self.resume_extra = extra
            with self.assertRaises(self.n.Rejected):
                self.send()
        self.assertNotIn("turn/start", self.calls)

    def test_visualizations(self):
        session = self.visualizations(self.root / ".codex")
        self.assertEqual(self.send()[1], "已提交")
        w = self.api.writers[self.tid]
        session.write_text("{}", "utf8")
        with self.assertRaises(self.n.Rejected):
            w.verify(dict(self.resume_extra, thread=dict(id=self.tid, cwd=self.cwd,
                     projectId=self.c["project"], path=str(session)), model="mock"), self.c)

    def test_descriptor(self):
        try:
            import win32api
            import win32con
            import win32security as sec
        except ImportError:
            self.skipTest("pywin32 required to generate the ACL test fixture")

        base = self.root / "BanziSharedDesktop"
        folder = base / "current"
        base.mkdir()
        token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        me = sec.ConvertSidToStringSid(sec.GetTokenInformation(token, sec.TokenUser)[0])
        acl = sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
            "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;" + me + ")", sec.SDDL_REVISION_1)
        sec.SetFileSecurity(str(base), sec.DACL_SECURITY_INFORMATION |
                            sec.PROTECTED_DACL_SECURITY_INFORMATION, acl)
        folder.mkdir()
        self.assertIsNone(self.n._shared_adapter())
        script = folder / "transport.py"
        script.write_bytes(b"# inert")
        desc = folder / "descriptor.json"
        cfg = dict(version=1, python=str(self.exe), python_sha256=hashlib.sha256(self.exe.read_bytes()).hexdigest(),
                   transport_sha256=hashlib.sha256(script.read_bytes()).hexdigest())
        desc.write_text(json.dumps(cfg), "utf8")
        self.assertIsNone(self.n._shared_adapter())
        (folder / "active.dpapi").write_bytes(b"test")
        observed = sec.GetFileSecurity(str(base), sec.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
        if any(sec.ConvertSidToStringSid(observed.GetAce(i)[-1]) not in {me, "S-1-5-18"}
               for i in range(observed.GetAceCount())):
            # Restricted Windows sandboxes may add their own directory ACEs.
            # The real worker must reject these even for a matching script.
            with self.assertRaises(self.n.Rejected):
                self.n._shared_adapter()
            self.skipTest("The operating environment replaced the requested private ACL")
        self.assertEqual(self.n._shared_adapter(), (*self.argv[:-1], str(script)))
        with patch.object(self.n.settings, "desktop", return_value=False):
            self.assertIsNone(self.n._shared_adapter())
        for changes in (dict(python="python.exe"), dict(python_sha256="bad"),
                        dict(transport_sha256="bad"), dict(version=True)):
            desc.write_text(json.dumps(dict(cfg, **changes)), "utf8")
            with self.assertRaises(self.n.Rejected):
                self.n._shared_adapter()
        desc.write_text(json.dumps(cfg), "utf8")
        with patch.object(self.n.settings, "desktop", return_value=False):
            other = self.root / "BanziCommunityShared"
            base.rename(other)
            self.assertEqual(self.n._shared_adapter(), (*self.argv[:-1], str(other / "current" / "transport.py")))
            other.rename(base)
        os.link(script, self.root / "second.py")
        with self.assertRaises(self.n.Rejected):
            self.n._shared_adapter()


class MacSharedWriter(_WriterFixture, unittest.TestCase):
    def setUp(self):
        import provider_config
        import settings
        import shared_mac_route

        super().setUp()
        self.standalone()
        os.environ.pop("BANZI_SHARED_DESKTOP", None)
        self.ctx.enter_context(patch.object(settings, "data_root", return_value=self.root))
        self.ctx.enter_context(patch.object(sys, "platform", "darwin"))
        self.ctx.enter_context(patch.object(provider_config, "_source", self.home))
        self.ctx.enter_context(patch.object(provider_config, "_legacy", None))
        self.pin = "a" * 64
        self.delay = self.ctx.enter_context(patch.object(self.n.time, "sleep"))
        self.select = self.ctx.enter_context(patch.object(shared_mac_route, "select",
                                                          return_value=(self.argv, self.pin)))
        self.api._enqueue = self.api._idle_handoff = Mock(side_effect=AssertionError("unexpected fallback"))

    def test_owner_members_dialogs_and_handoffs(self):
        from shared_mac_route import PIN

        for mid, kind in (("deputy", "send"), ("deputy", "send_collaboration"),
                          ("legacy-member", "send_fresh"), (uuid.uuid4().hex, "send")):
            self.chat_for(mid)
            self.c["project"] = "local-" + self.n.key(str(Path(self.cwd).parent))
            if kind != "send":
                self.c["dialog"] = uuid.uuid4().hex
            if kind == "send_fresh":
                self.c["continuedFrom"] = new_id()
            previous = self.c.copy()
            self.active = None
            self.assertEqual(self.send(kind)[1], "已提交")
            self.assertEqual(self.c, previous)
            self.assertEqual(self.spawn.call_args.args[0], [*self.argv, "--thread", self.tid])
            self.assertEqual(self.spawn.call_args.kwargs["env"][PIN], self.pin)
            self.assertEqual(self.send(), (self.active, "插话"))
        self.assertEqual(len(self.api.writers), 4)
        self.assertEqual(self.calls.count("turn/start"), 4)
        self.assertEqual(self.calls.count("turn/steer"), 4)
        self.assertEqual(self.spawn.call_count, 4)
        self.mock_exe.assert_not_called()

    def test_legacy_api_keeps_dedicated_history(self):
        import provider_config

        os.environ.pop("OPENAI_BASE_URL", None)
        os.environ["OPENAI_API_KEY"] = "fixture-only-key"
        dedicated = self.root / ".codex-community"
        session = self.visualizations(dedicated)
        auth = self.home / "auth.json"
        auth.write_text('{"auth_mode":"chatgpt"}', encoding="utf8")
        original = session.read_bytes(), auth.read_bytes()
        probe = Mock(return_value=True)
        with provider_config.session(self.home, dedicated, "auto", probe=probe) as api:
            probe.assert_not_called()
            self.assertIsNone(provider_config.local_home(dedicated))
            self.assertEqual(api.key, "fixture-only-key")
            self.active = new_id()
            self.assertEqual(self.send(), (self.active, "插话"))
            self.select.assert_called_once_with(dedicated, api, optional=True)
            self.assertEqual(self.n._sessions(self.api.writers[self.tid]), dedicated / "sessions")
            resume = next(o["params"] for o in self.requests if o["method"] == "thread/resume")
            self.assertEqual(resume["config"]["model_provider"], "banzi_api")
            self.assertNotIn(api.key, repr(self.spawn.call_args))
            self.assertNotIn(api.key, repr(self.requests))
            self.assertNotIn("turn/start", self.calls)
            self.mock_exe.assert_not_called()
        self.assertEqual((session.read_bytes(), auth.read_bytes()), original)
        self.assertFalse((self.home / "sessions").exists())

    def test_local_sign_in_uses_local_history_even_with_a_shell_api_key(self):
        import provider_config

        os.environ.pop("OPENAI_BASE_URL", None)
        dedicated = self.root / ".codex-community"
        session = self.visualizations(self.home)
        original = session.read_bytes()
        with provider_config.session(self.home, dedicated, "auto", probe=lambda home: home == self.home) as api:
            self.assertIsNone(api)
            self.assertEqual(self.send()[1], "已提交")
            self.select.assert_called_once_with(self.home, None, optional=True)
            resume = next(o["params"] for o in self.requests if o["method"] == "thread/resume")
            self.assertEqual(resume["config"]["model_provider"], "openai")
            self.assertEqual(self.n._sessions(self.api.writers[self.tid]), self.home / "sessions")
        self.assertEqual(session.read_bytes(), original)
        self.assertFalse((dedicated / "sessions").exists())

    def test_no_access_for_guests_or_groups(self):
        for extra in ({"group": True}, {"uid": "guest"}):
            self.n._Connection(self.root)._prepare_writer(self.m, dict(self.c, **extra))
        self.n._Connection(self.root, True)._prepare_writer(self.m, self.c)
        self.select.assert_not_called()
        for extra in ({"cid": "owner:other"}, {"archived": True}, {"project": "wrong"},
                      {"verifiedProfile": "visitor"}, {"continuedFrom": self.tid}):
            with self.assertRaises(self.n.Rejected):
                self.n._Connection(self.root)._prepare_writer(self.m, dict(self.c, **extra))
        self.spawn.assert_not_called()

    def test_internal_help_and_follow_up_stay_on_their_own_stdio(self):
        self.c.update(dialog=uuid.uuid4().hex, internalHelp=True)
        self.assertEqual(self.send("send_collaboration")[1], "已提交")
        reply = [dict(type="text", text="【协作补充】synthetic", text_elements=[])]
        self.assertEqual(self.api.steer_collaboration(self.m, self.c.copy(), reply, new_id(), self.active),
                         (self.active, "插话"))
        self.assertEqual(self.spawn.call_args.args[0][:4], ["native.exe", "app-server", "--listen", "stdio://"])
        self.assertIsNone(self.api.writers[self.tid]._shared)
        self.spawn.assert_called_once()
        self.select.assert_not_called()
        self.assertEqual(self.calls.count("turn/start"), 1)
        self.assertEqual(self.calls.count("turn/steer"), 1)
        with self.assertRaises(self.n.Rejected):
            self.n._shared_binding(self.root, self.c)

    def test_wrong_history_cannot_supply_a_second_workspace(self):
        self.visualizations(self.root / ".codex-community")
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertNotIn("turn/start", self.calls)

    def test_publishing_gateway_does_not_move_an_active_stdio_task(self):
        self.select.return_value = None
        self.assertEqual(self.send()[1], "已提交")
        self.select.return_value = (self.argv, self.pin)
        self.assertEqual(self.send(), (self.active, "插话"))
        self.select.assert_called_once_with(self.home, None, optional=True)
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0][:4], ["native.exe", "app-server", "--listen", "stdio://"])
        self.assertEqual(self.spawn.call_args.kwargs["env"]["CODEX_HOME"], str(self.home))
        self.assertIsNone(self.api.writers[self.tid]._shared)

    def test_disconnect_during_startup_rechecks_identity_before_input(self):
        self.errors["initialize"] = None

        def endpoint(home, provider, *, optional=False):
            if not optional and self.select.call_count == 3:
                self.errors.clear()
            return self.argv, self.pin

        self.select.side_effect = endpoint
        self.assertEqual(self.send()[1], "已提交")
        self.assertEqual(self.spawn.call_count, 3)
        self.assertEqual([c.args[0] for c in self.delay.call_args_list], [0.6, 1.5])
        self.assertEqual(self.calls.count("initialize"), 3)
        self.assertEqual(self.calls.count("initialized"), 1)
        self.assertEqual(self.calls.count("config/read"), 1)
        self.assertEqual(self.calls.count("thread/resume"), 1)
        self.assertEqual(self.calls.count("turn/start"), 1)
        self.mock_exe.assert_not_called()

    def test_disconnect_cannot_move_to_a_new_gateway(self):
        self.errors["initialize"] = None
        self.select.side_effect = [(self.argv, self.pin), (self.argv, "b" * 64)]
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls, ["initialize"])
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()

    def test_initialization_retry_is_bounded(self):
        self.errors["initialize"] = None
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls, ["initialize"] * 3)
        self.assertEqual(self.select.call_count, 3)
        self.assertEqual([c.args[0] for c in self.delay.call_args_list], [0.6, 1.5])
        self.mock_exe.assert_not_called()

    def test_initialization_retry_refuses_changed_binding(self):
        self.errors["initialize"] = None
        self.delay.side_effect = lambda _: self.c.update(thread=new_id())
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls, ["initialize"])
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()

    def test_lost_config_receipt_not_retried(self):
        self.errors["config/read"] = None
        with self.assertRaises(self.n.Unknown):
            self.send()
        self.assertEqual(self.calls, ["initialize", "initialized", "config/read"])
        self.spawn.assert_called_once()
        self.delay.assert_not_called()

    def test_explicit_initialization_rejection_not_retried(self):
        self.errors["initialize"] = dict(error=dict(code=-32600, message="denied"))
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls, ["initialize"])
        self.spawn.assert_called_once()
        self.delay.assert_not_called()

    def test_rejected_configuration_not_retried(self):
        self.errors["config/read"] = dict(result=dict(config=dict(features={"hooks": True}, notify=False)))
        with self.assertRaises(self.n.Rejected):
            self.send()
        self.assertEqual(self.calls, ["initialize", "initialized", "config/read"])
        self.spawn.assert_called_once()

    def test_lost_submission_receipt_never_retried(self):
        self.active = new_id()
        self.errors["turn/steer"] = None
        with self.assertRaises(self.n.Unknown):
            self.send()
        self.assertEqual(self.calls.count("turn/steer"), 1)
        self.assertNotIn("turn/start", self.calls)
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()

    def test_writer_conflict_keeps_binding_and_never_retries(self):
        self.errors["thread/resume"] = dict(error=dict(code=-32600, message="already has an active writer"))
        with self.assertRaises(self.n.Rejected) as rejected:
            self.send()
        self.assertIs(type(rejected.exception), self.n.Rejected)
        self.assertEqual(self.calls.count("thread/resume"), 1)
        self.assertEqual(self.calls[-1], "thread/resume")
        self.api._enqueue.assert_not_called()
        self.spawn.assert_called_once()
        self.mock_exe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
