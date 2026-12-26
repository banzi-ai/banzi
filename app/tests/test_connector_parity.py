"""Check the actual clean-install binding path with a synthetic operator registry."""

import hashlib
import importlib.util
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import extensions
import installed_skills
import isolation
import native
import settings
import team
import update_source


class ConnectorParity(unittest.TestCase):
    def test_room_grants_cannot_reuse_an_owner_or_another_binding(self):
        mid = "a" * 32
        uid = team.group_uid(mid, "one", "oc_room")
        c = dict(group=True, member=mid, uid=uid, cid=uid + ":" + mid, thread="original")
        room = dict(group=True, binding="one", member=mid, room="oc_room")
        state = dict(chats={c["cid"]: c}, people={uid: room}, apps={mid: {"version": "one"}}, revoked=[])
        self.assertEqual(team.recipient_id(state, c), uid)
        self.assertIsNone(team.recipient_id(state, dict(c, member="b" * 32)))
        self.assertIsNone(team.recipient_id(state, dict(c, group=False)))
        origin = dict(group=True, groupProof="e" * 64, at=100, chat="oc_room",
                      version="one", person=uid, message="om_post", **{"from": "ou_sender"})
        job = dict(id="request", cid=c["cid"], thread=c["thread"], via="飞书", origin=origin, status="排队")
        store = {"group-turn:" + c["cid"]: "request", "request": job}
        with self.assertRaises(native.Rejected):
            team.sender_context(store, state, c)
        job["status"] = "已提交"
        self.assertEqual(team.sender_context(store, state, c), team.group_fields(origin))
        state["apps"][mid]["version"] = "two"
        self.assertIsNone(team.recipient_id(state, c))
        with self.assertRaises(native.Rejected):
            team.sender_context(store, state, c)

    def test_release_and_updater_require_the_same_connectors(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "release.py"
        spec = importlib.util.spec_from_file_location("build", script)
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        names = {
            "ego_recovery.py",
            "ego_recovery.mjs",
            "guest_browser.mjs",
            "scoped_browser.py",
            "shared_read.py",
            "metric_tool.py",
            "installed_skills.py",
            "skill_clients.py",
        }
        self.assertTrue(names <= set(release.APP_FILES))
        self.assertTrue(names <= update_source._REQUIRED)
        self.assertTrue({f + ".py" for f in extensions._BUNDLED} <= names)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        payload = {name: b"sample" for name in release.APP_FILES}
        for name, data in payload.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        (root / "installed_skills.sha256").write_bytes(b"local")
        release.check_install(root, payload)
        with self.assertRaises(ValueError):
            release.check_install(
                root, dict(payload, **{"installed_skills.py": b"other"})
            )
        (root / "unshipped.py").touch()
        with self.assertRaises(ValueError):
            release.check_install(root, payload)

    def test_fresh_install_pinned_skill_first_dm_and_read_only_page(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, root = tmp / "home", tmp / "state"
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(settings, "desktop", return_value=False))
        self.enterContext(patch.object(settings, "data_root", return_value=root))
        self.enterContext(
            patch.dict(
                os.environ, BANZI_ALLOW_GUESTS="1", BANZI_DISCOVER_DESKTOP_SKILLS="0"
            )
        )
        self.enterContext(patch("provider_config._local", None))
        slug = "fixture"
        skill = home / ".codex" / "skills" / slug / "SKILL.md"
        api = skill.parent / ".local-api"
        api.mkdir(parents=True)
        skill.write_text(
            "---\nname: fixture\ndescription: Test\n---\n", encoding="utf8"
        )
        site = "https://reports.example.org"
        policy = dict(
            version=1, skill=slug, sites=[site + "/team"], extra=[], rules={site: {}}
        )
        payload = {
            "sites.json": json.dumps(policy).encode(),
            "ops.py": b"def operations(s): return {}",
        }
        for name, data in payload.items():
            (api / name).write_bytes(data)
        files = {k: hashlib.sha256(v).hexdigest() for k, v in payload.items()}
        catalog = dict(version=1, files={slug: files}, entries={slug: [slug, "ops.py"]})
        manifest = home / ".codex" / "banzi-local" / "registry.json"
        manifest.parent.mkdir()
        manifest.write_bytes(json.dumps(catalog).encode())
        t = team.Team(root, codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(t.s.db.close)
        (root / ".codex-community").mkdir()
        self.enterContext(
            patch.dict(os.environ, CODEX_HOME=str(root / ".codex-community"))
        )
        self.assertNotIn(str(skill), t.available_skills())
        self.assertFalse(extensions.enabled(t))
        pin = t.s.root / "installed_skills.sha256"
        pin.write_text(
            hashlib.sha256(manifest.read_bytes()).hexdigest(), encoding="ascii"
        )
        self.assertTrue(extensions.enabled(t))
        self.assertEqual(t.available_skills()[str(skill)], slug)
        self.assertEqual(t.assigned_skill(skill), str(skill))
        (t.s.root / "banzi-pages.json").write_text(
            json.dumps(
                {slug: {"weekly": {"url": site + "/team", "selector": "#orders"}}}
            ),
            encoding="utf8",
        )
        uid, mid = "9" * 64, "1" * 32
        cid = uid + ":" + mid
        cwd = root / "项目" / uid / mid
        cwd.mkdir(parents=True)
        m = dict(
            id=mid,
            ready=True,
            business={slug: str(skill)},
            space=0,
            spaceName="Banzi · Sample · aabbccddeeff",
            effort="medium",
            model="sample",
        )
        p = isolation.profile(cwd, [skill.parent], member=m)
        c = dict(
            uid=uid,
            member=mid,
            cid=cid,
            cwd=str(cwd),
            thread="sample",
            verifiedProfile=p["name"],
            project="local-" + native.key(str(cwd.parent)),
        )
        state = t.get()
        state.update(
            members={mid: m},
            chats={cid: c},
            apps={mid: {"version": "one"}},
            people={uid: {mid: "sender"}},
        )
        t.save(state)
        t.s.put("isolate:" + cid, dict(p, desktopTools={"untrusted": {}}))
        client = t.client(c)
        self.assertEqual(client.profile["desktopTools"], {})
        t.guide = Mock()
        with patch("guest_config.install") as installer:
            extensions.sync_access(t, c)
            installer.assert_not_called()
        self.assertEqual(
            set(client.profile["desktopTools"]), {"ego_browser", "banziapi"}
        )
        writer = client._connect()
        with (
            patch("native.subprocess.Popen") as process,
            patch("native.threading.Thread"),
            patch("native.codex_executable", return_value="codex"),
            patch.object(writer, "call"),
        ):
            writer.start()
        argv = process.call_args.args[0]
        config = tomllib.loads(
            "\n".join(argv[i + 1] for i, s in enumerate(argv) if s == "-c")
        )
        self.assertEqual(
            config["permissions"][p["name"]]["filesystem"][str(api)], "none"
        )
        active = config["mcp_servers"]
        self.assertEqual(active["banzi_shared_page"]["enabled_tools"], ["banzi_page"])
        self.assertEqual(active["ego_browser"]["enabled_tools"], ["browser"])
        self.assertEqual(active["banziapi"]["enabled_tools"], ["skill_api"])
        self.assertEqual(writer.config(m, c)["config"]["mcp_servers"], active)
        self.assertNotIn(site, str(argv))
        state["revoked"].append(cid)
        t.save(state)
        self.assertFalse(extensions.guest_servers(t, c))
        pin.write_bytes(b"changed")
        self.assertFalse(installed_skills.enabled())
        self.assertFalse(extensions.enabled(t))
