import asyncio
import unittest

from toolmesh.engine import (
    Recorder,
    StderrSink,
    _check_negative_inputs,
    _check_repeated_execution,
    _check_tool_definitions,
    _invalid_probe_arguments,
    execution_decision,
    latency_summary,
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
    def test_skipped_checks_do_not_reduce_score_and_are_reported_as_coverage(self):
        summary = summarize(
            [{"status": "pass"}, {"status": "skip"}, {"status": "skip"}],
            fatal=False,
        )

        self.assertEqual(summary["score"], 100)
        self.assertEqual(summary["scored_checks"], 1)
        self.assertEqual(summary["skipped"], 2)
        self.assertEqual(summary["checks_run"], 1)
        self.assertEqual(summary["checks_total"], 3)
        self.assertEqual(summary["coverage_percent"], 33.3)

    def test_skips_are_excluded_from_weighted_category_denominators(self):
        summary = summarize(
            [
                {"id": "INIT-001", "category": "Handshake", "status": "pass", "weight": 3},
                {"id": "INIT-002", "category": "Handshake", "status": "warn", "weight": 1},
                {"id": "INIT-003", "category": "Handshake", "status": "fail", "weight": 2},
                {"id": "INIT-004", "category": "Handshake", "status": "skip", "weight": 100},
                {"id": "RES-001", "category": "Discovery", "status": "skip", "weight": 1},
            ],
            fatal=False,
        )

        self.assertEqual(summary["score"], 58)
        self.assertEqual(summary["score_breakdown"]["available_weight"], 6)
        self.assertEqual(summary["score_breakdown"]["earned_weight"], 3.5)
        self.assertIsNone(summary["score_breakdown"]["categories"][1]["score"])

    def test_coverage_hint_names_flags_for_skipped_checks(self):
        summary = summarize(
            [
                {"id": "EXEC-001", "status": "skip", "message": "tool execution disabled for this run"},
                {"id": "VER-001", "status": "skip", "message": "Protocol version matrix disabled"},
                {"id": "ERR-003", "status": "skip", "message": "Negative-input probes are disabled by default"},
                {"id": "STAB-001", "status": "skip", "message": "Repeatability probes are disabled by default"},
            ],
            fatal=False,
        )

        self.assertIn("--execute-mode non_destructive --consent", summary["coverage_hint"])
        self.assertIn("--version-matrix", summary["coverage_hint"])
        self.assertIn("--negative-tests", summary["coverage_hint"])
        self.assertIn("--repeat-tests", summary["coverage_hint"])

    def test_scoring_uses_registry_weights_and_exposes_category_breakdown(self):
        summary = summarize(
            [
                {"id": "AUTH-001", "category": "Authentication", "status": "fail", "weight": 3},
                {"id": "STAB-001", "category": "Stability", "status": "pass", "weight": 1},
            ],
            fatal=False,
        )

        self.assertEqual(summary["score"], 25)
        self.assertEqual(summary["score_breakdown"]["available_weight"], 4)
        self.assertEqual(summary["score_breakdown"]["categories"][0]["category"], "Authentication")

    def test_recorder_attaches_registry_severity_evidence_and_weight(self):
        check = Recorder(None).add(
            "INIT-001", "Handshake", "Initialize", "pass", details={"protocol": "2025-11-25"}
        )

        self.assertEqual(check["severity"], "critical")
        self.assertEqual(check["weight"], 3)
        self.assertEqual(check["evidence"], {"protocol": "2025-11-25"})

    def test_recorder_rejects_unregistered_check_ids(self):
        with self.assertRaisesRegex(ValueError, "not registered"):
            Recorder(None).add("UNKNOWN-001", "Other", "Unknown", "pass")

    def test_tool_schema_check_warns_on_missing_or_unhelpfully_short_descriptions(self):
        recorder = Recorder(None)
        _check_tool_definitions([
            {"name": "missing_description", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "short_description", "description": "Does it", "inputSchema": {"type": "object", "properties": {}}},
        ], recorder)

        self.assertEqual([check["status"] for check in recorder.checks], ["warn", "warn"])
        self.assertIn("missing description", recorder.checks[0]["message"])
        self.assertIn("very short", recorder.checks[1]["message"])

    def test_tool_selection_cannot_bypass_destructive_mode(self):
        destructive = {"name": "delete_all_records", "annotations": {"destructiveHint": True}}

        for mode in ("read_only", "non_destructive"):
            with self.subTest(mode=mode):
                allowed, reason = execution_decision(
                    destructive,
                    {"execute_mode": mode, "tool_selection": ["delete_all_records"]},
                )
                self.assertFalse(allowed)
                self.assertIn("potentially destructive", reason)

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

    def test_unsafe_tools_need_all_mode_safe_mode_off_and_separate_consent(self):
        destructive = {"name": "delete_all_records", "annotations": {"destructiveHint": True}}

        for options in (
            {"execute_mode": "all"},
            {"execute_mode": "all", "safe_mode": False},
            {"execute_mode": "read_only", "safe_mode": False, "unsafe_tool_consent": True},
        ):
            allowed, reason = execution_decision(destructive, options)
            self.assertFalse(allowed)
            self.assertIn("explicit unsafe-tool consent", reason)

        self.assertEqual(
            execution_decision(
                destructive,
                {
                    "execute_mode": "all",
                    "safe_mode": False,
                    "unsafe_tool_consent": True,
                    "tool_selection": ["delete_all_records"],
                },
            ),
            (True, ""),
        )

    def test_destructive_looking_names_are_skipped_even_without_annotations(self):
        for name in (
            "delete_record", "remove_item", "drop_table", "send_message", "pay_invoice", "deleteRecord",
        ):
            with self.subTest(name=name):
                allowed, reason = execution_decision(
                    {"name": name, "annotations": {}},
                    {"execute_mode": "all"},
                )
                self.assertFalse(allowed)
                self.assertIn("potentially destructive", reason)

    def test_latency_summary_uses_successful_tool_calls_and_nearest_rank(self):
        summary = latency_summary([
            {"status": "pass", "latency_ms": 10},
            {"status": "warn", "latency_ms": 20},
            {"status": "pass", "latency_ms": 30},
            {"status": "pass", "latency_ms": 40},
            {"status": "fail", "latency_ms": 500},
            {"status": "skip", "latency_ms": 600},
        ])

        self.assertEqual(summary, {"count": 4, "p50_ms": 20, "p95_ms": 40})
        self.assertEqual(latency_summary([]), {"count": 0, "p50_ms": None, "p95_ms": None})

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
