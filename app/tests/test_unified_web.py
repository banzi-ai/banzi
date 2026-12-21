"""Exercise both local web modes with synthetic state and in-memory requests."""

import io
import settings
import json
from email.message import Message
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from native import Rejected
from site_app import App, Handler, MANAGEMENT, main


def make_app(desktop):
    # Deliberately give both modes old credentials. The standalone server
    # must never honor the management credential, even if a key is present.
    state = {"token:owner": "old-owner", "token:management": "old-manager"}
    member = dict(
        id="deputy",
        name="Test",
        role="Deputy",
        kind="牛",
        avatar="01",
        model="test",
        effort="medium",
        duty="Team",
        ready=True,
        business={},
        environment="Existing profile",
    )
    team = SimpleNamespace(
        s=SimpleNamespace(get=state.get, put=Mock()),
        avatars=[],
        model_options=lambda: {"test": ["medium"]},
        available_skills=lambda: {},
        member=lambda t, mid: t["members"][mid],
        get=lambda: dict(
            members={"deputy": member},
            chats={"owner:deputy": {"cwd": "fixture"}},
            apps={},
        ),
    )
    with (
        patch("settings.desktop", return_value=desktop),
        patch("site_app.Bridge") as bridge,
        patch("site_app.Dispatcher") as dispatcher,
    ):
        bridge.return_value.info.return_value = dict(
            state="pending", bound=False, qr="dummy image", pending="proof"
        )
        dispatcher.return_value.accept.return_value = "queued"
        return App(team, 19191)


