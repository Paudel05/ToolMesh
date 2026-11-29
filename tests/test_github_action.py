import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from toolmesh.github_action import main, prepare_github_report


def _report_document():
    return {
        "toolmesh_report": 2,
        "server": {"name": "Action demo", "transport": "stdio"},
        "configuration_summary": {
            "command": "python.exe",
            "environment_variable_names": ["API_TOKEN"],
            "http_header_names": ["Authorization"],
            "execution_mode": "none",
            "safe_mode": True,
        },
        "run_id": "test-run",
        "status": "done",
        "result": {
            "summary": {
                "score": 72,
                "verdict": "passed_with_warnings",
                "passed": 6,
                "failed": 0,
                "warnings": 1,
                "skipped": 2,
                "checks_run": 7,
                "checks_total": 9,
                "coverage_percent": 77.8,
                "coverage_hint": "Use --version-matrix.",
            },
            "checks": [],
            "tools": [],
            "resources": [],
            "prompts": [],
            "version_matrix": [],
            "environment": {},
        },
        "comparison_with_previous": None,
    }


class GithubActionTests(unittest.TestCase):
    def test_creates_html_and_workflow_summary_from_cli_json(self):
        with tempfile.TemporaryDirectory() as temporary:
            json_path = Path(temporary) / "report.json"
            html_path = Path(temporary) / "artifacts" / "report.html"
            json_path.write_text(json.dumps(_report_document()), encoding="utf-8")

            markdown, score, verdict = prepare_github_report(json_path, html_path)

            html_report = html_path.read_text(encoding="utf-8")

        self.assertIn("72/100 - passed_with_warnings", markdown)
        self.assertIn("6 passed, 0 failed, 1 warnings, 2 skipped", markdown)
        self.assertIn("77.8% of checks ran (7/9)", markdown)
        self.assertIn("Use --version-matrix.", markdown)
        self.assertEqual((score, verdict), ("72", "passed_with_warnings"))
        self.assertIn("<!doctype html>", html_report.lower())
        self.assertIn("python.exe", html_report)
        self.assertNotIn("API_TOKEN=", html_report)

    def test_cli_writes_github_summary_and_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            json_path = Path(temporary) / "report.json"
            html_path = Path(temporary) / "report.html"
            summary_path = Path(temporary) / "summary.md"
            output_path = Path(temporary) / "outputs.txt"
            json_path.write_text(json.dumps(_report_document()), encoding="utf-8")
            with patch.dict(os.environ, {
                "GITHUB_STEP_SUMMARY": str(summary_path),
                "GITHUB_OUTPUT": str(output_path),
            }):
                result = main([
                    "--json-report", str(json_path),
                    "--html-report", str(html_path),
                ])

            self.assertEqual(result, 0)
            self.assertIn("ToolMesh: Action demo", summary_path.read_text(encoding="utf-8"))
            self.assertEqual(output_path.read_text(encoding="utf-8"), "score=72\nverdict=passed_with_warnings\n")

    def test_invalid_cli_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            json_path = Path(temporary) / "report.json"
            json_path.write_text("not JSON", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Cannot read ToolMesh JSON report"):
                prepare_github_report(json_path, Path(temporary) / "report.html")


if __name__ == "__main__":
    unittest.main()
