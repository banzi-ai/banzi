"""Offline checks. Synthetic identities, messages and loopback sockets only."""

import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

if sys.platform != "win32":
    raise unittest.SkipTest("Windows shared desktop transport")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
try:
    import shared_gateway as g
    from websockets.exceptions import ConnectionClosed, InvalidStatus
except ModuleNotFoundError as exc:
    if exc.name.split(".")[0] in {"psutil", "websockets"}:
        raise unittest.SkipTest("Optional desktop dependencies unavailable") from exc
    raise
finally:
    sys.path.pop(0)


def uid():
    return str(uuid.uuid4())


A, B, PARENT = uid(), uid(), uid()
ARGV = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "transport.py")]
INIT = dict(clientInfo=dict(name="banzi", version="0.2.0-alpha.93"), capabilities=dict(experimentalApi=True))
COMMUNITY = dict(INIT, clientInfo=dict(INIT["clientInfo"], name="banzi_community"))
LOCAL_CONFIG = {"model_provider": "openai", "features.hooks": False, "notify": []}


def binding(tid=A, **changes):
    member = "a" * 32 if tid == A else "deputy"
    scope = dict(
        thread=tid,
        cwd=str(HERE / "项目" / "班长" / member),
        member=member,
        project="project-" + member,
        kind="dialog",
        forkedFromId=None,
    )
    return dict(scope, **changes)


def meta(scope, **changes):
    return dict(
        dict(id=scope["thread"], cwd=scope["cwd"], projectId=scope["project"], originator="banzi", turns=[]),
        **changes,
    )


def resume(scope):
    return dict(
        threadId=scope["thread"],
        cwd=scope["cwd"],
        runtimeWorkspaceRoots=[scope["cwd"]],
        excludeTurns=True,
        permissions=":workspace",
        approvalPolicy="on-request",
        approvalsReviewer="auto_review",
        model="fixture",
        config=dict(model_reasoning_effort="medium"),
    )


def resumed(scope, **changes):
    return dict(
        dict(
            thread=meta(scope),
            cwd=scope["cwd"],
            runtimeWorkspaceRoots=[scope["cwd"]],
            activePermissionProfile=dict(id=":workspace"),
            approvalPolicy="on-request",
            approvalsReviewer="auto_review",
            sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=[scope["cwd"]]),
        ),
        **changes,
    )


def message(text="【飞书】测试", tid=A):
    return dict(threadId=tid, clientUserMessageId=uid(), input=[dict(type="text", text=text, text_elements=[])])


def request(method, params):
    return json.dumps(dict(id=uuid.uuid4().hex, method=method, params=params))


def exchange(worker, method, params, result):
    rid = json.loads(worker.client(request(method, params)))["id"]
    return json.loads(worker.server(json.dumps(dict(id=rid, result=result))))["result"]


def ready(scope=None, *, home=None, verify=True, provider="openai"):
    w = g.Worker(scope or binding(), home=home, provider=provider)
    assert exchange(w, "initialize", COMMUNITY if w.standalone else INIT, dict(ignored="metadata")) == {}
    w.client('{"method":"initialized","params":{}}')
    if w.standalone and verify:
        exchange(
            w, "config/read", dict(includeLayers=False), dict(config=dict(features={"hooks": False}, notify=[]))
        )
    return w


def writer(scope=None, **changes):
    s = scope or binding()
    w = ready(s)
    t = meta(s, **changes)
    exchange(w, "thread/read", dict(threadId=s["thread"], includeTurns=False), dict(thread=t))
    exchange(w, "thread/resume", resume(s), resumed(s, thread=t))
    return w


