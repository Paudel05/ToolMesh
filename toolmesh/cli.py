"""Command-line interface for running ToolMesh locally and in CI."""

from __future__ import annotations

import argparse
import json
import math
import shlex
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import anyio

from .compare import compare
from .engine import DEFAULT_OPTIONS, run_suite
from .report import report_html, report_json


def _score_arg(value: str) -> float:
    score = float(value)
    if not math.isfinite(score) or not 0 <= score <= 100:
        raise argparse.ArgumentTypeError("must be between 0 and 100")
    return score


def _timeout_arg(value: str) -> float:
    timeout = float(value)
    if not math.isfinite(timeout) or not 1 <= timeout <= 300:
        raise argparse.ArgumentTypeError("must be between 1 and 300 seconds")
    return timeout


def _split_stdio_command(command: str) -> list[str]:
    """Split a shell-style command without invoking a shell or losing Windows backslashes."""
    parts = shlex.split(command, posix=False)
    return [
        part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"') else part
        for part in parts
    ]


def _parse_env(values: list[str]) -> dict[str, str]:
    environment = {}
    for entry in values:
        key, separator, value = entry.partition("=")
        if not separator or not key or "\x00" in key or "\x00" in value:
            raise ValueError(f"Invalid --env value {entry!r}; expected KEY=VALUE")
        environment[key] = value
    return environment


def _validate_server(server: dict) -> None:
    transport = server.get("transport")
    if transport not in ("stdio", "http", "sse"):
        raise ValueError("Server config transport must be stdio, http, or sse")
    if "name" in server and not isinstance(server["name"], str):
        raise ValueError("Server config name must be a string")
    for key in ("env", "headers"):
        values = server.get(key, {})
        if not isinstance(values, dict) or not all(
            isinstance(name, str) and isinstance(value, str) for name, value in values.items()
        ):
            raise ValueError(f"Server config {key} must map strings to strings")
    if "args" in server and (
        not isinstance(server["args"], list) or not all(isinstance(value, str) for value in server["args"])
    ):
        raise ValueError("Server config args must be a list of strings")
    if "command" in server and not isinstance(server["command"], str):
        raise ValueError("Server config command must be a string")
    if "cwd" in server and server["cwd"] is not None and not isinstance(server["cwd"], str):
        raise ValueError("Server config cwd must be a string")
    if "url" in server and server["url"] is not None and not isinstance(server["url"], str):
        raise ValueError("Server config url must be a string")


def _load_config(path: Path) -> tuple[dict, dict]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read JSON config {path}: {error}") from error
    if not isinstance(document, dict):
        raise ValueError("Config file must contain a JSON object")
    server = document.get("server")
    if server is None:
        server = {key: value for key, value in document.items() if key != "options"}
    options = document.get("options", {})
    if not isinstance(server, dict):
        raise ValueError("Config 'server' must be a JSON object")
    if not isinstance(options, dict):
        raise ValueError("Config 'options' must be a JSON object")
    return server, options


