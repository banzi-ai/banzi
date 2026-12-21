"""Exercise the standalone startup path with synthetic providers, never real accounts."""

import json
import os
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

    def test_api_setup_and_run_keep_dedicated_home(self):
        self.custom()
        os.environ["FIXTURE_CREDENTIAL"] = self.value
        before = self.config.read_bytes()

        def start(*args):
            self.assertNotIn("FIXTURE_CREDENTIAL", os.environ)
            self.assertEqual(os.environ["CODEX_HOME"], str(self.home))
            self.assertEqual(providers.active().model, "local-model")
            self.assertFalse((self.home / "config.toml").exists())
            self.assertFalse((self.home / "auth.json").exists())

        for mode in ("setup", "run"):
            with (
                patch.dict(os.environ),
                patch("launch.data_root", return_value=self.root),
                patch("launch.login") as login,
                patch("launch.check", return_value=True),
                patch("launch.serve", side_effect=start) as serve,
                patch("team.Team") as team,
            ):
                self.assertEqual(launch.main([mode, "--no-open"]), 0)
                login.assert_not_called()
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

    def test_cloud_login_is_never_imported(self):
        self.auth.write_text(
            json.dumps({"auth_mode": "chatgpt", "tokens": {"id_token": self.value}})
        )
        os.environ["OPENAI_API_KEY"] = "unused"
        with (
            patch("launch.data_root", return_value=self.root),
            patch("launch.login") as login,
            patch("launch.check", return_value=True),
            patch("launch.serve"),
            patch("team.Team"),
        ):
            launch.main(["setup", "--no-open"])
            login.assert_called_once_with(self.root)
        self.assertFalse((self.home / "auth.json").exists())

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
                    patch.object(conn, "call"),
                ):
                    conn.start()
                args = proc.call_args.args[0]
                env = proc.call_args.kwargs["env"]
                self.assertEqual(env["CODEX_HOME"], str(self.home))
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