class IdentityTests(unittest.TestCase):
    def test_argv_selects_thread(self):
        ids = g.Identities("desktop.exe", "codex.exe", ARGV)
        peer = SimpleNamespace(exe=lambda: ARGV[0], username=lambda: ids.user, is_running=lambda: True)
        cmd = ARGV + ["--thread", A]
        with patch.object(g.psutil, "Process", return_value=peer):
            peer.cmdline = lambda: cmd
            self.assertEqual(ids.worker(12), A)
            for bad in (
                ARGV,
                ARGV + ["--thread", "x"],
                ARGV + ["--thread", A.replace("-", "")],
                ARGV + ["--other", A],
                cmd + ["extra"],
                cmd[:1] + cmd[2:],
                [*ARGV[:5], "other.py", "--thread", A],
                ["other.exe", *cmd[1:]],
            ):
                peer.cmdline = lambda: bad
                self.assertIsNone(ids.worker(12))
            peer.cmdline = lambda: cmd
            peer.username = lambda: "other"
            self.assertIsNone(ids.worker(12))
            peer.username = lambda: ids.user
            peer.exe = lambda: "other.exe"
            self.assertIsNone(ids.worker(12))
            peer.exe = lambda: ARGV[0]
            peer.is_running = lambda: False
            self.assertIsNone(ids.worker(12))
        for bad in (ARGV + ["extra"], ARGV[:-1] + ["proxy.py"], ARGV[:1] + ARGV[2:]):
            with self.assertRaises(PermissionError):
                g.Identities("desktop.exe", "codex.exe", bad)

    def test_desktop_tree_and_owned_backend(self):
        ids = g.Identities("desktop.exe", "codex.exe", ARGV)
        ids.desktop = SimpleNamespace(pid=10, poll=lambda: None)
        ids.backend = SimpleNamespace(pid=12, poll=lambda: None)
        ids.started.set()
        root = SimpleNamespace(
            pid=10, is_running=lambda: True, exe=lambda: "desktop.exe", create_time=lambda: 100
        )
        app = SimpleNamespace(
            pid=11,
            is_running=lambda: True,
            exe=lambda: "desktop.exe",
            create_time=lambda: 101,
            parent=lambda: root,
        )
        with patch.object(g.psutil, "Process", return_value=app):
            self.assertTrue(ids.original_desktop(11))
            app.exe = lambda: "foreign.exe"
            self.assertFalse(ids.original_desktop(11))
            self.assertFalse(ids.server(12))
            app.exe = lambda: "codex.exe"
            self.assertTrue(ids.server(12))
            self.assertFalse(ids.server(13))
            ids.backend.poll = lambda: 1
            self.assertFalse(ids.server(12))

    def test_unique_reverse_loopback_tuple(self):
        local = (g.LOCAL, 20003)
        remote = (g.LOCAL, 20004)
        row = SimpleNamespace(pid=20, status=g.psutil.CONN_ESTABLISHED, laddr=local, raddr=remote)
        with patch.object(g.psutil, "net_connections", return_value=[row]) as table:
            self.assertEqual(g.pid_for_flow(local, remote), 20)
            with self.assertRaises(PermissionError):
                g.pid_for_flow(remote, local)
            with self.assertRaises(PermissionError):
                g.pid_for_flow(local, ("192.0.2.5", 20004))
            table.return_value = [row, row]
            with self.assertRaises(PermissionError):
                g.pid_for_flow(local, remote)
        conn = SimpleNamespace(local_address=local, remote_address=remote, respond=lambda code, reason: code)
        gate = g.Access(lambda pid: True, once=True)
        req = SimpleNamespace(path=gate.path, headers={"Host": f"{g.LOCAL}:20003"})
        with patch.object(g, "pid_for_flow", side_effect=[10, 11]):
            self.assertEqual(gate.check(conn, req), 403)
            self.assertFalse(gate.used)


