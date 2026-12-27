"""Exercise the scoped skill transport without live endpoints or installed profiles."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import guest_config
import settings
import skill_api_tool as api


class SkillClient(TestCase):
    def setUp(self):
        self.desktop = self.enterContext(
            patch.object(settings, "desktop", return_value=True)
        )
        self.connection = self.enterContext(
            patch("skill_api_tool.http.client.HTTPConnection")
        )
        self.nonce = self.enterContext(
            patch("browser_tool._nonce", return_value="1" * 64)
        )
        self.profile = "banzi_" + "a" * 16
        self.params = dict(skill="example", operation="list", args={})
        self.conn = self.connection.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"operations":["video"]}'

    def call(self, arguments, name="skill_api"):
        return api.respond(
            self.profile,
            dict(
                id=12, method="tools/call", params=dict(name=name, arguments=arguments)
            ),
        )

    def test_fixed_transport_per_call_grant_and_data(self):
        request = self.call(self.params)
        self.assertFalse(request["result"]["isError"])
        self.assertEqual(
            json.loads(request["result"]["content"][0]["text"]),
            {"operations": ["video"]},
        )
        self.connection.assert_called_once_with(
            "127.0.0.1", settings.DESKTOP_PORT, timeout=165
        )
        method, path, data = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/scoped-skill"))
        self.assertEqual(
            json.loads(data),
            dict(profile=self.profile, op="skill_api", args=self.params),
        )
        self.assertNotIn(self.nonce.return_value, data.decode())
        self.assertEqual(
            self.conn.request.call_args.kwargs["headers"]["X-Read-Grant"], "1" * 64
        )
        self.conn.close.assert_called_once()
        self.nonce.return_value = "2" * 64
        sample = dict(
            self.params,
            operation="inspect",
            args={
                "items": [
                    "附件/样例.png",
                    "https://example.com/media.png",
                ]
            },
        )
        self.assertFalse(self.call(sample)["result"]["isError"])
        self.assertEqual(self.nonce.call_count, 2)
        self.assertEqual(
            self.conn.request.call_args.kwargs["headers"]["X-Read-Grant"], "2" * 64
        )
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["args"], sample)
        self.assertEqual(self.conn.request.call_args.args[1], "/api/scoped-skill")

    def test_no_implicit_grants_or_generic_transport_controls(self):
        query = dict(self.params, operation="query")
        for invalid in (
            None,
            {},
            dict(query, profile="other"),
            dict(query, operation=""),
            dict(query, skill=" "),
            dict(query, operation="https://example.com/"),
            dict(query, skill="../wrong"),
            dict(query, args=[]),
            dict(query, args={"cmd": "x"}),
            dict(query, args={"url": "https://example.com"}),
            dict(query, args={"Headers": {}}),
            dict(self.params, args={"extra": "x"}),
        ):
            self.assertEqual(self.call(invalid)["error"]["code"], -32602)
        self.assertEqual(self.call(query, name="browser")["error"]["code"], -32602)
        with self.assertRaises(ValueError):
            api.servers("bad-profile")
        with self.assertRaises(ValueError):
            api.read("bad-profile", "skill_api", query)
        for invalid in ("x" * 131072, float("nan")):
            self.assertTrue(
                self.call(dict(query, args={"filter": invalid}))["result"]["isError"]
            )
        self.desktop.return_value = False
        self.assertEqual(api.servers(self.profile), {})
        self.assertEqual(
            api.respond(self.profile, dict(id=1, method="tools/list"))["result"][
                "tools"
            ],
            [],
        )
        self.assertEqual(self.call(query)["error"]["code"], -32602)
        self.nonce.assert_not_called()
        self.connection.assert_not_called()

    def test_standard_installation_needs_a_registry_and_uses_its_own_port(self):
        self.desktop.return_value = False
        self.profile = "banzi_" + "b" * 20
        with (
            patch("installed_skills.enabled", return_value=False) as enabled,
            patch("settings.is_guest_enabled", return_value=True) as sharing,
        ):
            self.assertEqual(api.servers(self.profile), {})
            self.assertIn("error", self.call(self.params))
            self.connection.assert_not_called()
            enabled.return_value = True
            config = api.servers(self.profile)["banziapi"]
            self.assertEqual(config["args"][-1], self.profile)
            self.assertEqual(config["enabled_tools"], ["skill_api"])
            self.assertFalse(self.call(self.params)["result"]["isError"])
            self.connection.assert_called_once_with(
                "127.0.0.1", settings.PORT, timeout=165
            )
            self.assertEqual(
                self.conn.request.call_args.kwargs["headers"]["Origin"],
                f"http://127.0.0.1:{settings.PORT}",
            )
            sharing.return_value = False
            self.assertEqual(api.servers(self.profile), {})
            self.assertIn("error", self.call(self.params))
            self.connection.assert_called_once()

    def test_never_retry_or_leak_rejected_responses(self):
        secret = self.nonce.return_value
        for status, raw in (
            (302, secret.encode()),
            (403, secret.encode()),
            (200, b"[1]"),
            (200, json.dumps({"nested": [secret]}).encode()),
            (200, b"{}" + b" " * (2 * 1024 * 1024)),
            (200, b"invalid"),
        ):
            self.conn.reset_mock()
            self.response.status = status
            self.response.read.return_value = raw
            reply = self.call(self.params)
            self.assertTrue(reply["result"]["isError"])
            self.assertNotIn(secret, str(reply))
            self.conn.request.assert_called_once()
            self.conn.close.assert_called_once()
            if status != 200:
                self.response.read.assert_not_called()
        self.nonce.side_effect = ValueError(secret)
        self.connection.reset_mock()
        reply = self.call(self.params)
        self.assertTrue(reply["result"]["isError"])
        self.assertNotIn(secret, str(reply))
        self.connection.assert_not_called()

    def test_extended_timeout_only_for_registered_long_reads(self):
        for slow, seconds in ((False, 165), (True, 360)):
            with patch("extensions.long_read", return_value=slow) as policy:
                request = dict(self.params, operation="sample", args={"timeout": 9999})
                self.assertFalse(self.call(request)["result"]["isError"])
                policy.assert_called_once_with("sample", request["args"])
                self.connection.assert_called_with(
                    "127.0.0.1", settings.DESKTOP_PORT, timeout=seconds
                )
        self.assertEqual(settings.desktop_tool_seconds("banziread"), 390)
        self.assertEqual(settings.desktop_tool_seconds("ego_browser"), 180)

    def test_approval_is_only_for_the_exact_registered_helper(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        fake_py = root / "python.exe"
        fake_py.touch()
        (root / "skill_api_tool.py").touch()
        for module, attr in ((api, "HERE"), (guest_config, "BASE")):
            self.enterContext(patch.object(module, attr, root))
            self.enterContext(
                patch.object(module, "sys", SimpleNamespace(executable=str(fake_py)))
            )
        self.enterContext(
            patch(
                "extensions.approved_servers",
                return_value={"banziapi": ("skill_api_tool.py", ["skill_api"])},
            )
        )
        servers = api.servers(self.profile)
        self.assertEqual(servers["banziapi"]["tool_timeout_sec"], 390)

        def config(registered):
            raw = guest_config._project_config(self.profile, "{}", {}, registered)
            return tomllib.loads(raw.decode())

        output = config(servers)
        self.assertEqual(output["default_permissions"], ":workspace")
        self.assertNotIn("permissions", output)
        self.assertEqual(set(output["mcp_servers"]), {"banziapi"})
        self.assertNotIn("mcp_servers", config({}))
        self.assertEqual(
            output["mcp_servers"]["banziapi"], dict(servers["banziapi"], enabled=True)
        )
        self.assertEqual(
            servers["banziapi"]["tools"], {"skill_api": {"approval_mode": "approve"}}
        )
        for tamper in (
            dict(tool_timeout_sec=180),
            dict(tool_timeout_sec=9999),
            dict(enabled_tools=["skill_api", "other"]),
            dict(tools={}),
            dict(args=["-c", "print(1)"]),
            dict(default_tools_approval_mode="approve"),
            dict(tools={"other": {"approval_mode": "approve"}}),
        ):
            with self.assertRaises(guest_config.GuestConfigError):
                config(dict(banziapi={**servers["banziapi"], **tamper}))

    def test_isolated_stdio_lists_only_the_business_tool(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        for name in ("settings.py", "browser_tool.py", "skill_api_tool.py"):
            shutil.copyfile(api.HERE / name, root / name)
        (root / ".安装标记").touch()
        tmp = root / "工作区" / ".private"
        tmp.mkdir(parents=True)
        (tmp / "state.sqlite").touch()
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18")),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/list"),
            dict(id=3, method="tools/call", params=dict(name="other", arguments={})),
        ]
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                str(root / "skill_api_tool.py"),
                self.profile,
            ],
            cwd=root,
            capture_output=True,
            check=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            input=b"".join(json.dumps(msg).encode() + b"\n" for msg in messages),
        )
        init, listed, rejected = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(init["result"]["serverInfo"]["name"], "banziapi")
        [tool] = listed["result"]["tools"]
        self.assertEqual(tool["name"], "skill_api")
        self.assertFalse(tool["annotations"]["readOnlyHint"])
        self.assertEqual(
            tool["inputSchema"]["required"], ["skill", "operation", "args"]
        )
        self.assertEqual(rejected["error"]["code"], -32602)