def _validate_options(options: dict, consent: bool) -> None:
    mode = options["execute_mode"]
    if mode not in ("none", "read_only", "non_destructive", "all"):
        raise ValueError(f"Invalid execute_mode {mode!r}")
    for key in ("safe_mode", "unsafe_tool_consent", "negative_tests", "repeat_tests", "unsafe_probe_consent"):
        if not isinstance(options[key], bool):
            raise ValueError(f"Config option {key} must be a boolean")
    if mode != "none" and not consent:
        raise ValueError("Tool execution requires --consent; use --execute-mode none for discovery only.")
    if not options["safe_mode"]:
        if mode != "all" or not options["unsafe_tool_consent"]:
            raise ValueError(
                "Unsafe tools require --execute-mode all, --unsafe-tools, and --unsafe-tool-consent."
            )
    elif options["unsafe_tool_consent"]:
        raise ValueError("--unsafe-tool-consent requires --unsafe-tools.")
    if not isinstance(options.get("version_matrix"), bool):
        raise ValueError("Config option version_matrix must be a boolean")
    tool_args = options.get("tool_args")
    if not isinstance(tool_args, dict) or not all(isinstance(value, dict) for value in tool_args.values()):
        raise ValueError("Config option tool_args must map tool names to argument objects")
    selection = options.get("tool_selection")
    if selection is not None and (
        not isinstance(selection, list)
        or not all(isinstance(name, str) and name for name in selection)
        or len(selection) != len(set(selection))
    ):
        raise ValueError("Config option tool_selection must be a list of unique tool names")
    for key in ("connect_timeout", "init_timeout", "call_timeout"):
        try:
            timeout = float(options[key])
        except (TypeError, ValueError) as error:
            raise ValueError(f"Config option {key} must be a number from 1 to 300") from error
        if not math.isfinite(timeout) or not 1 <= timeout <= 300:
            raise ValueError(f"Config option {key} must be a number from 1 to 300")
        options[key] = timeout
    for key in ("negative_tests", "repeat_tests"):
        if options[key] and (
            mode != "all"
            or not options.get("tool_selection")
            or not options["unsafe_probe_consent"]
        ):
            raise ValueError(
                "Advanced probes require --execute-mode all, --tool, and --unsafe-probe-consent."
            )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toolmesh", description="MCP compatibility and regression testing")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="start the local ToolMesh dashboard")
    serve.add_argument("--port", type=int, default=8420)
    serve.add_argument("--no-browser", action="store_true", help="do not open a browser window")

    test = subparsers.add_parser("test", help="test one MCP server")
    target = test.add_mutually_exclusive_group(required=True)
    target.add_argument("--stdio", help='stdio command, e.g. "python server.py"')
    target.add_argument("--url", help="MCP HTTP or SSE endpoint URL")
    target.add_argument("--config", type=Path, help="JSON file containing server and optional run options")
    test.add_argument("--transport", choices=("http", "sse"), default="http")
    test.add_argument("--name", help="server name in the report")
    test.add_argument("--cwd", help="stdio server working directory")
    test.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="server environment variable")
    test.add_argument("--execute-mode", choices=("none", "read_only", "non_destructive", "all"))
    test.add_argument("--consent", action="store_true", help="allow selected tools to execute")
    test.add_argument("--unsafe-tools", action="store_false", dest="safe_mode",
                      help="turn off safe mode (requires separate unsafe-tool consent)")
    test.set_defaults(safe_mode=True)
    test.add_argument("--unsafe-tool-consent", action="store_true")
    test.add_argument("--tool", action="append", dest="tool_selection", metavar="NAME",
                      help="limit tool execution or advanced probes to this exact name (repeatable)")
    test.add_argument("--negative-tests", action="store_true")
    test.add_argument("--repeat-tests", action="store_true")
    test.add_argument("--unsafe-probe-consent", action="store_true")
    test.add_argument("--version-matrix", action=argparse.BooleanOptionalAction, default=None)
    test.add_argument("--connect-timeout", type=_timeout_arg)
    test.add_argument("--init-timeout", type=_timeout_arg)
    test.add_argument("--call-timeout", type=_timeout_arg)
    test.add_argument("--format", choices=("console", "json", "junit", "markdown", "html"), default="console")
    test.add_argument("--output", type=Path, help="write the selected report format to this file")
    test.add_argument("--fail-under", type=_score_arg, help="exit non-zero when the score is below this value")
    test.add_argument("--baseline", type=Path, help="previous ToolMesh JSON report; exit non-zero on regressions")
    return parser


def _console_report(server: dict, result: dict, comparison: dict | None) -> str:
    summary = result["summary"]
    lines = [
        f"ToolMesh - {server.get('name') or 'MCP server'}",
        f"Score: {summary['score']}/100 - {summary['verdict']}",
        (f"{summary['passed']} passed, {summary['failed']} failed, "
         f"{summary['warnings']} warnings, {summary['skipped']} skipped"),
        f"Coverage: {summary['coverage_percent']}% of checks ran "
        f"({summary['checks_run']}/{summary['checks_total']})",
    ]
    if summary.get("coverage_hint"):
        lines.append(f"Coverage hint: {summary['coverage_hint']}")
    if result.get("startup_time_ms") is not None:
        lines.append(f"Startup: {result['startup_time_ms']:.1f} ms")
    latency = result.get("latency_summary") or {}
    if latency.get("count"):
        lines.append(f"Tool latency p50/p95: {latency['p50_ms']}/{latency['p95_ms']} ms")
    for check in result.get("checks", []):
        if check["status"] in ("fail", "warn"):
            target = f" ({check['target']})" if check.get("target") else ""
            category = check.get("diagnostic_category") or check.get("failure_class")
            failure_type = f" [{category}]" if category else ""
            lines.append(
                f"{check['status'].upper()} {check['id']} {check['name']}{target}{failure_type}: "
                f"{check.get('message', '')}"
            )
            if check.get("hint"):
                lines.append(f"  How to fix: {check['hint']}")
    if comparison:
        lines.append(
            f"Baseline: {len(comparison['regressions'])} regressions; "
            f"score {comparison.get('score_before')} -> {comparison.get('score_after')}"
        )
    return "\n".join(lines)