class ProtocolTests(unittest.TestCase):
    def test_channels_attachments_steer_receipts_and_progress(self):
        w = writer()
        offer = message("【飞书】请查阅\n附件原件 C:\\测试\\附件\\资料.pdf")
        offer["input"] += message("【web】补充")["input"]
        exchange(w, "turn/start", dict(offer, model="fixture", effort="medium"), dict(turn=dict(id="first")))
        for kind in (
            "item/started",
            "item/completed",
            "item/reasoning/summaryTextDelta",
            "item/agentMessage/delta",
            "item/commandExecution/outputDelta",
            "thread/status/changed",
            "item/autoApprovalReview/completed",
            "error",
        ):
            event = json.dumps(dict(method=kind, params=dict(threadId=A, turnId="first")))
            self.assertEqual(w.server(event), event)
        for prefix in ("【飞书】", "【web】", "【Codex补充】"):
            opts = dict(message(prefix + "补充"), expectedTurnId="first")
            exchange(w, "turn/steer", opts, dict(turnId="first"))
            with self.assertRaises(PermissionError):
                w.client(request("turn/steer", opts))
        with self.assertRaises(PermissionError):
            w.client(request("turn/steer", dict(message(), expectedTurnId="other")))
        with self.assertRaises(PermissionError):
            w.client(request("turn/start", message()))
        w.server(json.dumps(dict(method="turn/completed", params=dict(threadId=A, turn=dict(id="first")))))
        with self.assertRaises(PermissionError):
            w.client(request("turn/start", offer))
        exchange(w, "turn/start", message("【自主推进】测试"), dict(turn=dict(id="second")))

    def test_only_bound_help_and_followups(self):
        w = writer(binding(kind="help"))
        for text in ("【飞书】测试", "【web】测试", "【协作补充】测试", "【自主推进】测试"):
            with self.assertRaises(PermissionError):
                w.client(request("turn/start", message(text)))
        exchange(w, "turn/start", message("【协作】测试"), dict(turn=dict(id="work")))
        exchange(w, "turn/steer", dict(message("【协作补充】测试"), expectedTurnId="work"), dict(turnId="work"))
        with self.assertRaises(PermissionError):
            w.client(request("turn/steer", dict(message("【Codex补充】测试"), expectedTurnId="work")))

    def test_native_binding_and_continuations(self):
        for source in ("banzi", "Codex Desktop"):
            w = writer(binding(forkedFromId=PARENT), forkedFromId=PARENT, originator=source)
            self.assertTrue(w.resumed)
        self.assertTrue(writer(binding(forkedFromId=PARENT), forkedFromId=None).resumed)
        for bad in (
            dict(id=B),
            dict(projectId="wrong"),
            dict(cwd="other"),
            dict(parentThreadId=B),
            dict(archived=True),
            dict(ephemeral=True),
            dict(attachedToThreadId=B),
            dict(forkedFromId=B),
            dict(canAcceptDirectInput=False),
        ):
            with self.assertRaises(PermissionError):
                writer(binding(forkedFromId=PARENT), **bad)
        with self.assertRaises(PermissionError):
            writer(forkedFromId=PARENT)

    def test_no_global_or_other_thread_or_unmarked_writes(self):
        w = writer()
        for method, data in (
            ("thread/list", {}),
            ("account/read", {}),
            ("thread/queue/add", message()),
            ("thread/fork", dict(threadId=A)),
            ("thread/archive", dict(threadId=A)),
            ("thread/read", dict(threadId=B)),
            ("turn/start", message(tid=B)),
            ("turn/start", message("unmarked")),
            ("turn/start", message("【Codex补充】test")),
            ("turn/start", dict(message(), input=[dict(type="localImage", path="x")])),
            ("turn/start", dict(message(), approvalPolicy="never")),
            ("turn/start", dict(message(), sandbox="danger-full-access")),
        ):
            with self.assertRaises(PermissionError):
                w.client(request(method, data))
        with self.assertRaises(PermissionError):
            w.client(
                request("thread/read", dict(threadId=A)).replace(
                    '"threadId":', '"threadId":"duplicate","threadId":'
                )
            )
        for method, params in (
            ("thread/read", dict(threadId=A, includeTurns=True)),
            (
                "thread/turns/list",
                dict(threadId=A, limit=21, cursor=None, itemsView="full", sortDirection="desc"),
            ),
            ("thread/queue/list", dict(threadId=A, limit=1, cursor=None)),
        ):
            result = dict(thread=meta(binding())) if method == "thread/read" else dict(data=[])
            self.assertEqual(exchange(w, method, params, result), result)

    def test_approval_is_never_a_worker_rpc(self):
        with self.assertRaises(PermissionError):
            g.Worker(binding()).client(
                request(
                    "initialize",
                    dict(INIT, capabilities=dict(experimentalApi=True, requiredHumanApproval=True)),
                )
            )
        w = writer()
        for name in (
            "item/commandExecution/requestApproval",
            "item/tool/requestUserInput",
            "item/fileChange/requestApproval",
            "item/permissions/requestApproval",
            "mcpServer/elicitation/request",
        ):
            self.assertIsNone(w.server(json.dumps(dict(id=7, method=name, params=dict(threadId=A)))))
        with self.assertRaises(PermissionError):
            w.client(json.dumps(dict(id=7, result=dict(decision="accept"))))
        self.assertIsNone(w.server(json.dumps(dict(method="item/started", params=dict(threadId=B)))))
        self.assertIsNone(w.server(json.dumps(dict(method="account/updated", params=dict(threadId=A)))))

    def test_resume_requires_verified_scope_and_permissions(self):
        w = ready()
        before = resume(binding())
        with self.assertRaises(PermissionError):
            w.client(request("thread/resume", before))
        exchange(w, "thread/read", dict(threadId=A), dict(thread=meta(binding())))
        for invalid in (
            dict(approvalPolicy="never"),
            dict(approvalsReviewer="user"),
            dict(permissions=":full"),
            dict(config={"features.hooks": True}),
            dict(path="unbound"),
            dict(runtimeWorkspaceRoots=[]),
        ):
            with self.assertRaises(PermissionError):
                w.client(request("thread/resume", dict(before, **invalid)))
        for invalid in (
            dict(sandbox=dict(type="workspaceWrite", networkAccess=True)),
            dict(sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=["other"])),
            dict(activePermissionProfile=dict(id=":full")),
            dict(approvalsReviewer="user"),
        ):
            with self.assertRaises(PermissionError):
                exchange(w, "thread/resume", before, resumed(binding(), **invalid))
            self.assertFalse(w.resumed)

    def test_only_exact_per_thread_visualizations_root(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, "home", return_value=Path(temp)):
            root = Path(temp) / ".codex" / "visualizations" / "2026" / "12" / "30"
            folder, foreign = root / A, root / B
            folder.mkdir(parents=True)
            foreign.mkdir()
            s = binding()
            cwd = "\\\\?\\" + s["cwd"]
            w = ready(s)
            row = meta(s, cwd=cwd)
            exchange(w, "thread/read", dict(threadId=A), dict(thread=row))
            for invalid in (str(foreign), str(folder.parent), str(folder / ".." / A), s["cwd"]):
                with self.assertRaises(PermissionError):
                    exchange(w, "thread/resume", resume(s), resumed(s, runtimeWorkspaceRoots=[cwd, invalid]))
            policy = dict(type="workspaceWrite", networkAccess=False, writableRoots=[s["cwd"], str(folder)])
            result = resumed(
                s, cwd=cwd, thread=row, runtimeWorkspaceRoots=[cwd, "\\\\?\\" + str(folder)], sandbox=policy
            )
            exchange(w, "thread/resume", resume(s), result)
            self.assertTrue(w.resumed)

    def test_exact_steer_and_sanitized_error(self):
        w = writer(turns=[dict(id="active", status="inProgress")])
        opts = dict(message(), expectedTurnId="active")
        raw = w.client(request("turn/steer", opts))
        reply = w.server(
            json.dumps(dict(id=json.loads(raw)["id"], error=dict(code=-32600, message="busy private data")))
        )
        self.assertEqual(json.loads(reply)["error"], dict(code=-32600, message="busy"))
        with self.assertRaises(PermissionError):
            exchange(w, "turn/steer", dict(message(), expectedTurnId="active"), dict(turnId="other"))


