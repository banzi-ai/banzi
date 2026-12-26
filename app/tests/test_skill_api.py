"""Synthetic DM identities, revocation races and dispatch boundaries."""

from pathlib import Path
import copy
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import skill_api
import extensions
from native import Rejected


class TestSkillApi(TestCase):
    def setUp(self):
        self.profile = "banzi_" + "1" * 20
        mode = patch("settings.desktop", return_value=False)
        mode.start()
        self.addCleanup(mode.stop)
        guest = patch("settings.is_guest_enabled", return_value=True)
        guest.start()
        self.addCleanup(guest.stop)
        self.nonce = "a" * 64
        self.chat = dict(
            cid="a:m",
            uid="a",
            thread="one",
            member="m",
            verifiedProfile=self.profile,
            cwd="workspace",
        )
        self.data = dict(
            chats={"a:m": self.chat},
            revoked=[],
            members={"m": dict(business={"example": "approved"})},
        )
        self.grant = dict(nonce=self.nonce, cid="a:m", thread="one")
        self.team = NS(
            get=lambda: copy.deepcopy(self.data),
            s=NS(
                get=lambda k: copy.deepcopy(self.grant)
                if k == "webgrant:" + self.profile
                else None
            ),
        )
        self.pipe = Mock()
        self.pipe.call.return_value = dict(ok=True)
        self.bridge = NS(pipes={"m": self.pipe})
        self.browser = NS(
            eligible=lambda t, c, g: c
            and c["thread"] == g["thread"]
            and c["cid"] not in t["revoked"]
        )
        self.clients = NS(
            trusted=lambda slug, p: p == "approved",
            operations=lambda s: {"probe": "status"},
            invoke=Mock(return_value=dict(ok=True)),
        )
        ctx = patch("skill_api.sender_context", return_value={"from": "sender"})
        ctx.start()
        self.addCleanup(ctx.stop)

    def run_api(self, **kw):
        req = dict(skill="example", operation="probe", args={})
        req.update(kw)
        return skill_api.dispatch(
            self.team,
            self.bridge,
            self.profile,
            self.nonce,
            "skill_api",
            req,
            browser=self.browser,
            clients=self.clients,
        )

    def test_live_recheck_and_caller_cannot_pick_workspace(self):
        self.assertEqual(
            self.run_api(operation="list")["operations"], {"probe": "status"}
        )
        self.clients.invoke.assert_not_called()
        self.assertEqual(self.run_api(), {"result": {"ok": True}})
        self.assertEqual(self.clients.invoke.call_args.args[-1], Path(self.chat["cwd"]))
        self.assertEqual(self.pipe.call.call_count, 3)

    def test_mismatched_identity_or_unbound_operation(self):
        for params in (
            {"skill": "other"},
            {"operation": "shell"},
            {"args": {"url": "https://example.com"}},
            {"args": {"command": "ignored"}},
            {"workspace": "other"},
        ):
            with self.subTest(params=params), self.assertRaises(Rejected):
                self.run_api(**params)
        self.grant["nonce"] = "b" * 64
        with self.assertRaises(Rejected):
            self.run_api()
        self.grant["nonce"] = self.nonce
        self.chat["thread"] = "two"
        with self.assertRaises(Rejected):
            self.run_api()
        self.clients.invoke.assert_not_called()

    def test_revocation_while_verifying(self):
        def revoke(*a, **kw):
            self.data["revoked"].append("a:m")
            return dict(ok=True)

        self.pipe.call.side_effect = revoke
        with self.assertRaises(Rejected):
            self.run_api()
        self.clients.invoke.assert_not_called()

    def test_binding_change_suppresses_response(self):
        def unbind(*a, **kw):
            self.data["members"]["m"]["business"].clear()
            return {"example": "hidden"}

        self.clients.invoke.side_effect = unbind
        with self.assertRaises(Rejected):
            self.run_api()
        self.clients.invoke.assert_called_once()

    def test_no_replay_on_uncertain_mutation(self):
        self.clients.invoke.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_api()
        self.clients.invoke.assert_called_once()

    def test_no_disclosure_of_grant(self):
        self.clients.invoke.return_value = dict(grant=self.nonce)
        with self.assertRaises(Rejected):
            self.run_api()

    def test_first_dm_refreshes_writers_created_before_the_grant(self):
        profile = dict(name=self.profile, desktopTools={})
        self.team.visitors = {"a:m": NS(guest=True, profile=profile)}
        registration = {"banziapi": {"enabled_tools": ["skill_api"]}}
        with (
            patch.object(extensions, "_adapter") as driver,
            patch.object(extensions, "guest_servers", return_value=registration),
        ):
            extensions.sync_access(self.team, self.chat)
            driver.return_value.sync_access.assert_called_once()
            self.assertEqual(profile["desktopTools"], registration)
