import contextlib
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from toolmesh import cli


def _result(*, score=75, failed=0, checks=None):
    return {
        "started_at": "2026-01-01T00:00:00+00:00",
        "duration_ms": 1250,
        "startup_time_ms": 200.0,
        "latency_summary": {"count": 1, "p50_ms": 12.0, "p95_ms": 12.0},
        "summary": {
            "score": score,
            "verdict": "issues" if failed else "passed",
            "passed": 1,
            "failed": failed,
            "warnings": 1,
            "skipped": 1,
            "checks_run": 2,
            "checks_total": 3,
            "coverage_percent": 66.7,
            "coverage_hint": "To run more checks: use --execute-mode non_destructive --consent.",
            "score_formula": "weighted",
            "score_breakdown": {"categories": []},
        },
        "checks": checks or [
            {"id": "INIT-001", "category": "Handshake", "name": "Initialize", "status": "pass"},
            {"id": "EXEC-001", "category": "Tool execution", "name": "Tool call", "status": "warn",
             "message": "Slow response", "hint": "Reduce latency"},
            {"id": "ERR-003", "category": "Error handling", "name": "Invalid arguments", "status": "skip",
             "message": "Probe not enabled"},
        ],
        "tools": [],
        "resources": [],
        "prompts": [],
        "tool_executions": [],
        "version_matrix": [],
        "environment": {"toolmesh": "0.1.0", "mcp_sdk": "2.3.0"},
        "server_info": {"name": "demo", "version": "1.0"},
        "protocol_version": "2025-11-25",
        "capabilities": {},
        "compatibility_statement": "Tested with the ToolMesh reference client.",
        "options": {"tool_args": {}},
    }