def _markdown_report(server: dict, result: dict, comparison: dict | None) -> str:
    summary = result["summary"]
    lines = [
        f"# ToolMesh report: {server.get('name') or 'MCP server'}",
        "",
        f"**Score:** {summary['score']}/100 · {summary['verdict']}",
        "",
        (f"**Checks:** {summary['passed']} passed, {summary['failed']} failed, "
         f"{summary['warnings']} warnings, {summary['skipped']} skipped"),
        "",
         f"**Coverage:** {summary['coverage_percent']}% of checks ran "
         f"({summary['checks_run']}/{summary['checks_total']})",
         "",
         f"**Coverage hint:** {summary.get('coverage_hint') or 'All checks ran.'}",
         "",
        "## Checks",
        "",
    ]
    for check in result.get("checks", []):
        lines.append(
            f"- **{check['status'].upper()}** `{check['id']}` {check['name']}: {check.get('message', '')}"
        )
        if check.get("hint"):
            lines.append(f"  - How to fix: {check['hint']}")
    if comparison:
        lines.extend(["", "## Baseline comparison", ""])
        if comparison["regressions"]:
            lines.extend(
                f"- **Regression:** {item['name']} {item.get('target') or ''} "
                f"{item['before']} → {item['after']}: {item.get('message') or ''}"
                for item in comparison["regressions"]
            )
        else:
            lines.append("No regressions detected.")
    return "\n".join(lines) + "\n"


def _junit_report(result: dict) -> str:
    checks = result.get("checks", [])
    failures = sum(check["status"] == "fail" for check in checks)
    skipped = sum(check["status"] == "skip" for check in checks)
    suite = ET.Element("testsuite", {
        "name": "ToolMesh MCP compatibility",
        "tests": str(len(checks)),
        "failures": str(failures),
        "skipped": str(skipped),
        "time": f"{result.get('duration_ms', 0) / 1000:.3f}",
    })
    for check in checks:
        name = f"{check['id']}: {check['name']}"
        if check.get("target"):
            name += f" ({check['target']})"
        case = ET.SubElement(suite, "testcase", {
            "classname": check.get("category") or "MCP",
            "name": name,
            "time": f"{(check.get('duration_ms') or 0) / 1000:.3f}",
        })
        if check["status"] == "fail":
            ET.SubElement(case, "failure", {
                "message": check.get("message") or "Check failed",
                "type": check.get("diagnostic_category") or check.get("failure_class") or "Failure",
            }).text = check.get("hint") or ""
        elif check["status"] == "skip":
            ET.SubElement(case, "skipped", {"message": check.get("message") or "Skipped"})
        elif check["status"] == "warn":
            ET.SubElement(case, "system-out").text = check.get("message") or "Warning"
    ET.indent(suite, space="  ")
    return ET.tostring(suite, encoding="unicode", xml_declaration=True)


