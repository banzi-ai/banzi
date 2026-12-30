"""Room access races using only the dispatcher's isolated store and fake transports."""

import json
from unittest import TestCase
from unittest.mock import patch

from bridge import RoomTools
from native import key
from team import group_uid
from tests import test_dispatcher2


class RoomGuard(TestCase):
    def setUp(self):
        f = self.f = test_dispatcher2.DispatcherTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.room_setup()
        source = f.group_message(room="source")
        f.pump(source, 2)
        self.source = source
        self.job, = f.d.batch(source["cid"])
        self.assertEqual(self.call("create", action="create", name="Example", ref="one")["state"], "done")
        self.query = dict(action="members", ref="one")

    def tool(self):
        return RoomTools(self.f.b, self.source, self.job)

    def call(self, tag, **request):
        return self.tool().run("room-guard-" + tag, request)

    def revoke_target(self):
        state = self.f.team.get()
        uid = group_uid("deputy", self.f.binding["version"], "oc_room")
        state["revoked"].append(uid + ":deputy")
        self.f.team.save(state)

    def test_cross_room_member_required_even_on_cached_query(self):
        f = self.f
        f.owner_id = "ou_B"

        def with_actor(path, **kw):
            value = f.group_transport(path, **kw)
            if "/members?" in path:
                value["data"]["items"].append(dict(member_id="ou_A"))
            return value

        f.transport.side_effect = with_actor
        self.assertIn("ou_B", self.call("read", **self.query)["result"]["users"])
        self.assertIn("ou_B", self.call("read", **self.query)["result"]["users"])
        f.transport.side_effect = f.group_transport
        self.assertEqual(self.call("read", **self.query)["state"], "failed")
        self.assertEqual(self.call("post", action="send", ref="one", text="Example")["state"], "failed")
        self.assertEqual(f.messages, [])

    def test_renamed_link_cannot_redirect_replayed_read(self):
        self.assertEqual(self.call("read", **self.query)["state"], "done")
        tool = self.tool()
        links = tool.s.get(tool.links)
        links["one"]["version"] = "replacement"
        tool.s.put(tool.links, links)
        self.assertEqual(self.call("read", **self.query)["state"], "failed")

    def test_revocation_during_final_rpc_redacts_result_and_cache(self):
        f = self.f

        def revoke(path, **kw):
            value = f.group_transport(path, **kw)
            if path.endswith("/members/bots"):
                f.settings("room-grants", revision=f.policy["revision"], enabled=[])
            return value

        f.transport.side_effect = revoke
        result = self.call("read", **self.query)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("result", result)
        tool = self.tool()
        record = tool.s.get("room-op:" + key(tool.space, "room-guard-read"))
        self.assertEqual(record["state"], "failed")
        self.assertNotIn("ou_helper", json.dumps(record))

    def test_revoked_target_hidden_from_cached_read_and_lists(self):
        self.assertEqual(self.call("read", **self.query)["state"], "done")
        self.revoke_target()
        self.assertEqual(self.call("read", **self.query)["state"], "failed")
        self.assertEqual(self.call("list", action="links")["result"]["items"], [])
        self.assertEqual(self.call("status", action="status", id="room-guard-read")["state"], "failed")

    def check_mailbox(self, change):
        helper = self.f.d.help
        folder = helper.directory(self.source)
        tag = "room-guard-mail"
        ask = folder / ("room-" + tag + ".json")
        out = "room-result-" + tag + ".json"
        helper.publish(folder, ask.name, self.query)
        tool = self.tool()
        run = tool.run

        def race(*args):
            response = run(*args)
            self.assertIn("ou_helper", response["result"]["bots"])
            change()
            return response

        with patch.object(helper, "_room_tool", return_value=tool), patch.object(tool, "run", side_effect=race):
            helper._room_worker(self.f.b, self.source, self.job, self.query, ask, tag, out,
                                helper._directory_stamp(ask))
        result = json.loads((folder / out).read_text("utf8"))
        self.assertEqual(result, dict(state="failed", reason="check_task_or_access"))

    def test_recheck_target_at_mailbox_write(self):
        self.check_mailbox(self.revoke_target)

    def test_recheck_task_at_mailbox_write(self):
        self.check_mailbox(lambda: self.f.team.s.put(self.job["id"], dict(self.job, status="已停止")))

    def test_recheck_app_at_mailbox_write_and_scope_logs(self):
        def rebind():
            t = self.f.team.get()
            t["apps"]["deputy"]["version"] = "other"
            self.f.team.save(t)

        self.assertTrue(self.f.settings("room-settings")["logs"])
        self.check_mailbox(rebind)
        self.assertEqual(self.f.settings("room-settings")["logs"], [])

    def test_send_replay_returns_state_only_and_never_sends_twice(self):
        request = dict(action="send", text="Example", ref="one")
        self.assertEqual(self.call("post", **request)["state"], "done")
        self.revoke_target()
        self.f.start_dispatcher()
        self.assertEqual(self.call("post", **request), dict(state="done"))
        self.assertEqual(len(self.f.messages), 1)
