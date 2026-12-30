"""Offline isolation, encrypted storage and local login tests."""

import importlib.util
import os
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import login
import native
import protect


class DataRoot(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()


class Protection(DataRoot):
    @unittest.skipUnless(sys.platform == "win32", "DPAPI requires Windows")
    def test_windows_round_trip(self):
        first = protect.UserCodec(self.root).protect(b"sample")
        self.assertNotEqual(first, b"sample")
        self.assertEqual(protect.UserCodec(self.root).unprotect(first), b"sample")
        with self.assertRaises(OSError):
            protect.UserCodec(self.root).unprotect(b"not an encrypted record")

    @unittest.skipUnless(
        importlib.util.find_spec("cryptography"), "macOS crypto dependency"
    )
    def test_mac_codec_with_memory_keychain(self):
        store = {}
        chain = SimpleNamespace(
            get_password=lambda service, uid: store.get((service, uid)),
            set_password=lambda service, uid, key: store.__setitem__(
                (service, uid), key
            ),
        )
        with patch("protect._keychain", return_value=chain):
            first = protect._MacUserCodec(self.root)
            payload = "Your data 你好".encode()
            cipher = first.protect(payload)
            self.assertNotIn(payload, cipher)
            self.assertNotEqual(cipher, first.protect(payload))
            wrapped = protect._MacUserCodec(self.root)
            self.assertEqual(wrapped.unprotect(cipher), payload)
            corrupt = cipher[:-1] + bytes([cipher[-1] ^ 1])
            with self.assertRaises(ValueError):
                wrapped.unprotect(corrupt)
            with self.assertRaises(ValueError):
                wrapped.unprotect(payload)
            self.assertEqual(len(store), 1)
            self.assertNotIn(
                next(iter(store.values())),
                (self.root / "keychain.id").read_text("ascii"),
            )
            store.clear()
            with self.assertRaises(OSError):
                protect._MacUserCodec(self.root)
            self.assertEqual(store, {})

    def test_mac_keychain_failure_never_falls_back_to_plaintext(self):
        with (
            patch("protect.sys.platform", "darwin"),
            patch("protect._keychain", side_effect=RuntimeError()),
        ):
            with self.assertRaises(OSError):
                protect.UserCodec(self.root)
        self.assertFalse((self.root / "keychain.id").exists())

    def test_unsupported_os_fails_closed(self):
        with patch("protect.sys.platform", "unsupported"):
            with self.assertRaises(OSError):
                protect.UserCodec(self.root)


class Login(unittest.TestCase):
    @patch("login.sys.platform", "darwin")
    @patch("login.subprocess.run")
    def test_mac_requires_explicit_confirmation(self, run):
        for lang, expected in (("en", "Allow"), ("zh", "允许")):
            with patch.dict(os.environ, BANZI_LANG=lang):
                run.return_value = SimpleNamespace(returncode=0, stdout=b"approved\n")
                gate = login.DesktopLogin()
                self.assertTrue(gate.approve(12000, b"123456"))
                self.assertFalse(gate.approve(12000, b"123456"))
                self.assertEqual(run.call_args.args[0], ["/usr/bin/osascript", "-"])
                self.assertIn(expected.encode(), run.call_args.kwargs["input"])
                self.assertIn(b"123456", run.call_args.kwargs["input"])
        for code, out in ((1, b"approved"), (0, b""), (0, b"cancel")):
            run.return_value = SimpleNamespace(returncode=code, stdout=out)
            self.assertFalse(login.DesktopLogin().approve(12000, b"123456"))
        run.side_effect = subprocess.TimeoutExpired("osascript", 85)
        self.assertFalse(login.DesktopLogin().approve(12000, b"123456"))

    def test_invalid_codes_do_not_open_a_prompt(self):
        with patch("login.confirm") as prompt:
            for code in (None, b"123", b"1234567", b"[code]", b"123456\n"):
                self.assertFalse(login.DesktopLogin().approve(12000, code))
            prompt.assert_not_called()

    def test_windows_default_is_decline(self):
        with (
            patch("login.sys.platform", "win32"),
            patch("login.ctypes.windll", create=True) as dll,
        ):
            window = dll.user32.MessageBoxW
            window.return_value = 7
            self.assertFalse(login.DesktopLogin().approve(12000, b"123456"))
            self.assertNotEqual(window.call_args.args[3] & 0x100, 0)
            window.return_value = 6
            self.assertTrue(login.DesktopLogin().approve(12000, b"123456"))


class Protocol(DataRoot):
    def setUp(self):
        super().setUp()
        self.home = self.root / ".codex-community"
        self.home.mkdir()
        self.local = native._Connection(self.root)
        self.cwd = self.root / "项目" / "班长" / "helper"
        self.cwd.mkdir(parents=True)
        self.chat = dict(
            uid="owner",
            member="helper",
            cid="owner:helper",
            cwd=str(self.cwd),
            project=self.local.project(self.cwd.parent, "ignored"),
        )
        self.member = dict(model="demo", name="Helper", effort="medium")
        self.calls = []

    def test_codex_home_cannot_escape(self):
        with patch("native.subprocess.Popen") as proc, patch.dict(os.environ):
            for invalid in ("", str(self.root), str(self.home.parent.parent / "other")):
                os.environ["CODEX_HOME"] = invalid
                with self.assertRaises(native.Rejected):
                    self.local.start()
            proc.assert_not_called()
            os.environ["CODEX_HOME"] = str(self.home)
            self.assertEqual(self.local._home(), self.home)
            self.assertEqual(native._Connection(self.cwd, True)._home(), self.home)

    def test_child_uses_verified_local_login_and_filters_ambient_credentials(self):
        import provider_config

        parent = Path(self.enterContext(TemporaryDirectory())).resolve()
        source = parent / ".codex"
        source.mkdir()
        with (
            patch.dict(
                os.environ,
                CODEX_HOME=str(self.home),
                CODEX_THREAD_ID="parent",
                BANZI_PRIVATE="test",
                OPENAI_API_KEY="example",
            ),
            provider_config.session(source, self.home, "auto", probe=lambda path: path == source),
            patch("native.subprocess.Popen") as proc,
            patch("native.threading.Thread"),
            patch("native.codex_executable", return_value="codex"),
            patch.object(self.local, "call", side_effect=[
                {}, {"config": {"features": {"hooks": False}, "notify": False}}
            ]) as call,
        ):
            self.local.start()
            self.assertEqual([c.args[0] for c in call.call_args_list], ["initialize", "config/read"])
            env = proc.call_args.kwargs["env"]
            self.assertEqual(env["CODEX_HOME"], str(source))
            for key in ("CODEX_THREAD_ID", "BANZI_PRIVATE", "OPENAI_API_KEY", "BANZI_PROVIDER_API_KEY"):
                self.assertNotIn(key, env)
            argv = proc.call_args.args[0]
            self.assertIn('model_provider="openai"', argv)
            self.assertIn("features.hooks=false", argv)
            self.assertIn("notify=[]", argv)
            self.assertFalse(any("cli_auth_credentials_store" in arg for arg in argv))
            self.assertFalse((self.home / "auth.json").exists())
            self.assertEqual(proc.call_args.kwargs["cwd"], self.root)

    def test_visible_models_and_defaults(self):
        self.local.rows = Mock(
            return_value=[
                dict(
                    model="other",
                    supportedReasoningEfforts=[dict(reasoningEffort="high")],
                ),
                dict(model="empty"),
                dict(
                    model="hidden",
                    hidden=True,
                    supportedReasoningEfforts=[dict(reasoningEffort="high")],
                ),
                dict(
                    model="main",
                    isDefault=True,
                    defaultReasoningEffort="medium",
                    supportedReasoningEfforts=[
                        dict(reasoningEffort="low"),
                        dict(reasoningEffort="medium"),
                    ],
                ),
            ]
        )
        valid = self.local.models()
        self.assertEqual(list(valid), ["main", "other", "empty"])
        self.assertEqual(valid["empty"], [""])
        self.assertEqual(valid["main"], ["medium", "low"])
        self.local.rows.assert_called_once_with("model/list", includeHidden=False)

    def response(self, chat, guest=False):
        thread = dict(id="th", cwd=chat["cwd"], turns=[], status=dict(type="idle"))
        return dict(
            thread=thread,
            cwd=chat["cwd"],
            activePermissionProfile=dict(id=":workspace"),
            approvalsReviewer="auto_review",
            approvalPolicy=native.thread_permissions(chat, guest)["approvalPolicy"],
            runtimeWorkspaceRoots=[chat["cwd"]],
            sandbox=dict(
                type="workspaceWrite",
                networkAccess=False,
                writableRoots=[chat["cwd"]],
                excludeTmpdirEnvVar=guest,
                excludeSlashTmp=guest,
            ),
        )

    def test_new_thread_local_project_steer_and_queue(self):
        reply = self.response(self.chat)

        def call(method, **params):
            self.calls.append((method, params))
            if method in ("thread/start", "thread/resume", "thread/read"):
                return deepcopy(reply)
            if method in ("thread/name/set", "thread/settings/update"):
                return {}
            if method == "turn/start":
                reply["thread"]["turns"] = [dict(id="turn", status="inProgress")]
                return dict(turn=dict(id="turn"))
            if method == "turn/steer":
                self.assertEqual(params["expectedTurnId"], "turn")
                return dict(turnId="turn")
            if method == "thread/queue/add":
                return dict(
                    queuedSubmission=dict(
                        id="queued", clientUserMessageId=params["clientUserMessageId"]
                    )
                )
            self.fail(method)

        self.local.call = call
        self.chat["thread"] = self.local.create(self.member, self.chat)
        self.assertNotIn("projectId", self.calls[0][1])
        self.assertEqual(
            self.local.send(self.member, self.chat, [], "a"), ("turn", "已提交")
        )
        self.assertEqual(
            self.local.send(self.member, self.chat, [], "b"), ("turn", "插话")
        )
        api = native.Native(self.root)
        api.reader = self.local
        writer = Mock()
        writer.send.side_effect = native.OtherWriter()
        with patch.object(api, "_connect", return_value=writer):
            self.assertEqual(
                api.send(self.member, self.chat, [], "c"), ("queued", "已入原队列")
            )
        with patch("native.subprocess.run") as run:
            self.assertFalse(
                api.desktop_steer(self.chat, "title", "queued", "c", "turn", [])
            )
            run.assert_not_called()
        with self.assertRaises(native.Rejected):
            self.local.read(dict(self.chat, project="elsewhere"))
        self.assertEqual(
            [k for k, x in self.calls if k == "turn/start"], ["turn/start"]
        )

    def test_guest_workspace_and_policy_proof(self):
        uid = "a" * 64
        cwd = self.root / "项目" / uid / "helper"
        cwd.mkdir(parents=True)
        guest = native._Connection(
            cwd, True, dict(name="restricted", cwd=str(cwd), args=[])
        )
        c = dict(
            uid=uid,
            member="helper",
            cid=uid + ":helper",
            cwd=str(cwd),
            project=guest.project(cwd.parent, "ignored"),
            verifiedProfile="restricted",
        )
        with self.assertRaises(native.Rejected):
            self.local.config(self.member, c)
        self.assertEqual(guest.config(self.member, c)["permissions"], ":workspace")
        with self.assertRaises(native.Rejected):
            guest.config(self.member, dict(c, verifiedProfile="other"))
        reply = self.response(c, True)
        guest.verify(reply, c)
        for override in (
            dict(approvalPolicy="never"),
            dict(approvalsReviewer="user"),
            dict(activePermissionProfile=dict(id="wrong")),
            dict(runtimeWorkspaceRoots=[str(self.root)]),
            dict(sandbox=dict(reply["sandbox"], networkAccess=True)),
            dict(sandbox=dict(reply["sandbox"], writableRoots=[str(self.root)])),
        ):
            with self.assertRaises(native.Rejected):
                guest.verify(dict(reply, **override), c)
