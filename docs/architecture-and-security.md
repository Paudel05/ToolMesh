# Architecture and security report

## Architecture

ToolMesh is a small, single-user local application:

1. `run_toolmesh.py` launches Uvicorn bound to `127.0.0.1`.
2. Starlette serves the REST API and dependency-free static dashboard.
3. The dashboard stores server profiles in SQLite and starts test runs through the API.
4. Each run executes in a background thread with its own event loop and connects through the official MCP Python SDK over stdio, Streamable HTTP, or legacy SSE.
5. The engine records protocol, discovery, schema, tool-call, timing, configuration, and error checks. Reports are saved in SQLite and can be exported as HTML or JSON.
6. Comparison logic highlights check, schema, tool-surface, and latency changes between completed runs.

Main modules: `toolmesh/app.py` (API/security boundary), `toolmesh/engine.py` (protocol test engine), `toolmesh/diagnostics.py` (classification, redaction, sample arguments), `toolmesh/db.py` (SQLite), `toolmesh/report.py` (exports), and `toolmesh/compare.py` (regressions).

The dashboard supports profile management, a real server/run overview, global run history and report downloads, selectable tool-execution modes, schema-based sample arguments, protocol-version checks, check details, tool/resource/prompt discovery, regression comparison, and per-server reports. Sample server profiles are optional and visibly labeled.

## Security controls

- Uvicorn binds to loopback only; the API rejects non-local `Host` values and state-changing requests from a different origin, including a different local port.
- Tool calls require a strict boolean consent value. Explicit tool selection narrows rather than overrides the selected safety mode. Safe mode skips destructive-looking tool names and `destructiveHint` annotations; running them requires **All tools**, safe mode off, and a separate explicit consent.
- Run counts and timeouts are bounded. Stdio children receive the MCP SDK's small inherited system-variable allowlist plus profile-specific variables.
- Environment variables and headers are masked in API responses. URL userinfo and credential-like query parameters, plus command-line values following credential-like flags, are masked in profile responses and reports; masked values are preserved when an unchanged profile is edited. Configured environment/header/URL/argument credentials are redacted from run output. Sensitive custom argument fields (for example `api_key`, `password`, or `token`) are redacted from persisted run options and result arguments.
- The dashboard no longer fetches fonts or other assets from an external host.
- `pip-audit -r requirements.txt` reported no known vulnerabilities in the declared dependency resolution at the time of this review (2026-11-27); this is not a guarantee against undisclosed or future advisories.

## Important risks and boundaries

**Do not expose ToolMesh to a network, deploy it as a multi-user service, or use it to run untrusted servers.** Loopback binding is not authentication against other local processes. A profile can launch arbitrary code or make network requests with the current user's permissions; ToolMesh does not sandbox it. Configured HTTP endpoints may target any network address reachable from the machine; there is no outbound address allowlist.

Server environment variables, HTTP headers, URLs, command arguments, and profiles are stored as plain text in SQLite. Masking protects ordinary API/UI presentation, not the database file or a same-user process. ToolMesh has no account system, RBAC, tenant isolation, encrypted secret store, audit trail, or remote execution isolation. Custom tool arguments are redacted when their field names look sensitive, but arbitrary secrets embedded in generic text fields cannot be reliably recognized.

Scores use the registry's check weights over applicable (non-skipped) checks: a pass earns the full weight, a warning half, and a failure zero. Critical checks weigh 3, high checks 2, and medium checks 1. Skips are excluded from the score denominator; a separate coverage percentage reports how many checks ran. The dashboard, CLI, and reports use the same engine summary. See [CHECKS.md](CHECKS.md) for the full check catalog and formula.

Missing-required, schema-invalid, forbidden-extra-argument, and repeated-execution probes are disabled by default and reported as skipped. Enabling them requires **All tools**, explicit execution consent, an exact non-empty tool-name allowlist, and a separate side-effect acknowledgement. The probes run only for those selected tools and only after a successful baseline call. They can still trigger side effects; use an isolated test server. Repeatability checks compare error state and response shape, not dynamic output values.

Custom tool arguments are no longer persisted in browser local storage; legacy saved argument values are removed when the run panel loads. JSON report schema version 2 includes a secret-free configuration summary and omits raw tool arguments, output payloads, and server stderr. Local run details continue to show actual tool arguments and outputs for debugging; protect access to the local application and data directory.

The bundled demo accepts a fake local-only default when `DEMO_API_KEY` is unset, or any non-empty override. Saved dashboard profiles may still generate a per-install value for local wiring. The demo contains no real protected data and is not a production authentication design.

## Readiness gaps

- Add encrypted/OS-backed credential storage before team sharing or hosted use.
- Add process/container isolation, resource limits, and cleanup policy before testing untrusted servers.
- Add authentication, authorization, tenant isolation, and audit controls before any remote deployment.
- Expand protocol/transport coverage, especially the `2026-07-28` revision and interactive OAuth.
- Add browser UI automation and external-client execution tests to CI; the third-party client examples are not certification.
- Establish a license, supported-platform matrix, CI release gate, and transitive dependency lock before public release.

## Current dependencies

Direct runtime dependencies are pinned in `requirements.txt`; the project has no complete lockfile. `pip check` passed and `pip-audit -r requirements.txt` found no known vulnerable packages during this review. Re-run both during releases.
