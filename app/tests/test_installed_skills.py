"""Offline Skill registration, grant lifecycle and protected transports."""

import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import browser_tool
import installed_skills as registry
import metric_tool
import scoped_browser
import settings
import shared_read
import skill_api
import skill_clients
from native import Rejected
from team import Store


# This synthetic provider never receives a server address or any real account.
CLIENT = b"""
TOOL = "count"
NAMES = [TOOL]
RETRY = "Retry later"
def valid(op, args): return op == TOOL and args == {}
def tools(): return [dict(name=TOOL)]
def long_read(op, args): return valid(op, args)
def format_result(op, body): return body
"""
READER = b"""
import installed_skills as skills
client = skills.load("sample", "metric_tool.py")
HELP = "Sample counter"
def needs_runtime(member): return "sample" in member["business"]
def fingerprints(): return ["sample"]
def query(g, op, args): return {"count": 3}
def operations(name): return {"check": "Check a sample"}
def invoke(skill, operation, args, workspace, **kw):
    kw["confirm"]()
    return {"ready": workspace.is_dir()}
"""


class Providers(TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = tmp / "data"
        self.home = tmp / "home"
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(registry, "_BASE", tmp))
        self.enterContext(patch.object(registry, "_MODULES", {}))
        self.enterContext(patch.dict(os.environ, BANZI_ALLOW_GUESTS="1"))
        self.desktop = self.enterContext(
            patch.object(settings, "desktop", return_value=False)
        )
        self.enterContext(
            patch.object(settings, "runtime_root", return_value=self.root)
        )
        self.pin = self.root / ".private" / "installed_skills.sha256"
        self.index = self.home / ".codex" / "banzi-local" / "registry.json"
        self.skill = self.home / ".codex" / "skills" / "sample" / "SKILL.md"
        self.api = self.skill.parent / ".local-api"
        for p in (self.pin.parent, self.index.parent, self.api):
            p.mkdir(parents=True)
        self.skill.write_text("Sample", encoding="utf8")
        files = {"metric_tool.py": CLIENT, "shared_read.py": READER}
        for name, data in files.items():
            (self.api / name).write_bytes(data)
        self.catalog = dict(
            version=1,
            files={
                "sample": {
                    name: sha256(data).hexdigest() for name, data in files.items()
                }
            },
            entries={"sample": ["sample", "shared_read.py"]},
        )
        self.enroll()

    def enroll(self):
        data = json.dumps(self.catalog).encode()
        self.index.write_bytes(data)
        self.pin.write_bytes(sha256(data).hexdigest().encode())

    def test_pins_are_per_installation_and_never_found_in_a_skill(self):
        self.assertEqual(registry.names(), ("sample",))
        self.assertTrue(registry.has_entry("sample"))
        self.assertEqual(registry.entry("sample").STATE_ROOT, self.pin.parent)
        legacy = registry._BASE / self.pin.name
        self.desktop.return_value = True
        self.assertFalse(registry.enabled())
        legacy.write_bytes(self.pin.read_bytes())
        self.assertTrue(registry.enabled())
        self.desktop.return_value = False
        self.pin.replace(self.api / self.pin.name)
        self.assertFalse(registry.enabled())
        self.assertIsNone(registry.entry("sample"))
        self.assertFalse(metric_tool.NAMES)
        self.assertEqual(metric_tool.servers("unused"), {})
        self.assertFalse(skill_clients.trusted("sample", self.skill))
        self.assertFalse(
            shared_read.needs_runtime({"business": {"sample": str(self.skill)}})
        )
        self.assertEqual(
            metric_tool.respond(dict(method="tools/list", id=1), None)["result"][
                "tools"
            ],
            [],
        )

    def test_no_discovery_hash_mismatch_or_link_substitutions(self):
        self.assertTrue(skill_clients.trusted("sample", self.skill))
        self.assertEqual(
            registry.files("sample")["shared_read.py"], self.api / "shared_read.py"
        )
        self.assertIsNotNone(registry.entry("sample"))
        target = self.api / "shared_read.py"
        target.write_bytes(b"raise RuntimeError()")
        with self.assertRaises(ValueError):
            registry.entry("sample")
        target.write_bytes(READER)
        # Some managed Windows test runners prohibit creating links. Simulate
        # the extra directory entry on the provider only.
        stat = Path.stat

        def linked(path, **kwargs):
            record = stat(path, **kwargs)
            return (
                Mock(wraps=record, st_mode=record.st_mode, st_nlink=2)
                if path == target
                else record
            )

        with patch.object(Path, "stat", linked), self.assertRaises(ValueError):
            registry.entry("sample")
        with self.assertRaises(ValueError):
            registry.load("sample", "copy.py")
        self.index.write_bytes(b"{}")
        self.assertFalse(registry.enabled())
        with self.assertRaises(ValueError):
            registry.read("sample", "shared_read.py")
        self.catalog["files"]["sample"]["../copy.py"] = sha256(READER).hexdigest()
        self.enroll()
        self.assertFalse(registry.enabled())

    def test_fail_closed_on_unknown_or_ambiguous_bindings(self):
        self.catalog["files"]["other"] = self.catalog["files"]["sample"].copy()
        self.enroll()
        with self.assertRaises(ValueError):
            registry.provider("metric_tool.py")
        self.assertFalse(metric_tool.provider())
        self.assertFalse(metric_tool.NAMES)
        self.catalog["entries"]["sample"] = ["other", "../copy.py"]
        self.enroll()
        self.assertFalse(registry.enabled())

    def conversation(self, *, existing=False):
        if existing:
            self.desktop.return_value = True
            (registry._BASE / self.pin.name).write_bytes(self.pin.read_bytes())
        mid, uid = "2" * 32, "3" * 64
        cwd = self.root / "项目" / uid / mid
        cwd.mkdir(parents=True)
        self.profile = settings.profile_name(str(cwd))
        self.cid = uid + ":" + mid
        self.member = dict(
            id=mid,
            ready=True,
            space=1,
            spaceName="Sample · aabbcc" if existing else "Banzi · Sample · " + "a" * 12,
            business={"sample": str(self.skill)},
        )
        self.chat = dict(
            uid=uid,
            member=mid,
            cwd=str(cwd),
            cid=self.cid,
            verifiedProfile=self.profile,
            thread="sample",
        )
        self.data = dict(
            members={mid: self.member},
            people={uid: {mid: "sender"}},
            apps={mid: dict(version="v1")},
            revoked=[],
            chats={self.cid: self.chat},
        )
        codec = NS(protect=lambda b: b, unprotect=lambda b: b)
        self.store = Store(self.pin.parent, codec=codec)
        self.addCleanup(self.store.db.close)
        self.store.put("isolate:" + self.cid, dict(name=self.profile, cwd=str(cwd)))
        self.team = NS(s=self.store, mockapi=False, get=lambda: self.data, guide=Mock())
        self.pipe = Mock()
        self.pipe.call.return_value = {"ok": True}
        self.bridge = NS(pipes={mid: self.pipe})
        self.readslot = "readgrant:" + self.profile
        self.webslot = "webgrant:" + self.profile
        self.enterContext(patch("protect.UserCodec", return_value=codec))
        self.install = self.enterContext(patch("guest_config.install"))
        shared_read.sync_access(self.team, self.chat)
        if not existing:
            self.install.assert_not_called()

    def test_existing_registration_preserves_old_profile_and_rolls_back_both_grants(
        self,
    ):
        self.conversation(existing=True)
        self.install.assert_called_once()
        servers = self.install.call_args.kwargs["servers"]
        self.assertEqual(set(servers), {"banziread", "banziapi", "ego_browser"})
        self.assertEqual(len(self.profile), len("banzi_") + 16)
        for config in servers.values():
            self.assertEqual(config["args"][-1], self.profile)
            self.assertEqual(config["args"][:2], ["-I", "-S"])
        before = [self.store.get(slot) for slot in (self.readslot, self.webslot)]
        self.assertTrue(all(before))
        self.assertTrue(shared_read.eligible(self.data, self.chat, before[0]))
        self.data["apps"][self.member["id"]]["version"] = "v2"
        self.assertFalse(shared_read.eligible(self.data, self.chat, before[0]))
        self.team.guide.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            shared_read.sync_access(self.team, self.chat)
        self.install.return_value.rollback.assert_called_once()
        self.assertEqual(
            before, [self.store.get(slot) for slot in (self.readslot, self.webslot)]
        )

    def test_bound_operations_and_same_name_referral_cannot_inherit_grant(self):
        self.conversation()
        self.assertEqual(self.team.guide.call_count, 1)
        shared_read.sync_access(self.team, self.chat)
        self.assertEqual(self.team.guide.call_count, 1)
        read = self.store.get(self.readslot)
        nonce = browser_tool._nonce(self.profile)
        self.assertTrue(shared_read.eligible(self.data, self.chat, read))
        self.assertEqual(
            shared_read.registration(self.team, self.chat)["banziread"][
                "enabled_tools"
            ],
            ["count"],
        )
        self.assertEqual(
            shared_read.serve(self.team, self.bridge, self.profile, read["nonce"]),
            {"count": 3},
        )
        request = dict(skill="sample", operation="check", args={})

        def invoke():
            return skill_api.dispatch(
                self.team,
                self.bridge,
                self.profile,
                nonce,
                "skill_api",
                request,
                browser=scoped_browser,
                clients=skill_clients,
            )

        self.assertEqual(invoke(), {"result": {"ready": True}})
        copy = Path(self.chat["cwd"]) / ".referrals" / "sample" / "SKILL.md"
        copy.parent.mkdir(parents=True)
        copy.write_text("Sample", encoding="utf8")
        self.member["business"]["sample"] = str(copy)
        self.assertFalse(shared_read.eligible(self.data, self.chat, read))
        with self.assertRaises(Rejected):
            invoke()
        shared_read.sync_access(self.team, self.chat)
        self.assertIsNone(self.store.get(self.readslot))
        fresh = self.store.get(self.webslot)
        self.assertNotEqual(fresh["nonce"], nonce)
        self.assertEqual(fresh["sites"], [])
        self.assertEqual(shared_read.registration(self.team, self.chat), {})
        self.assertEqual(set(scoped_browser.registration(self.team, self.chat)), {"ego_browser"})
        with self.assertRaises(Rejected):
            invoke()

    def test_reader_without_api_and_rollback_on_failed_guide(self):
        self.catalog["entries"].clear()
        self.enroll()
        self.conversation()
        self.assertEqual(self.store.get(self.webslot)["sites"], [])
        original = self.store.get(self.readslot)
        self.assertTrue(shared_read.eligible(self.data, self.chat, original))
        self.chat["thread"] = "replaced"
        self.assertFalse(shared_read.eligible(self.data, self.chat, original))
        self.team.guide.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            shared_read.sync_access(self.team, self.chat)
        self.assertEqual(self.store.get(self.readslot), original)

    def test_tampered_provider_disables_reading_without_blocking_chat(self):
        self.catalog["entries"].clear()
        self.enroll()
        self.conversation()
        self.assertIsNotNone(self.store.get(self.readslot))
        (self.api / "metric_tool.py").write_bytes(b"raise AssertionError()")
        shared_read.sync_access(self.team, self.chat)
        self.assertIsNone(self.store.get(self.readslot))
        self.assertFalse(shared_read.registration(self.team, self.chat))
        self.assertFalse(metric_tool.long_read("count", {}))

    def test_revoke_during_a_query_suppresses_response(self):
        self.conversation()
        nonce = self.store.get(self.readslot)["nonce"]
        query = Mock(side_effect=lambda *_: self.data["revoked"].append(self.cid))
        with patch.object(registry.entry("sample"), "query", query):
            for token in ("0" * 64, nonce):
                with self.assertRaises(Rejected):
                    shared_read.serve(self.team, self.bridge, self.profile, token)
            query.assert_called_once()

    def test_grant_and_loopback_transport_for_read_only_provider(self):
        self.conversation()
        nonce = self.store.get(self.readslot)["nonce"]
        with patch("http.client.HTTPConnection") as transport:
            conn = transport.return_value
            res = conn.getresponse.return_value
            res.status = 200
            res.read.return_value = b'{"count":3}'
            self.assertEqual(metric_tool.read(self.profile), {"count": 3})
            transport.assert_called_once_with(
                "127.0.0.1",
                settings.runtime_port(),
                timeout=settings.LONG_READ_HTTP_SECONDS,
            )
            self.assertEqual(conn.request.call_args.args[1], "/api/scoped-read")
            self.assertEqual(
                conn.request.call_args.kwargs["headers"]["X-Read-Grant"], nonce
            )
            self.assertNotIn(nonce, conn.request.call_args.args[2].decode())
            res.read.return_value = json.dumps({"echo": nonce}).encode()
            with self.assertRaises(ValueError):
                metric_tool.read(self.profile)
            self.assertEqual(conn.request.call_count, 2)
            with self.assertRaises(ValueError):
                metric_tool.read(self.profile, args={"extra": 1})
            self.assertEqual(conn.request.call_count, 2)

    def test_mac_helpers_keep_keychain_dependencies(self):
        with patch.object(sys, "platform", "darwin"):
            profile = "banzi_" + "b" * 20
            registration = metric_tool.servers(profile)["banziread"]
            self.assertEqual(registration["command"], sys.executable)
            self.assertIn("-I", registration["args"])
            self.assertNotIn("-S", registration["args"])