class WebModes(TestCase):
    def test_only_installed_owner_controls_update_preference(self):
        app = make_app(False)
        self.assertNotIn("autoUpdate", app.handle("owner", "members", {}))
        with self.assertRaises(Rejected):
            app.handle("owner", "auto-update", {"enabled": False})
        pref = app.update_preference = Mock(locked=False)
        pref.info.return_value = dict(enabled=True, locked=False)
        pref.set.return_value = dict(enabled=False, locked=False)
        self.assertTrue(app.handle("owner", "members", {})["autoUpdate"]["enabled"])
        for role, body in [(None, {"enabled": False}), ("owner", {"enabled": 1}),
                           ("owner", {"enabled": "false"}), ("owner", {}),
                           ("owner", {"enabled": True, "url": "x"})]:
            with self.assertRaises(Rejected):
                app.handle(role, "auto-update", body)
        self.assertFalse(app.handle("owner", "auto-update", {"enabled": False})["autoUpdate"]["enabled"])
        pref.set.assert_called_once_with(False)
        for desktop, demo in ((True, False), (False, True)):
            app = make_app(desktop)
            app.demo = demo
            app.update_preference = pref
            with self.assertRaises(Rejected):
                app.handle("owner", "auto-update", {"enabled": True})
        pref.set.assert_called_once()

    def test_page_parameters_and_legacy_history(self):
        app = make_app(False)
        app.d.history.return_value = ["legacy"]
        for size in (False, 0, 101, "40"):
            with self.assertRaises(Rejected):
                app.handle("owner","history",dict(mid="deputy",pageSize=size))
        for invalid in ({"known": []}, {"before": "x"*513}, {"known":"r","before":"b"}):
            with self.assertRaises(Rejected):
                app.handle("owner", "history", dict(mid="deputy",pageSize=40, **invalid))
        legacy = app.handle("owner","history",dict(mid="deputy"))
        self.assertEqual(legacy,dict(items=["legacy"]))
        app.d.history_page.return_value = dict(unchanged=True,revision="rev")
        result = app.handle("owner","history",dict(mid="deputy",pageSize=40,known="rev"))
        self.assertTrue(result["unchanged"])
        app.d.history_page.assert_called_once_with({"cwd":"fixture"},owner_view=False,page_size=40,before="",known="rev")

    def test_avatar_routes_for_old_and_new_tabs(self):
        desktop, standalone = make_app(True), make_app(False)
        catalog = json.loads((settings.BASE / "avatars.json").read_text("utf8"))
        desktop.t.avatars = standalone.t.avatars = catalog
        by_number = {a["no"]: a for a in catalog}

        def get(app, path):
            request = Handler.__new__(Handler)
            request.server = SimpleNamespace(app=app, server_port=app.port)
            request.path = "/avatars/" + path
            request.headers = Message()
            request.headers["Host"] = "127.0.0.1:" + str(app.port)
            request.reply = Mock()
            request.handle_call(False)
            return request.reply

        colors = {
            "牛": "bay black blue detective gold milk pink".split(),
            "马": "bay black blue gold milk pink".split(),
        }
        self.assertEqual(len(settings.DESKTOP_AVATARS), 64)
        for old_id, number in settings.DESKTOP_AVATARS.items():
            asset = by_number[number]
            kind = asset["kind"]
            prefix = "ox" if kind == "牛" else "horse"
            index = int(old_id)
            if index <= 51:
                suffix = "n" + old_id
            else:
                suffix = colors[kind][index - (52 if kind == "牛" else 59)]
            alias = f"{prefix}-{suffix}.png"
            expected = settings.BASE / asset["file"]
            with self.subTest(alias=alias):
                for app in (desktop, standalone):
                    get(app, number + ".png").assert_called_once_with(
                        200, expected, "image/png"
                    )
                get(desktop, alias).assert_called_once_with(200, expected, "image/png")
                with self.assertRaises(Rejected):
                    get(standalone, alias)
        for bad in (
            "ox-n01.png",
            "horse-n52.png",
            "horse-detective.png",
            "ox-gold.jpg",
            "ox-gold.png;extra",
            "../settings.py",
            "%2e%2e/settings.py",
            "../avatars/01.png",
        ):
            for app in (desktop, standalone):
                with (
                    self.subTest(path=bad, desktop=app.desktop),
                    self.assertRaises(Rejected),
                ):
                    get(app, bad)
        desktop.t.avatars = []
        with self.assertRaises(Rejected):
            get(desktop, "ox-gold.png")

    def test_original_desktop_login_and_owner_history_boundary(self):
        app = make_app(True)
        app.t.s.put.assert_not_called()
        self.assertEqual(app.role("old-owner"), "owner")
        self.assertEqual(app.role("old-manager"), "management")
        self.assertTrue(app.handle(None, "check", {})["desktop"])
        self.assertEqual(app.handle(None, "check", {})["version"], settings.VERSION)
        app.t.get()["members"]["deputy"]["business"][MANAGEMENT[0]] = "test binding"
        owner = app.handle("owner", "members", {})["rows"][0]
        self.assertEqual(owner["permissions"], "Existing profile")
        self.assertEqual(owner["business"], [MANAGEMENT[0]])
        self.assertFalse(owner["management"])
        self.assertEqual(owner["feishu"]["pending"], "proof")
        managed = app.handle("management", "members", {})["rows"][0]
        self.assertEqual(set(managed["feishu"]), {"state", "bound"})
        for action in (
            "post",
            "hire",
            "history",
            "conversations",
            "view-name",
            "bind",
            "disconnect",
        ):
            with self.subTest(action=action), self.assertRaises(Rejected):
                app.handle("management", action, {"mid": "deputy"})
        with self.assertRaises(Rejected):
            app.handle("owner", "maintain", {"cmd": "list"})
        app.d.accept.assert_not_called()

    def test_unlinked_owner_can_chat_in_both_modes(self):
        req = dict(mid="deputy", text="test", files=[], id="request")
        app = make_app(True)
        self.assertEqual(app.handle("owner", "post", req), {"status": "queued"})
        app.d.accept.assert_called_once()
        with self.assertRaises(Rejected):
            app.handle("owner", "post", dict(req, conversation="somebody-else"))
        app.d.accept.assert_called_once()
        other = make_app(False)
        self.assertIsNone(other.role("old-manager"))
        self.assertEqual(other.handle("owner", "post", req), {"status": "queued"})
        other.d.accept.assert_called_once()
        for role, action in (
            (None, "post"),
            ("management", "post"),
            ("management", "members"),
            ("management", "maintain"),
        ):
            with self.subTest(action=action), self.assertRaises(Rejected):
                other.handle(role, action, dict(req, desktop=True))
        other.d.accept.assert_called_once()

    def test_standalone_entry_point_will_not_open_a_desktop_workspace(self):
        with (
            patch("settings.desktop", return_value=False),
            patch("site_app.Team") as team,
        ):
            with self.assertRaises(Rejected):
                main()
            team.assert_not_called()

    def scoped(self, app, action, *, grants=("bound",), extra=None, length=None):
        request = Handler.__new__(Handler)
        request.server = SimpleNamespace(app=app, server_port=app.port)
        request.path = "/api/scoped-" + action
        request.headers = Message()
        host = "127.0.0.1:" + str(app.port)
        body = json.dumps(
            dict(profile="profile", op="op", args={}, **(extra or {}))
        ).encode()
        request.headers["Host"] = host
        request.headers["Origin"] = "http://" + host
        request.headers["Content-Type"] = "application/json"
        request.headers["Content-Length"] = str(length or len(body))
        for grant in grants:
            request.headers["X-Read-Grant"] = grant
        request.rfile = io.BytesIO(body)
        request.reply = Mock()
        request.handle_call(True)
        request.reply.assert_called_once_with(200, {"ok": True})

    def test_scoped_routes_reject_untrusted_context_before_dispatch(self):
        desktop, standalone = make_app(True), make_app(False)
        for action in ("read", "browser"):
            with (
                self.subTest(action=action),
                patch("extensions.serve_" + action, return_value={"ok": True}) as serve,
            ):
                for app, args in (
                    (standalone, {}),
                    (desktop, {"grants": ()}),
                    (desktop, {"grants": ("first", "second")}),
                    (desktop, {"extra": {"sender": "wrong"}}),
                    (desktop, {"length": 128 * 1024 + 1}),
                ):
                    with self.assertRaises(Rejected):
                        self.scoped(app, action, **args)
                serve.assert_not_called()
                self.scoped(desktop, action)
                serve.assert_called_once_with(
                    desktop.t, desktop.f, "profile", "bound", "op", {}
                )
                serve.side_effect = RuntimeError("private detail")
                with self.assertRaises(Rejected) as rejected:
                    self.scoped(desktop, action)
                self.assertNotIn("private detail", str(rejected.exception))