class CommunityProtocolTests(unittest.TestCase):
    def setUp(self):
        self.s = binding(standalone=True, project="local-" + secrets.token_hex(32))
        self.args = resume(self.s)
        self.args["config"].update(LOCAL_CONFIG)

    def read(self, w, project):
        t = meta(self.s, projectId=project, originator="banzi_community")
        exchange(w, "thread/read", dict(threadId=A, includeTurns=False), dict(thread=t))
        return t

    def test_trusted_provider_cannot_be_replaced_by_chat_or_client(self):
        with self.assertRaises(PermissionError):
            g.Worker(binding(), provider="banzi_api")
        with self.assertRaises(PermissionError):
            g.Worker(self.s, provider="external")
        for trusted, other in (("openai", "banzi_api"), ("banzi_api", "openai")):
            w = ready(dict(self.s, provider=other), verify=False, provider=trusted)
            cfg = dict(model_provider=trusted, model_providers={"example": "never-forward"})
            result = exchange(w, "config/read", dict(includeLayers=False), dict(config=cfg))
            self.assertEqual(result, {"config": {"features": {"hooks": False}, "notify": False}})
            t = self.read(w, None)
            args = dict(self.args, config=dict(LOCAL_CONFIG, model_provider=trusted))
            for extra in (
                dict(model_provider=other),
                dict(model_providers={}),
                dict(notify=["other"]),
                {"features.hooks": True},
                dict(openai_base_url="untrusted"),
            ):
                with self.assertRaises(PermissionError):
                    w.client(request("thread/resume", dict(args, config=dict(args["config"], **extra))))
            exchange(w, "thread/resume", args, resumed(self.s, thread=t))
            self.assertTrue(w.resumed)

    def test_wrong_live_provider_is_rejected_before_history_and_writes(self):
        for trusted, other in (("openai", "banzi_api"), ("banzi_api", "openai"), ("banzi_api", "")):
            w = ready(self.s, verify=False, provider=trusted)
            with self.assertRaises(PermissionError):
                exchange(w, "config/read", dict(includeLayers=False), dict(config=dict(model_provider=other)))
            with self.assertRaises(PermissionError):
                self.read(w, None)
            self.assertFalse(w.local_policy_checked)

    def test_real_project_and_no_project_are_both_pinned_at_first_read(self):
        for actual in (None, uid()):
            with self.subTest(project=actual):
                w = ready(self.s)
                t = self.read(w, actual)
                exchange(w, "thread/resume", self.args, resumed(self.s, thread=t))
                exchange(w, "turn/start", message(), dict(turn=dict(id="one")))
                exchange(w, "turn/steer", dict(message(), expectedTurnId="one"), dict(turnId="one"))
                self.assertEqual(w.project, actual)
                for wrong in (uid(), self.s["project"], None if actual else uid()):
                    with self.assertRaises(PermissionError):
                        self.read(w, wrong)
                self.assertEqual(w.project, actual)

    def test_cross_mode_init_and_invalid_project_values_rejected(self):
        for row, init in ((self.s, INIT), (binding(), COMMUNITY)):
            with self.assertRaises(PermissionError):
                g.Worker(row).client(request("initialize", init))
        for bad in (self.s["project"], "", " ", 123, False):
            with self.assertRaises(PermissionError):
                self.read(ready(self.s), bad)
        for before, after in ((None, uid()), (uid(), None), (uid(), uid())):
            w = ready(self.s)
            t = self.read(w, before)
            with self.assertRaises(PermissionError):
                exchange(w, "thread/resume", self.args, resumed(self.s, thread=dict(t, projectId=after)))
            self.assertFalse(w.resumed)

    def test_community_requires_the_original_local_signin_policy(self):
        w = ready(self.s)
        self.read(w, None)
        for wrong in (
            {},
            {"features.hooks": True},
            {"notify": ["example"]},
            {"model_provider": "other"},
            {"unrelated": True},
        ):
            config = dict(LOCAL_CONFIG, **wrong) if wrong else {}
            with self.assertRaises(PermissionError):
                w.client(request("thread/resume", dict(self.args, config=config)))
        for field in LOCAL_CONFIG:
            config = LOCAL_CONFIG.copy()
            del config[field]
            with self.assertRaises(PermissionError):
                w.client(request("thread/resume", dict(self.args, config=config)))
        with self.assertRaises(PermissionError):
            w.client(request("config/read", {}))
        other = ready()
        exchange(other, "thread/read", dict(threadId=A), dict(thread=meta(binding())))
        with self.assertRaises(PermissionError):
            other.client(request("thread/resume", self.args))

    def test_only_sanitized_hook_status_is_available_once_before_first_read(self):
        for hooks, notify in ((False, []), (True, []), (False, ["synthetic"])):
            w = ready(self.s, verify=False)
            with self.assertRaises(PermissionError):
                self.read(w, None)
            for bad in (
                {},
                dict(includeLayers=True),
                dict(includeLayers=0),
                dict(includeLayers=False, cwd="other"),
            ):
                with self.assertRaises(PermissionError):
                    w.client(request("config/read", bad))
            cfg = dict(features=dict(hooks=hooks, private=True), notify=notify, private="synthetic")
            result = exchange(
                w, "config/read", dict(includeLayers=False), dict(config=cfg, layers=["synthetic"])
            )
            self.assertEqual(result, {"config": {"features": {"hooks": hooks}, "notify": bool(notify)}})
            with self.assertRaises(PermissionError):
                w.client(request("config/read", dict(includeLayers=False)))
            if hooks or notify:
                with self.assertRaises(PermissionError):
                    self.read(w, None)
            else:
                self.read(w, None)


