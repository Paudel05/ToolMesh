import asyncio
import unittest

from toolmesh.engine import (
    Recorder,
    StderrSink,
    _check_negative_inputs,
    _check_repeated_execution,
    _invalid_probe_arguments,
    execution_decision,
    summarize,
    validate_instance,
)


class _FakeResponse(dict):
    def __init__(self, *, is_error=False, content=None):
        super().__init__(content=content or [])
        self.is_error = is_error


class _FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.response_types = []

    async def send_request(self, request, _response_type):
        self.calls.append(request.params.arguments)
        self.response_types.append(_response_type)
        return self.response


class ToolExecutionSafetyTests(unittest.TestCase):
    def test_skipped_checks_prevent_a_perfect_score(self):
        summary = summarize(
            [{"status": "pass"}, {"status": "skip"}, {"status": "skip"}],
            fatal=False,
        )

        self.assertEqual(summary["score"], 33)
        self.assertEqual(summary["scored_checks"], 3)
        self.assertEqual(summary["skipped"], 2)

    def test_tool_selection_cannot_bypass_destructive_mode(self):
        destructive = {"name": "delete_all_records", "annotations": {"destructiveHint": True}}

        for mode in ("read_only", "non_destructive"):
            with self.subTest(mode=mode):
                allowed, reason = execution_decision(
                    destructive,
                    {"execute_mode": mode, "tool_selection": ["delete_all_records"]},
                )
                self.assertFalse(allowed)
                self.assertIn("destructiveHint", reason)

    def test_tool_selection_only_narrows_the_selected_execution_mode(self):
        ordinary = {"name": "parse_config", "annotations": {}}
        read_only = {"name": "lookup_customer", "annotations": {"readOnlyHint": True}}

        allowed, reason = execution_decision(
            ordinary,
            {"execute_mode": "read_only", "tool_selection": ["parse_config"]},
        )
        self.assertFalse(allowed)
        self.assertIn("readOnlyHint", reason)

        allowed, reason = execution_decision(
            read_only,
            {"execute_mode": "read_only", "tool_selection": ["another_tool"]},
        )
        self.assertFalse(allowed)
        self.assertEqual(reason, "not selected for execution")

    def test_all_mode_can_run_selected_destructive_tools(self):
        destructive = {"name": "delete_all_records", "annotations": {"destructiveHint": True}}

        self.assertEqual(
            execution_decision(
                destructive,
                {"execute_mode": "all", "tool_selection": ["delete_all_records"]},
            ),
            (True, ""),
        )

    def test_invalid_probe_arguments_violate_the_declared_property_schema(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        }

        invalid = _invalid_probe_arguments(schema, {"query": "safe"})

        self.assertIsNotNone(invalid)
        self.assertTrue(validate_instance(schema, invalid))

    def test_negative_probes_are_skipped_without_opt_in(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        }
        session = _FakeSession(_FakeResponse(is_error=True))
        recorder = Recorder(None)
        stderr = StderrSink()
        try:
            asyncio.run(_check_negative_inputs(
                session, {"name": "lookup"}, schema, {"query": "safe"}, ["query"],
                {}, recorder, stderr, executable=True,
            ))
        finally:
            stderr.close()

        self.assertEqual(session.calls, [])
        self.assertEqual([check["status"] for check in recorder.checks], ["skip", "skip", "skip"])

    def test_opted_in_negative_probes_send_only_schema_violating_calls(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        }
        session = _FakeSession(_FakeResponse(is_error=True))
        recorder = Recorder(None)
        stderr = StderrSink()
        try:
            asyncio.run(_check_negative_inputs(
                session, {"name": "lookup"}, schema, {"query": "safe"}, ["query"],
                {"negative_tests": True, "call_timeout": 1},
                recorder, stderr, executable=True,
            ))
        finally:
            stderr.close()

        self.assertEqual(len(session.calls), 3)
        self.assertEqual(session.calls[0], {})
        self.assertTrue(any("query" in call and not isinstance(call["query"], str) for call in session.calls[1:]))
        self.assertTrue(any("__toolmesh_unexpected_property__" in call for call in session.calls[1:]))
        self.assertEqual([check["status"] for check in recorder.checks], ["pass", "pass", "pass"])

    def test_repeat_probe_runs_once_and_checks_response_shape(self):
        session = _FakeSession(_FakeResponse(content=[{"type": "text", "text": "ok"}]))
        recorder = Recorder(None)
        stderr = StderrSink()
        entry = {
            "tool": "lookup",
            "status": "pass",
            "args": {"query": "safe"},
            "is_error": False,
            "content_types": ["text"],
            "has_structured": False,
        }
        try:
            asyncio.run(_check_repeated_execution(
                session, {"name": "lookup"}, entry,
                {"repeat_tests": True, "call_timeout": 1, "slow_threshold_ms": 5000},
                recorder, stderr,
            ))
        finally:
            stderr.close()

        self.assertEqual(session.calls, [{"query": "safe"}])
        self.assertEqual(recorder.checks[0]["status"], "pass")
        self.assertIn("repeat_latency_ms", entry)


if __name__ == "__main__":
    unittest.main()
