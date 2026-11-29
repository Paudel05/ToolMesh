# ToolMesh MVP roadmap and progress

## Architecture summary

ToolMesh is a local, single-user Python web app. `run_toolmesh.py` launches Uvicorn on loopback; `toolmesh/app.py` serves a Starlette REST API and dependency-free static dashboard. `toolmesh/db.py` stores server profiles and run history in SQLite. The app runs checks in background threads, and `toolmesh/engine.py` uses the official MCP Python SDK over stdio, Streamable HTTP, or legacy SSE. `toolmesh/diagnostics.py` handles failure classification, secret redaction, and sample arguments; `toolmesh/report.py` exports reports; `toolmesh/compare.py` compares runs. The bundled demo is an optional stdio sample. The dashboard includes server management, runs, reports, settings, and help.

## Decisions and constraints

- Keep the sample opt-in, but ensure no more than one saved profile points to the bundled demo; preserve duplicate profiles' run history when consolidating them.
- Keep existing broad failure classes for API compatibility and add explicit, human-readable diagnostic categories and stderr excerpts for the run UI.
- When a requested port is unavailable, scan upward for the next bindable port and display/open the selected loopback URL.
- Keep the app bound to `127.0.0.1`; health status is a simple `GET /health`.
- Do not claim test coverage or commits that could not be run. Git is now installed and Phase 1 is committed as `933dc9a`.

## Phase checklist

### Phase 1 — Stability & bug fixes
- [x] Explain failed runs with a specific category, raw (redacted) stderr excerpt, and plain-English fix hint in the UI.
- [x] Consolidate duplicate bundled sample profiles idempotently while retaining their run history.
- [x] Select the next available port, print the exact URL in a friendly banner, and open the browser.
- [x] Make the Windows launcher work both by double-click and from PowerShell.
- [x] Add and test `GET /health`.
- [x] Run the full test suite, fix failures, and update this checklist.
- [x] Commit Phase 1 as `933dc9a` (`phase 1 done`).

### Phase 2 — Transports & configuration
- [x] Support stdio, Streamable HTTP, and legacy SSE transports.
- [x] Support per-server command/args/cwd/env, URL, headers, bearer/API-key auth, connect timeout, and per-call timeout.
- [x] Add a discovery-only test-connection action before saving a server.
- [x] Add pytest development requirements, strengthen local-data ignores, add focused tests and docs, run all tests, and commit Phase 2.

### Phase 3 — Test engine (core value)
- [x] Register stable check IDs with pass/warn/fail/skip status, severity, evidence, and fix suggestions; retain modular protocol, schema, discovery, execution, and probe helpers.
- [x] Check initialization/version negotiation/server info/capabilities; tool names, schemas, and descriptions; schema-generated tool calls; and opt-in invalid-argument handling.
- [x] Check resources/prompts when declared, pagination, latency percentiles/startup time, stdio output hygiene, and graceful shutdown.
- [x] Provide a default-on safe-mode toggle that skips destructive-looking names and `destructiveHint` annotations unless explicitly opted in.
- [x] Add weighted scoring breakdown in the UI and document checks in `docs/CHECKS.md`.
- [x] Add focused tests and documentation; run all tests and the end-to-end stdio smoke test.
- [x] Commit Phase 3 after verification.

### Phase 4 — Regression comparison
- [x] Compare two completed runs of the same server for tool additions/removals/metadata changes, schema changes, newly failing checks, check coverage/status changes, and significant latency changes.
- [x] Show previous-run comparisons and manual run selection; visually flag newly failing checks and breaking tool/schema changes.
- [x] Add focused tests and documentation; run all tests and the end-to-end stdio smoke test.
- [x] Commit Phase 4 after verification.

### Phase 5 — CLI
- [x] Add `toolmesh serve` and `toolmesh test` for stdio, URL, and config targets.
- [x] Support console, JSON, JUnit XML, Markdown, and self-contained HTML output.
- [x] Implement `--fail-under` and regression-aware `--baseline`.
- [x] Add focused tests and documentation; run all tests; commit (if Git is available).

### Phase 6 — CI integration
- [x] Add a reusable GitHub Action that installs ToolMesh, tests an MCP server, uploads an HTML report, and posts a score summary.
- [x] Add `examples/github-workflow.yml` and CI documentation.
- [x] Add focused tests; run all tests; commit (if Git is available). Phase 9 will switch the action from the source checkout to the installable package.

### Phase 7 — Reports & sharing
- [x] Export self-contained HTML and JSON reports per run.
- [x] Add an SVG compatibility badge endpoint/file.
- [x] Add report filtering by server, status, and date.
- [x] Add focused tests and documentation; run all tests; commit (if Git is available).