class RuntimeTests(unittest.TestCase):
    def test_concurrent_barrier(self):
        gate = g.WorkerGate()
        drained = threading.Event()

        def drain():
            with gate:
                drained.set()

        with gate.hold(A):
            with gate.hold(B):
                with self.assertRaises(PermissionError), gate.hold(A):
                    self.fail("duplicate member admitted")
                waiter = threading.Thread(target=drain, daemon=True)
                waiter.start()
                with gate.condition:
                    self.assertTrue(gate.condition.wait_for(lambda: gate.draining, timeout=1))
                self.assertFalse(drained.is_set())
            self.assertFalse(drained.is_set())
        self.assertTrue(drained.wait(1))
        with self.assertRaises(PermissionError), gate.hold(B):
            self.fail("drain reopened")

    def test_opaque_desktop_isolated_parallel_workers_and_retirement(self):
        if "--windows-loopback" not in sys.argv:
            patcher = patch.object(g, "pid_for_flow", return_value=os.getpid())
            patcher.start()
            self.addCleanup(patcher.stop)
        token = secrets.token_hex(32)
        activity = []

        def auth(ws, req):
            if req.headers.get("Authorization") != "Bearer " + token:
                return ws.respond(403, "Forbidden")

        def echo(ws):
            try:
                for data in ws:
                    if not isinstance(data, str) or not data.startswith('{"id":'):
                        ws.send(data)
                        continue
                    obj = json.loads(data)
                    method, p = obj["method"], obj["params"]
                    activity.append(method)
                    if method == "initialize":
                        result = {}
                    elif method == "thread/read":
                        result = dict(thread=meta(binding(p["threadId"])))
                    else:
                        raise AssertionError("out-of-scope request reached the backend")
                    ws.send(json.dumps(dict(id=obj["id"], result=result)))
            except ConnectionClosed:
                pass

        server = g.serve(echo, g.LOCAL, 0, compression=None, process_request=auth, logger=g.QUIET)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def same(pid):
            return pid == os.getpid()

        target = A
        rows = {A: binding(), B: binding(B)}
        ids = SimpleNamespace(
            server=same,
            original_desktop=same,
            worker=lambda pid: target if same(pid) else None,
            desktop=SimpleNamespace(poll=lambda: None),
        )
        gw = g.Gateway(server.socket.getsockname()[1], ids, token, rows.__getitem__, lambda: True)
        self.addCleanup(gw.stop_listening)
        desktop, worker = gw.start(True), gw.start(False)

        def connect(url, **kw):
            return g.connect(
                url, proxy=None, compression=None, open_timeout=4, close_timeout=1, logger=g.QUIET, **kw
            )

        def hello(ws, tid):
            ws.send(request("initialize", INIT))
            self.assertEqual(json.loads(ws.recv(timeout=3))["result"], {})
            initialized = '{"method":"initialized","params":{}}'
            ws.send(initialized)
            ws.send(request("thread/read", dict(threadId=tid, includeTurns=False)))
            self.assertEqual(json.loads(ws.recv(timeout=3))["result"]["thread"]["id"], tid)

        with self.assertRaises(InvalidStatus):
            connect(worker)
        with self.assertRaises(InvalidStatus):
            connect(desktop, origin="null")
        with self.assertRaises(InvalidStatus):
            connect(desktop + "x")
        with connect(desktop) as main:
            self.assertTrue(gw.bound.wait(3))
            with self.assertRaises(InvalidStatus):
                connect(desktop)
            for raw in (b"\0\xff", "不透明", "{unparseable}"):
                main.send(raw)
                self.assertEqual(main.recv(timeout=3), raw)
            for bad in (dict(group=True), dict(uid="guest"), dict(thread=B), dict(cwd="other")):
                rows[A] = binding(**bad)
                with self.assertRaises(InvalidStatus):
                    connect(worker)
            rows[A] = binding()
            with connect(worker) as first:
                hello(first, A)
                with self.assertRaises(InvalidStatus):
                    connect(worker)
                target = B
                with connect(worker) as second:
                    hello(second, B)
                    self.assertFalse(gw.retiring.wait(3.6))
                    main.send("after idle")
                    self.assertEqual(main.recv(timeout=3), "after idle")
                    second.send(request("thread/read", dict(threadId=B)))
                    self.assertEqual(json.loads(second.recv(timeout=3))["result"]["thread"]["id"], B)
                    rows[A] = binding(project="revoked")
                    first.send(request("thread/read", dict(threadId=A)))
                    with self.assertRaises(ConnectionClosed):
                        first.recv(timeout=3)
                    main.close()
                    self.assertTrue(gw.retiring.wait(3))
                    second.send(request("thread/read", dict(threadId=B)))
                    with self.assertRaises(ConnectionClosed):
                        second.recv(timeout=3)
                    target = A
                    with self.assertRaises(InvalidStatus):
                        connect(worker)
        with gw.worker_gate:
            self.assertFalse(gw.worker_gate.active)
        self.assertEqual(activity, ["initialize", "thread/read", "initialize", "thread/read", "thread/read"])


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
    unittest.main(argv=[sys.argv[0]], verbosity=2)
