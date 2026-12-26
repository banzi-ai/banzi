"""No login, CLI, remote inference, or real user data in these tests."""

import json
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import banzi_inference as engine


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
        self.output = '{"lessons":["Include a source column in reports."]}'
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
        self.enterContext(patch.object(engine, "_SLOT", threading.BoundedSemaphore()))

    def test_unknown_and_retired_purposes_never_start_a_worker(self):
        with engine._SLOT:
            self.assertIsNone(engine.infer(self.team, "route", referral()))
        for purpose in ("route", "other", None, [], 1):
            self.assertIsNone(engine.infer(self.team, purpose, referral()))
        self.make.assert_not_called()

    def test_request_and_response_are_narrow_and_redacted(self):
        request = referral()
        request.update(source="client-secret", attachments=["file-only"])
        request["messages"][0].update(
            thread="hidden-thread",
            q="Use a source. token=example-value",
            a="OK sender@example.invalid",
        )
        result = engine.infer(self.team, "referral", request)
        self.assertEqual(result, json.loads(self.api.output))
        start, send = (p for _, p in self.api.calls)
        self.assertTrue(start["isolatedDynamicTools"] and start["ephemeral"])
        self.assertEqual((start["environments"], start["dynamicTools"]), ([], []))
        self.assertEqual(
            (start["sandbox"], start["approvalPolicy"]), ("read-only", "never")
        )
        self.assertFalse(start["config"]["features.hooks"])
        self.assertNotIn("Use a source.", str(start))
        self.assertNotEqual(start["cwd"], str(Path.cwd()))
        self.assertEqual(send["threadId"], "temporary")
        self.assertEqual(send["effort"], "low")
        self.assertFalse(send["outputSchema"]["additionalProperties"])
        self.assertEqual(send["outputSchema"]["required"], ["lessons"])
        self.assertEqual(
            send["outputSchema"]["properties"],
            {"lessons": {"type": "array", "items": {"type": "string"}}},
        )
        body = json.loads(send["input"][0]["text"])
        self.assertEqual(body["messages"], [{"q": "Use a source. […]", "a": "OK […]"}])
        self.assertEqual(set(body), {"role", "practices", "messages"})
        for private in (
            "client-secret",
            "file-only",
            "hidden-thread",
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
            self.assertIsNone(engine.infer(self.team, "referral", referral()))
            self.assertEqual([method for method, _ in api.calls], ["thread/start"])

    def test_bad_output_never_bypasses_the_lessons_schema(self):
        for value in (
            {"lessons": [], "extra": "private"},
            {"lessons": "text"},
            {"lessons": None},
            {"other": "text"},
            [],
            0,
        ):
            self.assertIsNone(engine._answer(json.dumps(value)))
        for lessons in ([], ["General practice."], ["x" * 120] * 12):
            value = dict(lessons=lessons)
            self.assertEqual(engine._answer(json.dumps(value)), value)
        self.assertIsNone(engine._answer("x" * 10001))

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
            self.assertIsNone(engine.infer(self.team, "referral", referral()))
            self.assertEqual(len(api.calls), 2)

    def test_only_structured_lessons_and_no_forced_effort_for_other_models(self):
        self.team.models = {"another": ["low"]}
        self.api.output = '{"lessons":["Include a source column in reports."]}'
        result = engine.infer(self.team, "referral", referral())
        self.assertEqual(result, json.loads(self.api.output))
        self.assertNotIn("effort", self.api.calls[-1][1])
        for lessons in (["text"] * 13, ["x" * 121], ["token=secret"], ["a\nb"], [True]):
            self.assertIsNone(engine._answer(json.dumps(dict(lessons=lessons))))

    def test_invalid_payload_skips_runtime_even_before_slot_acquisition(self):
        for payload in (
            dict(referral(), role="x" * 24001),
            dict(referral(), practices=["x"] * 129),
            dict(referral(), messages=[]),
            dict(referral(), messages=[{}] * 129),
            dict(referral(), messages=[dict(q="x" * 1800, a="a" * 2400)] * 5),
            dict(referral(), messages=[dict(q="q", a=False)]),
            {},
        ):
            self.assertIsNone(engine.infer(self.team, "referral", payload))
        self.team.demo = True
        self.assertIsNone(engine.infer(self.team, "referral", referral()))
        self.team.demo = False
        self.team.mockapi = object()
        self.assertIsNone(engine.infer(self.team, "referral", referral()))
        self.make.assert_not_called()

    def test_start_failure_keeps_the_slot_available(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError):
            self.assertIsNone(engine.infer(self.team, "referral", referral()))
        self.assertFalse(self.api.calls)
        self.assertEqual(
            engine.infer(self.team, "referral", referral()), json.loads(self.api.output)
        )

    def test_busy_and_slow_workers_do_not_queue_more_work(self):
        with engine._SLOT:
            self.assertIsNone(engine.infer(self.team, "referral", referral()))
            self.assertFalse(self.api.calls)
        unblocked = threading.Event()
        process = Mock()
        process.poll.return_value = None
        process.terminate.side_effect = unblocked.set
        self.api.proc = process
        self.api.evaluate = lambda *args: unblocked.wait(1)
        before = time.monotonic()
        with patch.object(engine, "_LIMIT", 0.03):
            self.assertIsNone(engine.infer(self.team, "referral", referral()))
        self.assertLess(time.monotonic() - before, 0.5)
        process.terminate.assert_called_once()
