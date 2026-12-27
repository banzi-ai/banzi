"""Offline guest browser coverage using a pinned sample policy and a temporary store."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import browser_tool
import scoped_browser as web
import settings
from native import Rejected
from team import Store


class BrowserAccess(TestCase):
    origin = "https://portal.example.org"
    url = origin + "/start"
    slug = "sample"
    uid = "a" * 64
    mid = "b" * 32
    cid = uid + ":" + mid

    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.base / "home"
        self.root = self.base / "data"
        self.cwd = self.root / "项目" / self.uid / self.mid
        self.cwd.mkdir(parents=True)
        self.private = self.root / ".private"
        self.source = self.home / ".codex" / "skills" / self.slug / "SKILL.md"
        self.sites = self.source.parent / ".local-api" / "sites.json"
        self.sites.parent.mkdir(parents=True)
        self.source.write_text("Sample", encoding="utf8")
        self.registry = self.home / ".codex" / "banzi-local" / "registry.json"
        self.registry.parent.mkdir()
        self.pin = self.private / "installed_skills.sha256"
        self.policy = dict(
            version=1,
            skill=self.slug,
            sites=[self.url],
            extra=[],
            rules={self.origin: {}},
        )
        self.desktop = self.enterContext(patch("settings.desktop", return_value=False))
        self.enterContext(patch("settings.runtime_root", return_value=self.root))
        self.enterContext(patch("settings.is_guest_enabled", return_value=True))
        self.enterContext(patch("installed_skills._BASE", self.base))
        self.enterContext(patch("space_guard.root", return_value=self.root))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        codec = SimpleNamespace(protect=lambda data: data, unprotect=lambda data: data)
        self.enterContext(patch("protect.UserCodec", return_value=codec))
        self.store = Store(self.private, codec)
        self.addCleanup(self.store.db.close)
        self.pipe = self.enterContext(patch("bridge.Pipe")).return_value
        self.pipe.call.return_value = dict(principal="owner", ok=True)
        self.visit = self.enterContext(patch("scoped_browser.run_ego"))
        self.visit.return_value = dict(result=dict(visible=True))
        self.enterContext(patch.dict(web._tabs, clear=True))
        self.member = dict(
            id=self.mid,
            business={self.slug: str(self.source)},
            ready=True,
            space=0,
            spaceName="Banzi · Sample · aabbccddeeff",
        )
        self.profile = settings.profile_name(self.cwd)
        self.chat = dict(
            cid=self.cid,
            uid=self.uid,
            member=self.mid,
            cwd=str(self.cwd),
            verifiedProfile=self.profile,
            thread="t",
        )
        self.team = dict(
            chats={self.cid: self.chat},
            members={self.mid: self.member},
            people={self.uid: {self.mid: "recipient"}},
            apps={self.mid: dict(version="version", principal="owner", app={})},
            owners=[],
            revoked=[],
        )
        self.register()

    def register(self, api=False):
        files, entries = {}, {}
        if self.policy is not None:
            self.sites.write_text(json.dumps(self.policy), encoding="utf8")
            files["sites.json"] = hashlib.sha256(self.sites.read_bytes()).hexdigest()
        if api:
            files["service.py"] = "4" * 64
            entries[self.slug] = [self.slug, "service.py"]
        raw = json.dumps(
            dict(version=1, files={self.slug: files}, entries=entries)
        ).encode()
        self.registry.write_bytes(raw)
        self.pin.write_text(hashlib.sha256(raw).hexdigest(), encoding="ascii")

    def save(self, grant=None):
        grant = grant or web.grant_for(self.team, self.chat)
        self.store.put_many(
            {
                "team": self.team,
                "webgrant:" + self.profile: grant,
                "isolate:" + self.cid: dict(name=self.profile, cwd=str(self.cwd)),
            }
        )
        return grant["nonce"]

    def test_legacy_tools_are_disjoint_and_neither_is_registered_in_new_chats(self):
        self.assertTrue(web.available(self.member))
        tools = web.servers(self.profile, self.member)
        self.assertEqual(tools, {})
        self.assertTrue(len(self.profile) == len("banzi_") + 20)
        # Exercise the offline compatibility protocol without exposing it to Codex.
        msg = dict(id=1, method="tools/list")
        listing = browser_tool.respond(self.profile, msg)
        self.assertEqual(
            [tool["name"] for tool in listing["result"]["tools"]], ["browser"]
        )
        pages = dict(hashes={"sample.home": "x"})
        listing = browser_tool.respond(pages, msg)
        self.assertEqual(
            [tool["name"] for tool in listing["result"]["tools"]], ["banzi_page"]
        )
        self.assertEqual(
            browser_tool.servers(pages)["ego_browser"]["enabled_tools"], ["banzi_page"]
        )
        self.register(api=True)
        tools = web.servers(self.profile, self.member)
        self.assertEqual(set(tools), {"banziapi"})
        self.assertEqual(tools["banziapi"]["enabled_tools"], ["skill_api"])
        self.assertEqual(tools["banziapi"]["args"][-1], self.profile)
        self.assertNotIn(self.url, str(tools))
        self.policy = None
        self.register(api=True)
        self.assertEqual(set(web.servers(self.profile, self.member)), {"banziapi"})
        self.assertEqual(web.direct(self.profile, self.save(), "browser", dict(action="sites"))["sites"], [])
        self.visit.assert_not_called()

    def test_no_rule_no_implicit_authority(self):
        def ordinary(member):
            self.assertEqual(web.servers(self.profile, member), {})
            self.assertEqual(web.business_sites(member), [])

        self.pin.unlink()
        ordinary(self.member)
        self.register()
        self.sites.write_bytes(b"{}")
        ordinary(self.member)
        self.register()
        for source in (
            self.home / "imported-skills" / self.slug / "SKILL.md",
            self.home / ".referrals" / self.slug / "SKILL.md",
        ):
            source.parent.mkdir(parents=True)
            source.write_bytes(self.source.read_bytes())
            ordinary(dict(self.member, business={self.slug: str(source)}))
        self.policy["rules"] = {}
        self.register()
        ordinary(self.member)
        for invalid in (dict(ready=False), dict(space=-1), dict(space=True),
                        dict(spaceName=""), dict(retired=True)):
            self.assertFalse(web.available(dict(self.member, **invalid)))

    def test_clean_install_public_tab_belongs_only_to_current_conversation(self):
        self.pin.unlink()
        self.registry.unlink()
        self.member["business"] = {}
        nonce = self.save()
        origin = "https://docs.example.org"
        url = origin + "/manual/教程?q=report"
        self.visit.return_value = dict(result=dict(visible=True), tab=dict(browseOrigin=origin))
        address = (2, 1, 6, "", ("93.184.216.34", 443))

        def invoke(action, **kw):
            return web.direct(self.profile, nonce, "browser", dict(action=action, **kw))

        with patch("browser_tool.socket.getaddrinfo", return_value=[address]) as lookup:
            self.assertEqual(invoke("sites")["sites"], [])
            self.assertTrue(invoke("open", url=url)["visible"])
            self.assertTrue(invoke("read")["visible"])
            self.assertTrue(invoke("scroll", direction="down")["visible"])
            self.assertTrue(invoke("click", ref="@1")["visible"])
            self.assertEqual(lookup.call_count, 4)
            for call in self.visit.call_args_list:
                request = call.args[0]
                self.assertEqual(request["sites"], [origin + "/"])
                self.assertEqual(request["browseOrigin"], origin)
                self.assertEqual(request["business"], [])
                self.assertEqual(request["name"], self.member["spaceName"])
                self.assertEqual(request["id"], 0)
            self.assertFalse(self.store.get("webtab:" + self.profile))
            self.assertEqual(self.store.get("webgrant:" + self.profile)["sites"], [])
            with self.assertRaises(Rejected):
                invoke("fill", ref="@1", text="change")
            lookup.return_value = [address, (2, 1, 6, "", ("127.0.0.1", 443))]
            with self.assertRaises(Rejected):
                invoke("read")
            lookup.return_value = [address]
            self.pipe.call.return_value = dict(principal="owner", ok=False)
            with self.assertRaises(Rejected):
                invoke("read")
            self.assertEqual(self.visit.call_count, 4)

    def test_public_entry_cannot_open_local_credential_or_ambiguous_destinations(self):
        self.member["business"] = {}
        nonce = self.save()
        for url in ("http://docs.example.org/", "https://localhost/", "https://127.0.0.1/",
                    "https://a.local/", "https://x@docs.example.org/", "https://docs.example.org:9443/",
                    "https://docs.example.org/?access_token=bad", "https://docs.example.org/#token=bad",
                    "https://docs.example.org/?next=https://other.example.org/"):
            with self.subTest(url=url), self.assertRaises(Rejected):
                web.direct(self.profile, nonce, "browser", dict(action="open", url=url))
        for result in ([], [(2, 1, 6, "", ("10.0.0.1", 443))], OSError("offline")):
            with patch("browser_tool.socket.getaddrinfo", return_value=result,
                       side_effect=result if isinstance(result, OSError) else None), self.assertRaises(Rejected):
                web.direct(self.profile, nonce, "browser", dict(action="open", url=self.url))
        self.visit.assert_not_called()

    def test_synthetic_dns_is_for_consistent_browser_proxies_only(self):
        url = "https://example.com/"
        def rows(*ips):
            return [(2, 1, 6, "", (ip, 443)) for ip in ips]

        a, b, c = [rows("198.18.0." + str(i)) for i in (2, 3, 4)]
        with patch("browser_tool.socket.getaddrinfo", side_effect=[a, b, c]):
            self.assertTrue(browser_tool.permitted_host(url, browser=True))
        with patch("browser_tool.socket.getaddrinfo", return_value=a):
            self.assertFalse(browser_tool.permitted_host(url))
            self.assertFalse(browser_tool.permitted_host(url, browser=True))
        for bad in ([a, b, rows("93.184.216.34")], [a, b, a], [a, b, []],
                    [a + b], [a + rows("10.1.1.2")], [a, rows("127.0.0.1")]):
            with patch("browser_tool.socket.getaddrinfo", side_effect=bad):
                self.assertFalse(browser_tool.permitted_host(url, browser=True))

    def test_direct_uses_local_reader_and_live_sender(self):
        nonce = self.save()
        self.assertEqual(browser_tool._nonce(self.profile), nonce)
        with self.assertRaises(ValueError):
            browser_tool._nonce(self.profile, "other")
        with patch(
            "http.client.HTTPConnection",
            side_effect=AssertionError("unexpected transport"),
        ):
            result = web.direct(self.profile, nonce, "browser", dict(action="sites"))
            self.assertEqual(result["sites"], [self.url])
            result = web.direct(
                self.profile, nonce, "browser", dict(action="open", url=self.url)
            )
            self.assertEqual(result, dict(visible=True))
        self.visit.assert_called_once()
        req = self.visit.call_args.args[0]
        self.assertEqual(req["name"], self.member["spaceName"])
        self.assertNotIn(nonce, str(req))
        self.assertEqual(self.pipe.call.call_args.kwargs["from"], "recipient")
        self.pipe.call.return_value = dict(principal="owner", ok=False)
        with self.assertRaises(Rejected):
            web.direct(self.profile, nonce, "browser", dict(action="read"))
        self.visit.assert_called_once()

    def test_helper_does_not_follow_rotated_grant(self):
        self.save()
        browser_tool._session_grant.cache_clear()
        self.addCleanup(browser_tool._session_grant.cache_clear)
        msg = dict(
            id=4,
            method="tools/call",
            params=dict(name="browser", arguments=dict(action="sites")),
        )
        with patch("extensions.direct_ego", side_effect=web.direct):
            self.assertFalse(
                browser_tool.respond(self.profile, msg)["result"]["isError"]
            )
            self.save()
            self.assertTrue(
                browser_tool.respond(self.profile, msg)["result"]["isError"]
            )
        self.visit.assert_not_called()

    def test_source_or_isolation_change_during_access_blocks_action(self):
        nonce = self.save()

        def changed(cmd, **kwargs):
            if cmd == "access":
                self.store.put("isolate:" + self.cid, None)
                return dict(ok=True)
            return dict(principal="owner")

        self.pipe.call.side_effect = changed
        with self.assertRaises(Rejected):
            web.direct(
                self.profile, nonce, "browser", dict(action="open", url=self.url)
            )
        self.visit.assert_not_called()

    def test_inherited_grant_is_only_for_the_original_profile(self):
        self.desktop.return_value = True
        self.member["spaceName"] = "Sample · aabbcc"
        self.pin = self.base / "installed_skills.sha256"
        self.register()
        old = self.profile
        self.profile = self.chat["verifiedProfile"] = settings.profile_name(self.cwd)
        prior = dict(web.binding(self.team, self.chat, legacy=True), nonce="a" * 64)
        self.assertTrue(web.eligible(self.team, self.chat, prior))
        self.assertFalse(web.eligible(self.team, self.chat, dict(prior, sites=[])))
        nonce = self.save(prior)
        self.assertEqual(
            web.direct(self.profile, nonce, "browser", dict(action="sites"))["sites"],
            prior["sites"],
        )
        with self.assertRaises(Rejected):
            web.direct(old, nonce, "browser", dict(action="sites"))
        self.desktop.return_value = False
        self.assertFalse(web.eligible(self.team, self.chat, prior))
        self.visit.assert_not_called()

    def test_revocation_wrong_profile_thread_or_workspace_never_claim(self):
        grant = web.grant_for(self.team, self.chat)
        nonce = self.save(grant)
        for option in (
            dict(cwd=str(self.base)),
            dict(verifiedProfile="banzi_" + "0" * 20),
            dict(uid="owner"),
            dict(thread="second"),
        ):
            current = dict(self.chat, **option)
            t = dict(self.team, chats={self.cid: current})
            self.assertFalse(web.eligible(t, current, grant))
        self.assertFalse(
            web.eligible(dict(self.team, revoked=[self.cid]), self.chat, grant)
        )
        self.assertFalse(
            web.eligible(dict(self.team, owners=[self.uid]), self.chat, grant)
        )
        self.assertFalse(
            web.eligible(
                self.team, self.chat, dict(grant, sites=["https://other.example.org/"])
            )
        )
        self.store.put(
            "isolate:" + self.cid, dict(name=self.profile, cwd=str(self.base))
        )
        with self.assertRaises(Rejected):
            web.direct(self.profile, nonce, "browser", dict(action="read"))
        self.save(grant)
        self.policy["rules"][self.origin]["landing"] = "/different"
        self.register()
        with self.assertRaises(Rejected):
            web.direct(self.profile, nonce, "browser", dict(action="read"))
        self.visit.assert_not_called()

    def test_revocation_while_busy_refuses_delivery_and_releases(self):
        nonce = self.save()

        def visit(req):
            if req.get("release"):
                self.assertEqual(req["id"], 85)
                return dict(finished=True)
            self.store.put("team", dict(self.team, revoked=[self.cid]))
            return dict(result={"text": "sample"}, claimed=True, claimedId=85)

        self.visit.side_effect = visit
        with self.assertRaises(Rejected):
            web.direct(self.profile, nonce, "browser", dict(action="read"))
        self.assertEqual(self.visit.call_count, 2)

    def test_upload_only_regular_conversation_files(self):
        photo = self.cwd / "image.png"
        photo.write_bytes(b"sample")
        nonce = self.save()
        for bad in (
            "../image.png",
            ".private/file.png",
            "AGENTS.md",
            "notes.txt:hidden",
            str(photo),
        ):
            with self.assertRaises(Rejected):
                web.direct(
                    self.profile,
                    nonce,
                    "browser",
                    dict(action="upload", ref="@1", files=[bad]),
                )
        self.visit.assert_not_called()
        web.direct(
            self.profile,
            nonce,
            "browser",
            dict(action="upload", ref="@1", files=[photo.name]),
        )
        self.assertEqual(self.visit.call_args.args[0]["args"]["files"], [str(photo)])
        # Simulate the second link even when the CI sandbox forbids creating one.
        linked = SimpleNamespace(st_mode=photo.stat().st_mode, st_size=6, st_nlink=2)
        with (
            patch.object(Path, "lstat", return_value=linked),
            self.assertRaises(Rejected),
        ):
            web.upload_files(self.cwd, [photo.name])

    def test_missing_space_never_replays_click(self):
        nonce = self.save()
        self.visit.return_value = dict(missingSpace=True, result={})
        with patch("space_guard.ensure_space") as restore:
            result = web.direct(
                self.profile, nonce, "browser", dict(action="click", ref="@1")
            )
            self.assertTrue(result["unavailable"])
            self.visit.assert_called_once()
            restore.assert_called_once()
            self.assertEqual(
                restore.call_args.kwargs["expected_name"], self.member["spaceName"]
            )

    def test_reject_user_supplied_origins_or_arbitrary_files(self):
        for url in (
            "http://portal.example.org/",
            "https://portal.example.org@other.example.org/",
            "https://portal.example.org.evil.example.org/",
            "https://127.0.0.1/",
            "https://portal.example.org:1234/",
            self.url + "%5c",
        ):
            with self.assertRaises(Rejected):
                web.validate(dict(action="open", url=url), [self.url])
        for action in (
            dict(action="open", url=self.url, profile=self.profile),
            dict(action="eval"),
            dict(action="click", ref="button"),
            dict(action="press", ref="@3", text="Alt+F4"),
        ):
            with self.assertRaises(Rejected):
                web.validate(action, [self.url])