def _load_baseline(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read JSON baseline {path}: {error}") from error
    if not isinstance(document, dict):
        raise ValueError("Baseline must contain a ToolMesh JSON report or result object")
    result = document.get("result", document)
    if not isinstance(result, dict) or not isinstance(result.get("checks"), list):
        raise ValueError("Baseline does not contain a result with a checks list")
    return result


def _server_and_options(args: argparse.Namespace) -> tuple[dict, dict]:
    if args.config:
        server, options = _load_config(args.config)
    elif args.stdio is not None:
        command = _split_stdio_command(args.stdio)
        if not command:
            raise ValueError("--stdio must contain a command")
        server = {
            "name": args.name or Path(command[0]).name or "stdio MCP server",
            "transport": "stdio",
            "command": command[0],
            "args": command[1:],
            "cwd": args.cwd,
        }
        options = {}
    else:
        server = {
            "name": args.name or "MCP server",
            "transport": args.transport,
            "url": args.url,
        }
        options = {}
    server = dict(server)
    _validate_server(server)
    if args.name:
        server["name"] = args.name
    if args.cwd is not None:
        server["cwd"] = args.cwd
    if args.env:
        server["env"] = {**(server.get("env") or {}), **_parse_env(args.env)}

    configured_execute_mode = options.get("execute_mode")
    options = {**DEFAULT_OPTIONS, **options}
    options["execute_mode"] = args.execute_mode or configured_execute_mode or "none"
    options["safe_mode"] = args.safe_mode
    options["unsafe_tool_consent"] = args.unsafe_tool_consent
    options["tool_selection"] = (
        args.tool_selection if args.tool_selection is not None else options.get("tool_selection")
    )
    options["negative_tests"] = args.negative_tests
    options["repeat_tests"] = args.repeat_tests
    options["unsafe_probe_consent"] = args.unsafe_probe_consent
    if args.version_matrix is not None:
        options["version_matrix"] = args.version_matrix
    for argument, option in (
        ("connect_timeout", "connect_timeout"),
        ("init_timeout", "init_timeout"),
        ("call_timeout", "call_timeout"),
    ):
        value = getattr(args, argument)
        if value is not None:
            options[option] = value
    try:
        slow_threshold_ms = float(options["slow_threshold_ms"])
    except (TypeError, ValueError) as error:
        raise ValueError("Config option slow_threshold_ms must be a non-negative number") from error
    if not math.isfinite(slow_threshold_ms) or slow_threshold_ms < 0:
        raise ValueError("Config option slow_threshold_ms must be a non-negative number")
    options["slow_threshold_ms"] = slow_threshold_ms
    _validate_options(options, args.consent)
    return server, options


def _render_report(fmt: str, server: dict, run: dict, comparison: dict | None) -> str:
    result = run["result"]
    if fmt == "console":
        return _console_report(server, result, comparison)
    if fmt == "json":
        return report_json(server, run, comparison)
    if fmt == "junit":
        return _junit_report(result)
    if fmt == "markdown":
        return _markdown_report(server, result, comparison)
    if fmt == "html":
        return report_html(server, run, comparison)
    raise ValueError(f"Unsupported report format {fmt!r}")


def main(argv: list[str] | None = None) -> int:
    """Run the ToolMesh dashboard or test an MCP server from the command line."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        from run_toolmesh import main as serve_main

        serve_args = ["--port", str(args.port)]
        if args.no_browser:
            serve_args.append("--no-browser")
        serve_main(serve_args)
        return 0

    try:
        server, options = _server_and_options(args)
        result = anyio.run(run_suite, server, options, None)
        if not args.name:
            server_info = result.get("server_info")
            if isinstance(server_info, dict) and isinstance(server_info.get("name"), str) and server_info["name"]:
                server["name"] = server_info["name"]
        comparison = compare(_load_baseline(args.baseline), result) if args.baseline else None
    except (OSError, ValueError) as error:
        print(f"toolmesh: {error}", file=sys.stderr)
        return 2

    run = {
        "id": uuid.uuid4().hex[:12],
        "status": "done",
        "started_at": result.get("started_at"),
        "options": options,
        "result": result,
    }
    try:
        rendered = _render_report(args.format, server, run, comparison)
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
            print(f"Report written to {args.output}")
        else:
            print(rendered)
    except OSError as error:
        print(f"toolmesh: cannot write report: {error}", file=sys.stderr)
        return 2

    summary = result.get("summary") or {}
    failed = bool(summary.get("failed") or summary.get("verdict") == "failed")
    below_threshold = args.fail_under is not None and summary.get("score", 0) < args.fail_under
    regression = bool(comparison and comparison["has_regressions"])
    return 1 if failed or below_threshold or regression else 0


if __name__ == "__main__":
    raise SystemExit(main())
