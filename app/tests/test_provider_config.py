"""Exercise the standalone startup path with synthetic providers, never real accounts."""

import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import isolation
import launch
import native
import provider_config as providers
import settings


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith(("OPENAI_", "CODEX_", "BANZI_", "FIXTURE_")):
                del os.environ[key]
        self.enterContext(patch.object(settings, "_standalone", True))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = folder / "source"
        self.source.mkdir()
        self.root = folder / "BanziCommunity"
        self.home = self.root / ".codex-community"
        self.config = self.source / "config.toml"
        self.auth = self.source / "auth.json"
        self.value = "synthetic-test-only"
        os.environ["CODEX_HOME"] = str(self.source)

    def detect(self, mode="auto"):
        return providers.detect(self.source, self.home, mode)

    def custom(self, extra='env_key = "FIXTURE_CREDENTIAL"'):
        self.config.write_text(
            'model_provider = "example"\nmodel = "local-model"\n'
            '[model_providers.example]\nname = "Example"\n'
            'base_url = "http://127.0.0.1:8080/v1"\n' + extra + "\n"
            '[mcp_servers.ignored]\ncommand = "should-never-run"\n',
            encoding="utf8",
        )

    def test_api_setup_and_run_use_local_history_without_copying_credentials(self):
        self.custom()
        os.environ["FIXTURE_CREDENTIAL"] = self.value
        before = self.config.read_bytes()

        def start(*args):
            self.assertNotIn("FIXTURE_CREDENTIAL", os.environ)
            self.assertEqual(os.environ["CODEX_HOME"], str(self.home))
            self.assertEqual(providers.active().model, "local-model")
            self.assertEqual(providers.active().variable, "FIXTURE_CREDENTIAL")
            self.assertEqual(providers.local_home(self.home), self.source)
            self.assertEqual(providers.execution_home(self.home), self.source)
            self.assertEqual(providers.source_home(), self.source)
            self.assertEqual((self.root / ".private/local-codex.sha256").read_bytes(),
                             providers._fingerprint(self.source))
            self.assertFalse((self.home / "config.toml").exists())
            self.assertFalse((self.home / "auth.json").exists())

        for mode in ("setup", "run"):
            with (
                patch.dict(os.environ),
                patch("launch.data_root", return_value=self.root),
                patch("launch.signed_in", side_effect=AssertionError("Unexpected login probe")),
                patch("launch.check", return_value=True),
                patch("launch.serve", side_effect=start) as serve,
                patch("team.Team") as team,
            ):
                self.assertEqual(launch.main([mode, "--no-open"]), 0)
                team.return_value.setup.assert_called_once()
                serve.assert_called_once()
                self.assertIsNone(providers.active())
                self.assertEqual(os.environ["FIXTURE_CREDENTIAL"], self.value)
        self.assertEqual(before, self.config.read_bytes())

    def test_existing_login_and_explicit_mode(self):
        self.home.mkdir(parents=True)
        self.auth.write_text(json.dumps({"tokens": {"access_token": self.value}}))
        self.assertIsNone(self.detect())
        os.environ["OPENAI_API_KEY"] = self.value
        (self.home / "auth.json").write_text("{}")
        self.assertIsNone(self.detect())
        self.assertIsNone(self.detect("login"))
        self.assertEqual(self.detect("api").key, self.value)

    def start(self, mode="setup", auth="auto", signed=True, on_serve=None):
        with (
            patch.dict(os.environ),
            patch("launch.data_root", return_value=self.root),
            patch("launch.signed_in", return_value=signed) as probe,
            patch("launch.subprocess.run", side_effect=AssertionError("Unexpected login invocation")),
            patch("launch.check", return_value=True),
            patch("launch.serve", side_effect=on_serve, return_value=None),
            patch("team.Team"),
        ):
            self.assertEqual(launch.main([mode, "--no-open", "--auth", auth]), 0)
            self.assertIsNone(providers.local_home(self.home))
            self.assertIsNone(providers.execution_home(self.home))
            self.assertIsNone(providers.source_home())
        return probe

    def test_local_sign_in_without_importing_tokens(self):
        self.auth.write_text("must never parse or copy")
        initial = 'cli_auth_credentials_store = "keyring"\n[mcp_servers.personal]\ncommand="private-fixture"'
        self.config.write_text(initial)
        os.environ["OPENAI_API_KEY"] = self.value

        def check(*args):
            self.assertEqual(os.environ["CODEX_HOME"], str(self.home))
            self.assertEqual(providers.local_home(self.home), self.source)
            with self.assertRaises(RuntimeError):
                providers.local_home(self.root / "other")
            guest = self.root / "项目" / ("a" * 64) / "helper"
            guest.mkdir(parents=True, exist_ok=True)
            for conn in (
                native._Connection(self.root),
                native._Connection(guest, True, isolation.profile(guest, [])),
            ):
                with (
                    patch("native.subprocess.Popen") as proc,
                    patch("native.threading.Thread"),
                    patch("native.codex_executable", return_value="codex"),
                    patch.object(conn, "call", return_value={"config": {}}),
                ):
                    conn.start()
                cmd = proc.call_args.args[0]
                child = proc.call_args.kwargs
                self.assertEqual(child["env"]["CODEX_HOME"], str(self.source))
                self.assertNotIn("OPENAI_API_KEY", child["env"])
                self.assertEqual(child["cwd"], conn.root)
                self.assertNotIn("cli_auth_credentials_store", str(cmd))
                self.assertIn("features.hooks=false", cmd)
                self.assertNotIn("private-fixture", str(cmd))
                self.assertNotIn("mcp_servers", str(cmd))
                if not conn.guest:
                    owner_command, owner_env = cmd, child["env"]
                else:
                    self.assertEqual(cmd, owner_command)
                    self.assertEqual(child["env"], owner_env)
                if conn.guest:
                    self.assertNotIn("features.memories=false", cmd)
                    self.assertNotIn("features.skip_host_skill_discovery=true", cmd)
                    self.assertNotIn("default_permissions", str(cmd))

        for mode in ("setup", "run", "setup"):
            probe = self.start(mode, on_serve=check)
            probe.assert_called_once_with(self.source)
            (self.root / ".private/state.sqlite").touch()
        self.assertFalse((self.home / "auth.json").exists())
        self.assertEqual(self.auth.read_text(), "must never parse or copy")
        self.assertEqual(self.config.read_text(), initial)

    def test_existing_codex_tools_are_inherited_without_overrides(self):
        personal = '[mcp_servers.ego_browser]\ncommand="personal"'
        self.config.write_text(personal)
        launch.prepare(self.root)
        guest = self.root / "项目" / ("a" * 64) / "helper"
        guest.mkdir(parents=True)
        flags = []
        with providers.session(self.source, self.home, "auto", probe=lambda p: True):
            for conn in (native._Connection(self.root),
                         native._Connection(guest, True, isolation.profile(guest, []))):
                with (
                    patch("native.subprocess.Popen") as process,
                    patch("native.threading.Thread"),
                    patch("native.codex_executable", return_value="codex"),
                    patch.object(conn, "call", return_value={
                        "config": {"mcp_servers": {"ego_browser": {"enabled": True}}}
                    }),
                    patch.object(conn, "close") as close,
                ):
                    conn.start()
                    close.assert_not_called()
                    args = process.call_args.args[0]
                    self.assertNotIn("mcp_servers", str(args))
                    self.assertNotIn("personal", str(args))
                    flags.append(args)
        self.assertEqual(flags[0], flags[1])
        self.assertEqual(self.config.read_text(), personal)

    def test_unrequested_hooks_still_fail_closed(self):
        launch.prepare(self.root)
        for unsafe in ({"features": {"hooks": True}}, {"notify": ["unexpected"]}):
            conn = native._Connection(self.root)
            with (
                providers.session(self.source, self.home, "auto", probe=lambda p: True),
                patch("native.subprocess.Popen"),
                patch("native.threading.Thread"),
                patch("native.codex_executable", return_value="codex"),
                patch.object(conn, "call", return_value={"config": unsafe}),
                patch.object(conn, "close") as close,
                self.assertRaises(native.Rejected),
            ):
                conn.start()
            close.assert_called_once()

    def test_local_status_uses_cli_and_suppresses_its_output(self):
        os.environ["OPENAI_API_KEY"] = os.environ["CODEX_THREAD_ID"] = self.value
        with (
            patch("native.codex_executable", return_value="codex"),
            patch("launch.subprocess.run") as run,
            patch("builtins.print") as output,
        ):
            for code, stdout, stderr, expected in (
                (0, b"", b"Logged in using ChatGPT", True),
                (0, b"Logged in with ChatGPT", b"", True),
                (0, b"Not logged in with ChatGPT", b"", False),
                (1, b"Logged in using ChatGPT", b"", False),
                (0, b"", b"Logged in using an API key", False),
            ):
                run.return_value = subprocess.CompletedProcess([], code, stdout, stderr)
                self.assertIs(launch.signed_in(self.source), expected)
            self.assertEqual(run.call_args.args[0], ["codex", "login", "status"])
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["CODEX_HOME"], str(self.source))
            self.assertNotIn("CODEX_THREAD_ID", env)
            self.assertNotIn("OPENAI_API_KEY", env)
            run.side_effect = subprocess.TimeoutExpired("status", 15)
            self.assertFalse(launch.signed_in(self.source))
            output.assert_not_called()

    def test_pinned_home_cannot_silently_switch_on_logout_or_relocation(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.start(signed=False)
        self.start(auth="login").assert_called_once_with(self.source)
        with self.assertRaises(RuntimeError):
            self.start(auth="login", signed=False)
        with patch.dict(os.environ, CODEX_HOME=str(self.root.parent / "other")):
            with self.assertRaises(RuntimeError):
                self.start("run")
        self.start("run").assert_called_once_with(self.source)

    def test_incomplete_setup_does_not_pin_a_directory(self):
        with (
            patch.dict(os.environ),
            patch("launch.data_root", return_value=self.root),
            patch("launch.signed_in", return_value=True),
            patch("launch.check", return_value=False),
            patch("team.Team") as team,
        ):
            self.assertEqual(launch.main(["setup", "--no-open"]), 1)
            team.assert_not_called()
        self.assertFalse((self.root / ".private/local-codex.sha256").exists())
        self.start(auth="login").assert_called_once_with(self.source)

    def test_existing_api_only_team_keeps_its_history_directory(self):
        private = self.root / ".private"
        private.mkdir(parents=True)
        old = private / "state.sqlite"
        old.write_bytes(b"existing team and bindings")
        (self.home / "sessions").mkdir(parents=True)
        history = self.home / "sessions" / "previous.jsonl"
        history.write_bytes(b"previous")
        os.environ["OPENAI_API_KEY"] = self.value

        def api_only(*args):
            self.assertIsNone(providers.local_home(self.home))
            self.assertEqual(providers.active().key, self.value)
            self.assertEqual(providers.source_home(), self.source)
            self.assertEqual(providers.execution_home(self.home), self.home)
            with self.assertRaises(RuntimeError):
                providers.execution_home(self.root / "other")

        for mode in ("setup", "run"):
            self.start(mode, on_serve=api_only).assert_not_called()
            self.assertEqual((private / "local-codex.sha256").read_bytes(), providers._fingerprint(self.home))
            self.assertEqual(old.read_bytes(), b"existing team and bindings")
            self.assertEqual(history.read_bytes(), b"previous")
        del os.environ["OPENAI_API_KEY"]
        for auth in ("auto", "login"):
            with self.assertRaises(RuntimeError):
                self.start("run", auth=auth)
        self.assertEqual(old.read_bytes(), b"existing team and bindings")
        self.assertEqual(history.read_bytes(), b"previous")

    def test_existing_api_env_keeps_history_if_local_desktop_is_signed_in(self):
        private = self.root / ".private"
        private.mkdir(parents=True)
        (private / "state.sqlite").write_bytes(b"existing API team")
        self.auth.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "unrelated"}}))
        original = self.auth.read_bytes()

        def check_api(*args):
            self.assertIsNone(providers.local_home(self.home))
            self.assertEqual(providers.execution_home(self.home), self.home)
            self.assertEqual(providers.active().key, self.value)
            self.assertEqual(providers.active().variable, "CODEX_API_KEY")

        with patch.dict(os.environ, CODEX_API_KEY=self.value):
            for auth in ("auto", "api"):
                self.start("run", auth=auth, on_serve=check_api).assert_not_called()
        self.assertEqual(self.auth.read_bytes(), original)
        self.assertEqual((private / "state.sqlite").read_bytes(), b"existing API team")
        with self.assertRaises(RuntimeError):
            self.start("run", signed=True)

    def test_unmarked_old_signin_is_never_claimed_by_ambient_api(self):
        private = self.root / ".private"
        private.mkdir(parents=True)
        (private / "state.sqlite").write_bytes(b"original team and bindings")
        self.home.mkdir()
        old = self.home / "auth.json"
        old.write_text("do not parse or replace", encoding="utf8")
        os.environ["OPENAI_API_KEY"] = self.value
        for mode in ("auto", "login"):
            with self.assertRaisesRegex(RuntimeError, "--auth api"):
                self.start("run", auth=mode)
        self.assertFalse((private / "local-codex.sha256").exists())

        def check_explicit(*args):
            self.assertEqual(providers.execution_home(self.home), self.home)
            self.assertIsNone(providers.local_home(self.home))
            self.assertEqual(providers.active().key, self.value)

        self.start("run", auth="api", on_serve=check_explicit).assert_not_called()
        self.assertEqual((private / "local-codex.sha256").read_bytes(), providers._fingerprint(self.home))
        self.assertEqual((private / "state.sqlite").read_bytes(), b"original team and bindings")
        self.assertEqual(old.read_text("utf8"), "do not parse or replace")

    def test_unmarked_sessions_are_not_rebound_even_when_chatgpt_is_signed_in(self):
        (self.home / "sessions").mkdir(parents=True)
        with self.assertRaises(RuntimeError):
            self.start(signed=True)
        self.assertFalse((self.root / ".private/local-codex.sha256").exists())
        self.custom()
        os.environ["FIXTURE_CREDENTIAL"] = self.value
        self.start(on_serve=lambda *_: self.assertEqual(providers.execution_home(self.home), self.home))
        self.assertEqual((self.root / ".private/local-codex.sha256").read_bytes(), providers._fingerprint(self.home))

    def test_no_login_or_api_stops_before_creating_team(self):
        for mode in ("run", "setup"):
            with (
                patch.dict(os.environ),
                patch("launch.data_root", return_value=self.root),
                patch("launch.signed_in", return_value=False),
                patch("launch.subprocess.run", side_effect=AssertionError("No independent login")),
                patch("launch.check", return_value=True),
                patch("team.Team") as team,
                self.assertRaisesRegex(RuntimeError, "ChatGPT.*API"),
            ):
                launch.main([mode, "--no-open"])
            team.assert_not_called()
            self.assertFalse((self.root / ".private/state.sqlite").exists())
            self.assertFalse((self.root / ".private/local-codex.sha256").exists())
            self.assertFalse((self.home / "auth.json").exists())

    def test_legacy_login_flag_only_checks_existing_local_chatgpt(self):
        self.home.mkdir(parents=True)
        old_file = self.home / "auth.json"
        old_file.write_text("legacy data must not be opened or overwritten", encoding="utf8")
        os.environ["OPENAI_API_KEY"] = self.value
        with self.assertRaises(RuntimeError):
            self.start(auth="login", signed=False)
        self.start(auth="login", on_serve=lambda *_: self.assertIsNone(providers.active())).assert_called_once_with(self.source)
        self.assertEqual(old_file.read_text("utf8"), "legacy data must not be opened or overwritten")

    def test_custom_provider_and_explicit_api_do_not_probe_chatgpt(self):
        os.environ["OPENAI_API_KEY"] = self.value
        self.start(auth="api").assert_not_called()
        self.custom()
        os.environ["FIXTURE_CREDENTIAL"] = self.value
        self.start().assert_not_called()
        self.assertEqual((self.root / ".private/local-codex.sha256").read_bytes(), providers._fingerprint(self.source))
        del os.environ["FIXTURE_CREDENTIAL"]
        with self.assertRaises(RuntimeError):
            self.start()

    def test_key_only_first_install_requires_no_preexisting_codex_home(self):
        self.source.rmdir()
        os.environ["CODEX_API_KEY"] = self.value

        def api_only(*args):
            self.assertEqual(providers.local_home(self.home), self.source)
            self.assertEqual(providers.execution_home(self.home), self.source)
            self.assertEqual(providers.source_home(), self.source)
            self.assertEqual(providers.active().variable, "CODEX_API_KEY")
            self.assertEqual(providers.active().key, self.value)
            self.assertNotIn("CODEX_API_KEY", os.environ)

        self.start(on_serve=api_only).assert_not_called()
        self.assertTrue(self.source.is_dir())
        self.assertFalse(self.auth.exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(os.environ["CODEX_API_KEY"], self.value)

    def test_custom_endpoint_with_a_local_chatgpt_signin_keeps_its_own_key(self):
        self.auth.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "unrelated"}}))
        self.config.write_text('openai_base_url = "https://api.example/v1"', encoding="utf8")
        os.environ["OPENAI_API_KEY"] = self.value
        self.start(on_serve=lambda *_: self.assertEqual(providers.active().key, self.value)).assert_not_called()

    def test_existing_pin_cannot_be_overwritten(self):
        dedicated = launch.prepare(self.root)
        marker = self.root / ".private/local-codex.sha256"
        with providers.session(self.source, dedicated, "auto", probe=lambda _: True):
            marker.write_bytes(b"0" * 64)
            with self.assertRaises(RuntimeError):
                providers.pin_local_home(dedicated)
        self.assertEqual(marker.read_bytes(), b"0" * 64)
        with self.assertRaises(RuntimeError):
            self.start()

    def test_openai_environment_and_file_keys(self):
        for name in ("OPENAI_API_KEY", "CODEX_API_KEY"):
            with patch.dict(os.environ, {name: self.value}):
                api = self.detect()
                self.assertEqual(api.url, "https://api.openai.com/v1")
                self.assertEqual(api.key, self.value)
                self.assertNotIn(self.value, repr(api))
        self.auth.write_text(
            json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": self.value})
        )
        self.config.write_text(
            'openai_base_url = "https://gateway.example/v1/"\nmodel = "alpha"'
        )
        api = self.detect()
        self.assertEqual(
            (api.key, api.url, api.model),
            (self.value, "https://gateway.example/v1", "alpha"),
        )
        self.custom("requires_openai_auth = true")
        os.environ["OPENAI_API_KEY"] = "other"
        self.assertEqual(self.detect().key, self.value)

    def test_no_fallback_to_unrelated_keys_or_foreign_endpoints(self):
        self.auth.write_text(json.dumps({"OPENAI_API_KEY": self.value}))
        os.environ["OPENAI_BASE_URL"] = "https://other.example/v1"
        with self.assertRaises(RuntimeError):
            self.detect()
        os.environ["OPENAI_API_KEY"] = self.value
        self.custom()
        with self.assertRaises(RuntimeError):
            self.detect()
        self.custom('wire_api = "responses"')
        self.assertFalse(self.detect().key)

    def test_keyless_local_provider_never_inherits_an_unrelated_key(self):
        self.custom('wire_api="responses"')
        os.environ["OPENAI_API_KEY"] = self.value
        for mode in ("api", "auto"):
            with providers.session(self.source, self.home, mode, probe=Mock(side_effect=AssertionError())) as api:
                self.assertEqual(api.key, "")
                self.assertEqual(api.variable, "")
                self.assertEqual(providers.execution_home(self.home), self.source)
                self.assertNotIn("OPENAI_API_KEY", os.environ)
        self.assertEqual(os.environ["OPENAI_API_KEY"], self.value)

    def test_custom_profile_and_model_override(self):
        self.config.write_text(
            'profile = "selected"\n[profiles.selected]\nmodel = "test"\nmodel_reasoning_effort = "high"\n'
        )
        os.environ["OPENAI_API_KEY"] = self.value
        self.assertEqual(self.detect().effort, "high")
        os.environ["BANZI_MODEL"] = "different"
        self.assertEqual(self.detect().effort, "")
        self.assertEqual(self.detect().model, "different")

    def test_unsupported_and_malformed_input_has_no_secret_in_error(self):
        os.environ["OPENAI_API_KEY"] = self.value
        for config in (
            'openai_base_url = "https://example.org/?key=' + self.value + '"',
            'openai_base_url = "https://user:' + self.value + '@example.org/v1"',
            'openai_base_url = "http://remote.example/v1"',
            'model_provider = "missing"',
            "invalid = " + self.value,
            'model = ["invalid"]',
        ):
            self.config.write_text(config)
            with self.assertRaises(RuntimeError) as error:
                self.detect()
            self.assertNotIn(self.value, str(error.exception))
        self.custom('wire_api="chat"\nexperimental_bearer_token="' + self.value + '"')
        with self.assertRaises(RuntimeError):
            self.detect()

    def test_owner_and_teammate_receive_only_selected_key(self):
        self.custom()
        os.environ.update(
            FIXTURE_CREDENTIAL=self.value,
            OPENAI_API_KEY="unused",
            CODEX_THREAD_ID="old",
        )
        launch.prepare(self.root)
        guest = self.root / "项目" / ("a" * 64) / "helper"
        guest.mkdir(parents=True)
        with providers.session(self.source, self.home, "auto"):
            for conn in [
                native._Connection(self.root),
                native._Connection(guest, True, isolation.profile(guest, [])),
            ]:
                with (
                    patch("native.subprocess.Popen") as proc,
                    patch("native.threading.Thread"),
                    patch("native.codex_executable", return_value="codex"),
                    patch.object(conn, "call", return_value={"config": {}}),
                ):
                    conn.start()
                args = proc.call_args.args[0]
                env = proc.call_args.kwargs["env"]
                self.assertEqual(env["CODEX_HOME"], str(self.source))
                self.assertNotIn("FIXTURE_CREDENTIAL", env)
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertNotIn("CODEX_THREAD_ID", env)
                self.assertNotIn(self.value, str(args))
                self.assertNotIn("should-never-run", str(args))
                spec = next(
                    x for x in args if x.startswith("model_providers.banzi_api=")
                )
                provider = tomllib.loads(spec)["model_providers"]["banzi_api"]
                self.assertEqual(env[provider["env_key"]], self.value)
                self.assertIn(
                    'shell_environment_policy.exclude=["' + provider["env_key"] + '"]',
                    args,
                )
                self.assertEqual(provider["wire_api"], "responses")

    def test_missing_catalog_entry_and_no_effort_on_wire(self):
        self.custom()
        os.environ["FIXTURE_CREDENTIAL"] = self.value
        with providers.session(self.source, self.home, "auto"):
            conn = native._Connection(self.root)
            conn.rows = Mock(return_value=[])
            self.assertEqual(conn.models(), {"local-model": [""]})
            member = dict(name="Helper", model="previous", effort="high")
            self.assertEqual(native.session_member(member)["model"], "local-model")
            path = self.root / "项目" / "班长" / "helper"
            path.mkdir(parents=True)
            chat = dict(
                uid="owner",
                member="helper",
                cid="owner:helper",
                cwd=str(path),
                project=conn.project(path.parent, "Owner"),
            )
            conn.verify = Mock()
            thread = dict(id="id", cwd=str(path), turns=[], status={"type": "idle"})
            conn.call = Mock(return_value=dict(thread=thread, turn={"id": "turn"}))
            chat["thread"] = conn.create(member, chat)
            conn.update(member, chat)
            conn.send(member, chat, [], "test")
            methods = set()
            for args, kwargs in conn.call.call_args_list:
                methods.add(args[0])
                if "model" in kwargs:
                    self.assertEqual(kwargs["model"], "local-model")
                self.assertNotIn("effort", kwargs)
                self.assertNotIn("model_reasoning_effort", kwargs.get("config", {}))
            self.assertTrue(
                {
                    "thread/start",
                    "thread/resume",
                    "thread/settings/update",
                    "turn/start",
                }
                <= methods
            )
        self.assertEqual(native.session_member(member)["effort"], "high")
        self.assertEqual(member["model"], "previous")
