"""GitHub Actions report generation helpers."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .report import report_html


def prepare_github_report(json_path: Path, html_path: Path) -> tuple[str, str, str]:
    """Create the HTML report and Markdown summary from a CLI JSON report."""
    try:
        document = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read ToolMesh JSON report {json_path}: {error}") from error
    if not isinstance(document, dict):
        raise ValueError("ToolMesh JSON report must contain an object")

    result = document.get("result")
    server = document.get("server")
    configuration = document.get("configuration_summary") or {}
    summary = result.get("summary") if isinstance(result, dict) else None
    if (
        not isinstance(result, dict)
        or not isinstance(result.get("checks"), list)
        or not isinstance(server, dict)
        or not isinstance(summary, dict)
    ):
        raise ValueError("ToolMesh JSON report is missing server, result, or summary data")

    safe_server = dict(server)
    if configuration.get("command"):
        safe_server["command"] = configuration["command"]
    if configuration.get("endpoint_host"):
        safe_server["url"] = f"//{configuration['endpoint_host']}"
    safe_server["env"] = {
        key: "" for key in configuration.get("environment_variable_names", [])
    }
    safe_server["headers"] = {
        key: "" for key in configuration.get("http_header_names", [])
    }
    argument_count = configuration.get("stdio_argument_count")
    if isinstance(argument_count, int) and argument_count >= 0:
        safe_server["args"] = [""] * argument_count

    options = {
        "execute_mode": configuration.get("execution_mode"),
        "safe_mode": configuration.get("safe_mode", True),
        "unsafe_tool_consent": configuration.get("unsafe_tool_consent", False),
        "tool_selection": configuration.get("selected_tools"),
        "negative_tests": configuration.get("negative_input_probes", False),
        "repeat_tests": configuration.get("repeatability_probes", False),
        "version_matrix": configuration.get("protocol_version_matrix"),
        "init_timeout": configuration.get("startup_timeout_seconds"),
        "call_timeout": configuration.get("call_timeout_seconds"),
    }
    run = {
        "id": document.get("run_id", "github-action"),
        "status": document.get("status", "done"),
        "options": options,
        "result": result,
    }
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(
        report_html(safe_server, run, document.get("comparison_with_previous")),
        encoding="utf-8",
    )

    name = str(server.get("name") or "MCP server").replace("`", "\\`").replace("\r", " ").replace("\n", " ")
    checks = (
        f"{summary.get('passed', 0)} passed, {summary.get('failed', 0)} failed, "
        f"{summary.get('warnings', 0)} warnings, {summary.get('skipped', 0)} skipped"
    )
    coverage = ""
    if "coverage_percent" in summary:
        coverage = (
            f"**Coverage:** {summary['coverage_percent']}% of checks ran "
            f"({summary.get('checks_run', 0)}/{summary.get('checks_total', 0)})\n\n"
            f"{summary.get('coverage_hint', '')}\n\n"
        )
    markdown = (
        f"## ToolMesh: {name}\n\n"
        f"**Score:** {summary.get('score', 'unknown')}/100 - "
        f"{summary.get('verdict', 'unknown')}\n\n"
        f"**Checks:** {checks}\n\n"
        f"{coverage}"
        f"HTML report: `{html_path.name}` (uploaded as a workflow artifact).\n"
    )
    return markdown, str(summary.get("score", "")), str(summary.get("verdict", ""))


def main(argv: list[str] | None = None) -> int:
    """Generate an HTML artifact and GitHub workflow summary from a CLI report."""
    parser = argparse.ArgumentParser(description="Prepare ToolMesh GitHub Action outputs")
    parser.add_argument("--json-report", type=Path, required=True)
    parser.add_argument("--html-report", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        markdown, score, verdict = prepare_github_report(args.json_report, args.html_report)
    except (OSError, ValueError) as error:
        print(f"toolmesh-action: {error}", file=sys.stderr)
        return 2

    try:
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_path:
            with Path(summary_path).open("a", encoding="utf-8") as summary_file:
                summary_file.write(markdown + "\n")
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with Path(output_path).open("a", encoding="utf-8") as output_file:
                output_file.write(f"score={score}\nverdict={verdict}\n")
    except OSError as error:
        print(f"toolmesh-action: cannot write GitHub outputs: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
