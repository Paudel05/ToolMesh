"""End-to-end self check: runs the ToolMesh engine against the bundled demo MCP server.

    python tests/smoke_test.py

Exits 0 when ToolMesh detects exactly what the demo server is designed to exhibit.
"""

import sys
from pathlib import Path

import anyio

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from toolmesh.compare import compare  # noqa: E402
from toolmesh.engine import run_suite  # noqa: E402

DEMO = str(ROOT / "examples" / "demo_server.py")
BROKEN_DEMO = str(ROOT / "examples" / "broken_server.py")


def by_target(result, cid, target=None):
    return next(c for c in result["checks"] if c["id"] == cid and c.get("target") == target)


def main() -> int:
    base = {
        "transport": "stdio",
        "command": sys.executable,
        "args": [DEMO],
        "cwd": str(ROOT),
        "env": {},
    }
    opts = {
        "execute_mode": "all",
        "safe_mode": False,
        "unsafe_tool_consent": True,
        "version_matrix": True,
    }
    failures = []

    def expect(cond, msg):
        print(("  ok   " if cond else "  FAIL ") + msg)
        if not cond:
            failures.append(msg)

    print("1. Healthy run against demo server")
    r1 = anyio.run(run_suite, base, opts, None)
    expect(r1["protocol_version"] is not None, f"handshake completed (protocol {r1['protocol_version']})")
    expect(len(r1["tools"]) == 7, f"discovered 7 tools (got {len(r1['tools'])})")
    expect(
        r1["summary"]["failed"] == 0 and r1["summary"]["warnings"] == 0,
        "clean conformance result with no failures or warnings",
    )
    expect(
        len(r1["tool_executions"]) == 7
        and all(tool["status"] == "pass" for tool in r1["tool_executions"]),
        "all 7 tools execute successfully",
    )
    expect(by_target(r1, "EXEC-001", "add")["status"] == "pass", "add tool executed and validated")
    expect(by_target(r1, "EXEC-001", "get_weather")["status"] == "pass", "structured output validated against outputSchema")
    parse_config = next(x for x in r1["tool_executions"] if x["tool"] == "parse_config")
    expect(
        parse_config["status"] == "pass"
        and parse_config["args"] == {"raw": "NAME=Saksham\nCITY=Biratnagar"}
        and parse_config["args_source"] == "generated",
        "parse_config gets valid multiline input from its schema example",
    )
    expect(by_target(r1, "EXEC-001", "lookup_customer")["status"] == "pass", "demo API key enables customer lookup")
    expect(by_target(r1, "EXEC-001", "delete_all_records")["status"] == "pass", "demo destructive tool is a no-op")
    expect(by_target(r1, "STDIO-001")["status"] == "pass", "clean stdout")
    expect(by_target(r1, "CONN-002")["status"] == "pass", "graceful session shutdown")
    expect(r1["startup_time_ms"] is not None, "startup time recorded")
    expect(r1["latency_summary"]["count"] == 7, "latency summary covers successful tool calls")
    expect(all(v["status"] == "accepted" for v in r1["version_matrix"]), "all protocol revisions negotiated")
    expect(
        any(c["id"] == "ERR-003" and c["status"] == "skip" for c in r1["checks"])
        and any(c["id"] == "ERR-004" and c["status"] == "skip" for c in r1["checks"])
        and any(c["id"] == "STAB-001" and c["status"] == "skip" for c in r1["checks"]),
        "opt-in negative-input and repeatability checks are explicitly reported as skipped",
    )
    expect(r1["summary"]["score"] == 100, "skipped checks do not reduce the score")
    expect(r1["summary"]["coverage_percent"] < 100, "coverage reports the checks that actually ran")

    print("2. Explicitly empty demo API key is classified as configuration")
    auth_cfg = {**base, "env": {"DEMO_API_KEY": ""}}
    auth_opts = {**opts, "tool_selection": ["lookup_customer"], "version_matrix": False}
    auth_result = anyio.run(run_suite, auth_cfg, auth_opts, None)
    expect(
        by_target(auth_result, "EXEC-001", "lookup_customer")["failure_class"] == "CONFIG",
        "empty API key classified as configuration",
    )
    expect(
        "DEMO_API_KEY" in by_target(auth_result, "EXEC-001", "lookup_customer")["hint"],
        "configuration hint names DEMO_API_KEY",
    )
    expect(by_target(auth_result, "VER-001")["status"] == "skip", "disabled version matrix is reported as skipped")
    expect(auth_result["summary"]["score"] < 100, "the configuration failure reduces the score")

    print("3. Run with a stdout-polluting build (regression scenario)")
    secret = "sk-test-secret-value-42"
    cfg2 = {**base, "args": [BROKEN_DEMO], "env": {"DEMO_API_KEY": secret}}
    r2 = anyio.run(run_suite, cfg2, {**opts, "version_matrix": False}, None)
    expect(by_target(r2, "EXEC-001", "lookup_customer")["status"] == "pass", "auth fixed when key provided")
    expect(by_target(r2, "STDIO-001")["status"] == "fail", "stdout pollution detected")
    expect(secret not in str(r2), "secret value redacted from results")
    diff = compare(r1, r2)
    expect(any(x["id"] == "STDIO-001" for x in diff["regressions"]), "regression reported for stdout pollution")

    print("4. Configuration errors")
    r3 = anyio.run(run_suite, {**base, "command": "definitely-not-a-real-command"}, opts, None)
    expect(r3["summary"]["verdict"] == "failed" and r3["summary"]["failure_classes"].get("CONFIG"), "missing command -> CONFIG")
    r4 = anyio.run(run_suite, {**base, "args": [str(ROOT / "nope.py")]}, opts, None)
    expect(by_target(r4, "CFG-004", str(ROOT / "nope.py"))["status"] == "fail", "missing script path detected")

    print()
    print("ALL CHECKS PASSED" if not failures else f"{len(failures)} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