### Phase 8 — Import from MCP client configs
- [x] Import Claude Desktop, Cursor, and VS Code server configurations.
- [x] Auto-detect Windows/macOS/Linux default paths and support manual file upload.
- [x] Show an import preview before saving.
- [x] Add focused tests and documentation; run all tests; commit (if Git is available).

### Phase 9 — Packaging & docs
- [x] Add `pyproject.toml`, editable installation, `toolmesh` command, dependency ranges, and version `0.2.0`.
- [x] Update README with Windows/macOS/Linux quickstarts, CLI/CI usage, checks, troubleshooting, and screenshot placeholders.
- [x] Add changelog, MIT license, and contributing guide.
- [x] Configure Ruff and pass lint.
- [x] Add focused verification and documentation; run all tests; commit (if Git is available).

### Phase 10 — Final QA
- [x] Run the full test suite and end-to-end demo checks over stdio and HTTP; the existing demo server already supports Streamable HTTP.
- [x] Add an intentionally broken demo server and prove its failures are detected.
- [x] Fix remaining errors and record any skipped verification with a reason.
- [x] Commit final QA (if Git is available) and provide exact run/test commands and known issues.

## Progress log

- Initial repository review completed; architecture and existing entry points, test suite, documentation, and launch scripts inspected.
- Phase 1 implemented. The local database had two profiles targeting the bundled demo; startup migration consolidated them into one, retained the demo's 11 associated runs, and left all 12 database runs intact.
- Failures now expose a specific diagnostic category, up to 1,200 characters of redacted stderr when available, and a plain-English fix hint; report exports omit the new raw stderr excerpt.
- The Windows launcher was run from PowerShell and `/health` responded successfully. A live port-conflict test selected `8421` when `8420` was occupied. Browser auto-open URL selection is covered with a mocked startup test.
- Validation: `python -m pytest -q` — 44 passed, 12 subtests passed; `python tests/smoke_test.py` — passed; `python -m compileall -q toolmesh examples tests run_toolmesh.py` — passed; `python -m pip check` — passed.
- Skipped: a manual double-click/GUI launch was not exercised because no desktop UI automation was available. The same batch launcher was verified from PowerShell, and browser opening was unit-tested without opening a real browser.
- Phase 1 is committed as `933dc9a` (`phase 1 done`).
- Phase 2 validation: `python -m pytest -q` — 50 passed, 12 subtests passed; `python tests/smoke_test.py` — passed; `python -m compileall -q toolmesh examples tests run_toolmesh.py` — passed; `python -m pip check` — passed. The added transport tests exercised authenticated Streamable HTTP and legacy SSE against the bundled demo.
- Ignore rules verified with `git check-ignore` for `.venv`, `__pycache__`, `.pytest_cache`, and `data/toolmesh.db`.
- Phase 2 committed as `9d2ac01` (`phase 2 transports and configuration`).
- Phase 3 added registry-backed check severity/evidence/weights, weighted category scoring, a safe-mode opt-out with separate unsafe-tool consent, description-quality warnings, startup and tool latency summaries, and an explicit clean-shutdown result. The dashboard and self-contained HTML report display the score breakdown and performance metrics; `docs/CHECKS.md` documents all current check IDs.
- Phase 3 validation: `python -m pytest -q` — 57 passed, 18 subtests passed; `python tests/smoke_test.py` — passed across healthy, auth-error, stdout-pollution, and configuration-error cases; `python -m compileall -q toolmesh examples tests run_toolmesh.py` — passed; `python -m pip check` — passed. Pylance reported no errors in changed Python modules.
- Browser verification: opened the local dashboard, confirmed unsafe consent is hidden under default safe mode, opted into the bundled no-op destructive demo tool, ran the full demo suite, and confirmed the weighted 66/100 score, startup time, p50/p95 latency, and check details rendered.
- Skipped: standalone `node --check` was unavailable because Node.js is not installed. The dashboard's JavaScript did execute in the integrated browser during the end-to-end run.
- Phase 4 hardened same-server comparison API validation, reports newly failing checks as regressions, exposes check coverage/status changes and tool metadata/schema-contract changes, and displays those changes in the dashboard and HTML report.
- Phase 4 validation: `python -m pytest -q` — 63 passed, 18 subtests passed; `python tests/smoke_test.py` — passed; `python -m compileall -q toolmesh examples tests run_toolmesh.py` — passed; `python -m pip check` — passed. Browser verification ran the bundled server twice and confirmed the selected-run comparison UI rendered “NO REGRESSIONS” for unchanged runs.
- Phase 5 added `python -m toolmesh serve` and `test`, with stdio/URL/JSON-config targets, no-shell Windows command parsing, explicit tool-execution consent, validated config values, five report formats, output files, score thresholds, and baseline regression exit codes. README CLI and pytest instructions were added.
- Phase 5 validation: focused CLI/startup tests — 10 passed, 5 subtests passed; full suite — 70 passed, 23 subtests passed; smoke test — passed (the expected invalid-JSON diagnostic is exercised by its stdout-pollution scenario); `compileall`, `git diff --check`, and `pip check` — passed. A live `python -m toolmesh test` run against `examples/demo_server.py` completed successfully in discovery-only mode.
- Phase 5 committed as `8b20725` (`phase 5: add CI-ready command line interface`).
- Phase 6 added a composite GitHub Action with stdio/HTTP/SSE/config targets, safe-by-default execution consent, optional score/baseline gates, JSON-to-self-contained-HTML report generation, artifact upload, GitHub step summary, and score/verdict outputs. Added a reusable workflow example and `docs/github-action.md`.
- Phase 6 validation: full suite — 73 passed, 23 subtests passed; smoke test — passed; action YAML and example workflow parsed successfully; `compileall`, `pip check`, and `git diff --check` — passed. A local end-to-end simulation ran the CLI against the demo and verified the helper created HTML, a 50/100 score summary, and GitHub outputs. Pylance reported no diagnostics in the new Python modules.
- Skipped: a hosted GitHub Actions run was not possible because this workspace has no configured Git remote. Phase 9 changes the action to install the checked-out project.
- Phase 6 committed as `3417e0c` (`phase 6: add GitHub Actions integration`).
- Phase 7 added a downloadable SVG badge at `/api/servers/{id}/badge.svg`, generated from the latest completed score (or “not tested”), and a server-page badge download. The Reports page now filters its latest 100 completed runs by server, verdict, and date; existing per-run HTML and sanitized JSON downloads remain available.
- Phase 7 validation: full suite — 74 passed, 23 subtests passed; smoke test — passed; `compileall`, `pip check`, and `git diff --check` — passed. Browser-tested the server/verdict/date filters on representative runs and confirmed the server detail exposes the badge download. The badge endpoint test covered untested and 92/100 states and unknown-server handling.
- Phase 7 committed as `6b19b3d` (`phase 7: add report filters and SVG badges`).
- Phase 8 added detection and preview/import APIs plus a Servers-page workflow for Claude Desktop, Cursor, and VS Code JSON configs. Standard OS config locations are enumerated, invalid entries are reported individually, manual files are limited to 2 MB, and profiles are saved only after explicit selection. Preview hides environment/header values.
- Phase 8 validation: full suite — 82 passed, 23 subtests passed; smoke test — passed; `compileall`, `pip check`, and `git diff --check` — passed. Browser-tested manual upload → preview (credential value not displayed) → confirmation and verified the profile appeared in the local server list. Windows/macOS/Linux path construction is unit-tested with simulated platform inputs; macOS/Linux filesystem detection was not exercised on this Windows host.
- Phase 9 adds setuptools packaging for version 0.2.0, editable installation and the `toolmesh` console command, dependency ranges, packaged dashboard assets, Ruff configuration, project metadata, MIT license, changelog, contribution guide, and updated README/installation/Action documentation. The composite Action now installs the checked-out package.
- Phase 9 validation: `pip install -e ".[dev]"` succeeded; installed CLI help and package/module versions reported 0.2.0; a built wheel contained the CLI, launcher module, and all dashboard assets; Ruff passed; full suite — 82 passed, 23 subtests passed; smoke test — `ALL CHECKS PASSED`; compileall, pip check, and `git diff --check` passed. Ruff identified two pre-existing ambiguous variable names in `engine.py`, renamed without behavior changes.
- Phase 9 committed as `bcad3de` (`phase 9: package ToolMesh and update docs`).
- Phase 10 adds `examples/broken_server.py`, a reusable stdio server that intentionally pollutes stdout, and updates the smoke test to use it. The existing `examples/demo_server.py --http` already provides the Streamable HTTP target, so no duplicate HTTP demo was needed.
- Phase 10 validation: full suite — 82 passed, 23 subtests passed; smoke test — `ALL CHECKS PASSED`; Ruff, compileall, pip check, and `git diff --check` passed. The installed CLI and dashboard API both completed healthy stdio and HTTP runs with seven discovered tools and a passing handshake. The broken demo produced a non-zero CLI result and a failing `STDIO-001` check. HTTP server processes and dashboard test data were cleaned up after validation.
- Skipped: a hosted GitHub Actions run remains unavailable because this repository has no configured remote. Windows was the only host OS; macOS/Linux behavior remains covered by platform-path unit tests and CI configuration, not local execution.
