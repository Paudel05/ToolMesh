# Verification record

**Verified:** 2026-11-28 against the current workspace. This is local evidence only; it does not certify third-party servers or clients.

**Historical evidence notice:** The results below were collected before the advanced-probe consent gates and report-export minimization were added. They are not post-change verification; rerun focused regressions and the final campaign before release.

## Transport and configuration regression tests

The Phase 2 automated tests exercise the bundled demo with the official MCP Python SDK over authenticated Streamable HTTP and legacy SSE, and cover saved auth/timeout settings, preserving masked credentials, the non-persisting connection test endpoint, and SQLite migration from the earlier profile schema. This verifies ToolMesh's reference-client paths; it is not third-party client certification.

## Live browser and Windows launch

Started the application through `start_toolmesh.bat` on Windows with a temporary `TOOLMESH_DATA` directory, then used the integrated browser to exercise the dashboard.

- Added the optional bundled stdio sample from the empty dashboard; it was visibly labeled as a sample.
- Ran all seven sample tools with the UI's explicit consent. The fixture's destructive tool is documented and implemented as a no-op.
- Final stdio run ID: `9518149cd82b`; protocol `2025-11-25`.
- Result: **72/100 — 38 passed, 0 failed, 0 warnings, 15 skipped**.
- The run recorded skips for malformed/unexpected-argument and repeated-execution checks; this historical run does not verify the newly added opt-in advanced-probe workflow.
- Viewed the Dashboard, Servers, Test Runs, Reports, Settings, Help, server details, and run results in the browser.
- Downloaded and inspected HTML and JSON reports; they contained the persisted run, scoring formula, skipped checks, and recommendations section.

## Streamable HTTP integration

Ran the app against the bundled demo server using authenticated local Streamable HTTP at loopback, with test credentials supplied only to the fixture and temporary profile.

- Authorized run ID: `b110f76d0eb0`; negotiated `2025-11-25`.
- Result: **69/100 — 36 passed, 0 failed, 0 warnings, 16 skipped**. The checks include one disabled version matrix, 14 safety-limited negative-input checks, and one skipped repeatability check.
- A separate request without the required bearer header was correctly classified as `AUTH`.
- Downloaded the JSON report and checked that its score matched the saved run. The temporary server profiles were removed afterward.

These are integrations against ToolMesh's own bundled sample over stdio and Streamable HTTP, **not** tests against an independent third-party MCP server.

## Automated checks

| Check | Result |
|---|---|
| `python -m unittest discover -s tests -v` | **30 tests passed**, 0 failed |
| `python tests/smoke_test.py` | **Passed: ALL CHECKS PASSED**; covers sample tools, auth classification, skipped-check scoring, stdout protocol violation detection, and regression comparison |
| `python -m compileall -q toolmesh examples tests` | Passed |
| `python -m pip check` | Passed: no broken requirements |
| `python -m pip_audit -r requirements.txt` | Passed: no known vulnerabilities found in the declared dependency resolution at check time |
| Windows launcher | `start_toolmesh.bat --no-browser --port 8421` started the app and `/api/meta` responded on loopback |

The smoke test intentionally launches a broken demo process that writes non-JSON-RPC text to stdout. The MCP SDK prints a traceback while detecting the injected protocol violation; the smoke assertions confirm detection and redaction, and the command exits successfully.

## Not verified / release blockers

- No independent third-party MCP server or client (Claude Desktop, VS Code, Cursor, etc.) was available; no compatibility certification is claimed.
- Protocol coverage was verified through `2025-11-25`. The `2026-07-28` revision is not supported/verified by the pinned SDK.
- Interactive OAuth, sampling/elicitation round-trips, and third-party server/client compatibility are not covered. Legacy SSE transport is covered by the bundled demo integration test.
- Node.js was unavailable for `node --check`; browser-loaded frontend routes were exercised in the integrated browser instead.
- GitHub Actions was not run: this workspace is not a Git repository and has no remote.
- No complete transitive dependency lock, project license, encrypted secret store, process sandbox, or hosted deployment was verified.
