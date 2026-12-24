"""No login, CLI, remote inference, or real user data in these tests."""

import json
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import banzi_inference as engine


def question():
    return dict(
        text="Please compare this week too",
        current=3,
        dialogs=[
            dict(
                index=3,
                title="Report",
                recent=["yesterday", "calculate totals"],
                busy=True,
            ),
            dict(index=7, title="Planning", recent=[], busy=False),
        ],
    )


def referral():
    return dict(
        role="Editor",
        practices=["Proofread"],
        messages=[
            dict(q="Always cite the source", a="I included the source in the report.")
        ],
    )


class MockTransport(engine._Transient):
    def __init__(self):
        super().__init__(Path.cwd())
        self.calls = []
        self.receipt = dict(
            isolatedDynamicTools=True,
            instructionSources=[],
            approvalPolicy="never",
            model="test",
            sandbox=dict(type="readOnly", networkAccess=False),
            thread=dict(id="temporary", ephemeral=True, turns=[]),
        )
        self.output = '{"action":"continue","index":7}'
        self.status = "completed"
        self.reply_turn = "different"
        self.reply_thread = "temporary"

    def start(self):
        self.proc = Mock()

    def close(self):
        self.proc = None

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "thread/start":
            return self.receipt
        assert method == "turn/start"
        # The response and notices can arrive in either order. Also simulate interleaving.
        for phase, text in [("final_answer", self.output), ("commentary", "Not JSON")]:
            self._notice(
                self.proc,
                dict(
                    method="item/completed",
                    params=dict(
                        threadId=self.reply_thread,
                        turnId=self.reply_turn,
                        item=dict(type="agentMessage", phase=phase, text=text),
                    ),
                ),
            )
        self._notice(
            self.proc,
            dict(
                method="turn/completed",
                params=dict(
                    threadId="temporary",
                    turn=dict(id="turn", status=self.status),
                ),
            ),
        )
        return dict(turn=dict(id="turn"))


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.team = SimpleNamespace(root=Path.cwd(), models={"test": ["high", "low"]})
        self.api = MockTransport()
        self.api.reply_turn = "turn"
        # A mock connection is mandatory even if the test accidentally passes production data.
        self.make = self.enterContext(
            patch.object(engine, "_Transient", return_value=self.api)
        )
        self.enterContext(
            patch.object(
                engine,
                "_SLOTS",
                {
                    "route": threading.BoundedSemaphore(),
                    "referral": threading.BoundedSemaphore(),
                },
            )
        )

    def test_request_and_response_are_narrow_and_tied_to_candidate(self):
        request = question()
        request.update(source="client-secret", attachments=["file-only"])
        request["dialogs"][0].update(
            thread="hidden-thread",
            recent=["not recent", "token=example-value", "sender@example.invalid"],
        )
        result = engine.infer(self.team, "route", request)
        self.assertEqual(result, dict(action="continue", index=7))
        start, send = (p for _, p in self.api.calls)
        self.assertTrue(start["isolatedDynamicTools"] and start["ephemeral"])
        self.assertEqual((start["environments"], start["dynamicTools"]), ([], []))
        self.assertEqual(
            (start["sandbox"], start["approvalPolicy"]), ("read-only", "never")
        )
        self.assertFalse(start["config"]["features.hooks"])
        self.assertNotIn("Report", str(start))
        self.assertNotEqual(start["cwd"], str(Path.cwd()))
        self.assertEqual(send["threadId"], "temporary")
        self.assertEqual(send["effort"], "low")
        self.assertFalse(send["outputSchema"]["additionalProperties"])
        self.assertEqual(send["outputSchema"]["properties"]["index"]["enum"], [0, 3, 7])
        for private in (
            "client-secret",
            "file-only",
            "hidden-thread",
            "not recent",
            "example-value",
            "sender@example.invalid",
        ):
            self.assertNotIn(private, str(send))

    def test_no_private_data_on_unsupported_or_unsafe_session(self):
        for edit in (
            {"isolatedDynamicTools": False},
            {"approvalPolicy": "on-request"},
            {"sandbox": {"type": "readOnly", "networkAccess": True}},
            {"thread": {"ephemeral": False, "id": "tmp"}},
            {"instructionSources": ["project"]},
        ):
            api = MockTransport()
            api.receipt.update(edit)
            self.make.return_value = api
            self.assertIsNone(engine.infer(self.team, "route", question()))
            self.assertEqual([method for method, _ in api.calls], ["thread/start"])

    def test_bad_output_never_selects_another_user_or_invents_a_destination(self):
        body, _ = engine._request("route", question())
        for value in (
            {"action": "continue", "index": 8},
            {"action": "ask", "index": 3},
            {"action": "continue", "index": 7, "other": True},
            {"action": "new", "index": False},
            {"action": "stop", "index": 0},
        ):
            self.assertIsNone(engine._answer("route", body, json.dumps(value)))
        for action in ("new", "ask"):
            value = dict(action=action, index=0)
            self.assertEqual(engine._answer("route", body, json.dumps(value)), value)

    def test_no_replay_on_failed_mismatched_or_invalid_results(self):
        for key, value in [
            ("status", "interrupted"),
            ("reply_thread", "another"),
            ("reply_turn", "wrong"),
            ("output", "not structured"),
        ]:
            api = MockTransport()
            api.reply_turn = "turn"
            setattr(api, key, value)
            self.make.return_value = api
            self.assertIsNone(engine.infer(self.team, "route", question()))
            self.assertEqual(len(api.calls), 2)

    def test_only_structured_lessons_and_no_forced_effort_for_other_models(self):
        self.team.models = {"another": ["low"]}
        self.api.output = '{"lessons":["Include a source column in reports."]}'
        result = engine.infer(self.team, "referral", referral())
        self.assertEqual(result, json.loads(self.api.output))
        self.assertNotIn("effort", self.api.calls[-1][1])
        for lessons in (["text"] * 13, ["x" * 121], ["token=secret"], ["a\nb"], [True]):
            self.assertIsNone(
                engine._answer("referral", "", json.dumps(dict(lessons=lessons)))
            )

    def test_invalid_payload_skips_runtime_even_before_slot_acquisition(self):
        for payload in (
            dict(question(), text="x" * 1201),
            dict(question(), current=99),
            dict(question(), dialogs=question()["dialogs"] * 2),
            {},
        ):
            self.assertIsNone(engine.infer(self.team, "route", payload))
        self.assertIsNone(engine.infer(self.team, "other", question()))
        self.team.demo = True
        self.assertIsNone(engine.infer(self.team, "route", question()))
        self.team.demo = False
        self.team.mockapi = object()
        self.assertIsNone(engine.infer(self.team, "referral", referral()))
        self.make.assert_not_called()

    def test_busy_and_slow_workers_do_not_queue_more_work(self):
        with engine._SLOTS["route"]:
            self.assertIsNone(engine.infer(self.team, "route", question()))
            self.assertFalse(self.api.calls)
        unblocked = threading.Event()
        process = Mock()
        process.poll.return_value = None
        process.terminate.side_effect = unblocked.set
        self.api.proc = process
        self.api.evaluate = lambda *args: unblocked.wait(1)
        before = time.monotonic()
        with patch.dict(engine._LIMIT, route=0.03):
            self.assertIsNone(engine.infer(self.team, "route", question()))
        self.assertLess(time.monotonic() - before, 0.5)
        process.terminate.assert_called_once()
