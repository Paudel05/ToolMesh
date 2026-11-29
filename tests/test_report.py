import json
import unittest

from toolmesh.report import report_html, report_json


class ReportTests(unittest.TestCase):
    def test_html_report_includes_escaped_resource_and_prompt_details(self):
        run = {
            "id": "test-run",
            "status": "done",
            "result": {
                "summary": {"score": 100, "verdict": "passed", "passed": 1, "failed": 0, "warnings": 0, "skipped": 0},
                "checks": [],
                "tools": [],
                "resources": [{
                    "name": "readme",
                    "uri": "demo://readme",
                    "mimeType": "text/plain",
                    "description": "<script>alert(1)</script>",
                }],
                "prompts": [{
                    "name": "summarize",
                    "description": "Summarize a topic",
                    "arguments": [{"name": "topic", "required": True}],
                }],
                "version_matrix": [],
                "environment": {},
            },
        }

        report = report_html({"name": "Test server", "transport": "stdio"}, run, None)

        self.assertIn("<h2>Resources (1)</h2>", report)
        self.assertIn("demo://readme", report)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", report)
        self.assertIn("<h2>Prompts (1)</h2>", report)
        self.assertIn("topic*", report)
        self.assertNotIn("<script>alert(1)</script>", report)
        self.assertIn("Coverage was not recorded for this run.", report)

    def test_html_report_explains_score_and_skipped_checks(self):
        run = {
            "id": "score-run",
            "status": "done",
            "result": {
                "summary": {
                    "score": 100,
                    "passed": 1,
                    "failed": 0,
                    "warnings": 0,
                    "skipped": 1,
                    "checks_run": 1,
                    "checks_total": 2,
                    "coverage_percent": 50,
                    "coverage_hint": "Enable tools with --execute-mode non_destructive --consent.",
                    "score_formula": "(earned weight / applicable non-skipped weight) * 100; pass=1, warn=0.5, fail=0",
                    "score_breakdown": {"categories": [{
                        "category": "Discovery",
                        "score": None,
                        "earned_weight": 0,
                        "available_weight": 0,
                    }]},
                },
                "checks": [{
                    "id": "RES-001",
                    "category": "Discovery",
                    "name": "resources/list",
                    "status": "skip",
                    "message": "Capability not declared",
                    "severity": "medium",
                    "weight": 1,
                }],
                "startup_time_ms": 150,
                "latency_summary": {"count": 1, "p50_ms": 10, "p95_ms": 10},
                "environment": {},
            },
        }

        report = report_html({"name": "Test server", "transport": "stdio"}, run, None)

        self.assertIn("Coverage:</b> 50% of checks ran (1/2)", report)
        self.assertIn("Enable tools with --execute-mode non_destructive --consent.", report)
        self.assertIn("Skipped checks are excluded from the score denominator.", report)
        self.assertIn("Capability not declared", report)
        self.assertIn("Weighted score by category", report)
        self.assertIn("<td>—</td>", report)
        self.assertIn("Severity / weight", report)
        self.assertIn("Startup: 150 ms", report)

    def test_html_report_shows_regression_and_tool_surface_differences(self):
        run = {
            "id": "compare-run",
            "status": "done",
            "result": {
                "summary": {"score": 60},
                "checks": [],
                "tools": [],
                "environment": {},
            },
        }
        comparison = {
            "base_started_at": "2026-01-01T00:00:00+00:00",
            "score_before": 80,
            "score_after": 60,
            "server_version_before": "1.0",
            "server_version_after": "1.1",
            "protocol_before": "2025-11-25",
            "protocol_after": "2025-11-25",
            "regressions": [{
                "name": "Tool call", "target": "lookup", "before": "not present",
                "after": "fail", "message": "Invalid output",
            }],
            "fixes": [],
            "changed": [],
            "new_checks": [],
            "removed_checks": [],
            "tools_added": [],
            "tools_removed": [],
            "tools_changed": [{"tool": "lookup", "description_changed": True}],
            "schema_changed": [{
                "tool": "lookup", "breaking": True, "params_added": [], "params_removed": [],
                "newly_required": [], "changed_parameters": ["id"], "output_schema_changed": False,
            }],
            "latency_changes": [],
        }

        report = report_html({"name": "Test server", "transport": "stdio"}, run, comparison)

        self.assertIn("Regression comparison with previous run", report)
        self.assertIn("Invalid output", report)
        self.assertIn("description", report)
        self.assertIn("changed parameters", report)

    def test_json_export_omits_secret_values_and_raw_tool_payloads(self):
        server = {
            "id": "server-id",
            "name": "Private test server",
            "transport": "stdio",
            "sample": False,
            "command": r"C:\tools\python.exe",
            "args": ["--token", "command-secret"],
            "cwd": r"C:\private\workspace",
            "env": {"API_TOKEN": "environment-secret", "MODE": "test"},
            "headers": {"Authorization": "Bearer header-secret"},
            "url": None,
        }
        run = {
            "id": "run-id",
            "status": "done",
            "options": {"execute_mode": "all"},
            "result": {
                "options": {"tool_args": {"lookup": {"secret": "argument-secret"}}},
                "tool_executions": [{
                    "tool": "lookup",
                    "args": {"secret": "argument-secret"},
                    "output_preview": "private customer payload",
                    "server_log": "private server log",
                }],
                "checks": [{
                    "id": "EXEC-001",
                    "category": "Tool execution",
                    "name": "Tool call",
                    "status": "fail",
                    "message": "Call failed",
                    "stderr_excerpt": "private stderr excerpt",
                    "details": {
                        "arguments": {"secret": "argument-secret"},
                        "result": {"content": "private customer payload"},
                        "server_log": "private server log",
                    },
                    "evidence": {
                        "arguments": {"secret": "argument-secret"},
                        "result": {"content": "private customer payload"},
                        "server_log": "private server log",
                    },
                }],
                "stderr_tail": "private stderr",
            },
        }

        report = report_json(server, run, None)
        document = json.loads(report)
        html_report = report_html(server, run, None)

        self.assertEqual(document["toolmesh_report"], 2)
        for secret in (
            "command-secret",
            "environment-secret",
            "header-secret",
            "argument-secret",
            "private customer payload",
            "private server log",
            "private stderr",
            "private stderr excerpt",
        ):
            self.assertNotIn(secret, report)
        self.assertEqual(document["configuration_summary"]["environment_variable_names"], ["API_TOKEN", "MODE"])
        self.assertEqual(document["configuration_summary"]["http_header_names"], ["Authorization"])
        self.assertEqual(document["configuration_summary"]["command"], "python.exe")
        self.assertNotIn("args", document["server"])
        for secret in ("command-secret", "environment-secret", "header-secret", "private customer payload", "private stderr"):
            self.assertNotIn(secret, html_report)


if __name__ == "__main__":
    unittest.main()