class CliTests(unittest.TestCase):
    def run_cli(self, args, result=None):
        output = io.StringIO()
        with patch("toolmesh.cli.anyio.run", return_value=result or _result()), contextlib.redirect_stdout(output):
            code = cli.main(args)
        return code, output.getvalue()

    def test_stdio_command_splits_quoted_windows_paths_without_a_shell(self):
        command = '"C:\\Program Files\\Python\\python.exe" "C:\\work dir\\server.py" --flag'

        self.assertEqual(
            cli._split_stdio_command(command),
            ["C:\\Program Files\\Python\\python.exe", "C:\\work dir\\server.py", "--flag"],
        )

    def test_all_report_formats_render_valid_output(self):
        for report_format in ("console", "json", "junit", "markdown", "html"):
            with self.subTest(report_format=report_format):
                code, output = self.run_cli(["test", "--stdio", "python server.py", "--format", report_format])
                self.assertEqual(code, 0)
                self.assertTrue(output)
                if report_format == "json":
                    self.assertEqual(json.loads(output)["toolmesh_report"], 2)
                elif report_format == "junit":
                    self.assertEqual(ET.fromstring(output).tag, "testsuite")
                elif report_format == "markdown":
                    self.assertIn("# ToolMesh report", output)
                elif report_format == "html":
                    self.assertIn("<!doctype html>", output.lower())
                else:
                    self.assertIn("Score: 75/100", output)
                    self.assertIn("Coverage: 66.7% of checks ran (2/3)", output)
                    self.assertIn("--execute-mode non_destructive --consent", output)

    def test_json_config_and_report_output_file_are_supported(self):
        with tempfile.TemporaryDirectory() as temporary:
            config_path = Path(temporary) / "server.json"
            report_path = Path(temporary) / "report.json"
            config_path.write_text(json.dumps({
                "server": {"name": "Configured demo", "transport": "stdio", "command": sys.executable},
                "options": {"call_timeout": 20},
            }), encoding="utf-8")
            run = _result()
            with patch("toolmesh.cli.anyio.run", return_value=run) as execute, contextlib.redirect_stdout(io.StringIO()):
                code = cli.main([
                    "test", "--config", str(config_path), "--format", "json", "--output", str(report_path),
                ])

            self.assertEqual(code, 0)
            self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["server"]["name"], "demo")
            self.assertEqual(execute.call_args.args[2]["call_timeout"], 20)
            self.assertEqual(execute.call_args.args[2]["execute_mode"], "none")

    def test_invalid_config_types_fail_with_a_cli_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            config_path = Path(temporary) / "server.json"
            config_path.write_text(json.dumps({
                "server": {"transport": "stdio", "command": sys.executable, "env": ["not-a-map"]},
            }), encoding="utf-8")
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                code = cli.main(["test", "--config", str(config_path), "--env", "TOKEN=value"])

        self.assertEqual(code, 2)
        self.assertIn("Server config env must map strings to strings", error.getvalue())

    def test_execution_requires_separate_consent_and_safe_mode_opt_out(self):
        with patch("toolmesh.cli.anyio.run") as execute, contextlib.redirect_stderr(io.StringIO()):
            no_consent = cli.main(["test", "--stdio", "python server.py", "--execute-mode", "all"])
            unsafe_without_consent = cli.main([
                "test", "--stdio", "python server.py", "--execute-mode", "all",
                "--consent", "--unsafe-tools",
            ])

        self.assertEqual(no_consent, 2)
        self.assertEqual(unsafe_without_consent, 2)
        execute.assert_not_called()

    def test_fail_under_and_new_baseline_regressions_return_nonzero(self):
        result = _result(score=70)
        code, _ = self.run_cli([
            "test", "--stdio", "python server.py", "--fail-under", "80",
        ], result)
        self.assertEqual(code, 1)

        baseline = _result(checks=[
            {"id": "INIT-001", "category": "Handshake", "name": "Initialize", "status": "pass"},
        ])
        current = _result(checks=[
            {"id": "INIT-001", "category": "Handshake", "name": "Initialize", "status": "pass"},
            {"id": "EXEC-001", "category": "Tool execution", "name": "Tool call", "status": "fail",
             "message": "Tool output invalid"},
        ])
        with tempfile.TemporaryDirectory() as temporary:
            baseline_path = Path(temporary) / "baseline.json"
            baseline_path.write_text(json.dumps({"result": baseline}), encoding="utf-8")
            code, output = self.run_cli([
                "test", "--stdio", "python server.py", "--baseline", str(baseline_path),
            ], current)

        self.assertEqual(code, 1)
        self.assertIn("1 regressions", output)

    def test_console_report_shows_tool_target_and_configuration_failure_detail(self):
        run = _result(
            failed=1,
            checks=[{
                "id": "EXEC-001",
                "category": "Tool execution",
                "name": "Tool call",
                "status": "fail",
                "target": "lookup_customer",
                "failure_class": "CONFIG",
                "diagnostic_category": "configuration_error",
                "message": "root cause: DEMO_API_KEY environment variable is not set",
                "hint": "Detected: DEMO_API_KEY environment variable is not set.",
            }],
        )

        code, output = self.run_cli(
            ["test", "--stdio", "python server.py", "--format", "console"],
            run,
        )

        self.assertEqual(code, 1)
        self.assertIn("Tool call (lookup_customer) [configuration_error]", output)
        self.assertIn("DEMO_API_KEY environment variable is not set", output)

    def test_server_info_name_is_used_unless_cli_name_is_explicit(self):
        _, automatic = self.run_cli(["test", "--stdio", "python server.py"])
        _, explicit = self.run_cli(["test", "--stdio", "python server.py", "--name", "Friendly name"])

        self.assertIn("ToolMesh - demo", automatic)
        self.assertIn("ToolMesh - Friendly name", explicit)

    def test_serve_subcommand_reuses_existing_launcher(self):
        with patch("run_toolmesh.main") as serve, contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["serve", "--port", "9000", "--no-browser"])

        self.assertEqual(code, 0)
        serve.assert_called_once_with(["--port", "9000", "--no-browser"])


if __name__ == "__main__":
    unittest.main()
