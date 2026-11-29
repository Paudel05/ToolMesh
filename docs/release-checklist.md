# Release checklist

## Completed in this workspace

- [x] Local dashboard, profile management, automated runs, history/comparison, HTML/JSON reports, and diagnostics are implemented.
- [x] Dashboard navigation includes Dashboard, Servers, Add Server, Test Runs, Reports, Settings, and Help; sample servers are opt-in and labeled.
- [x] Scores include skipped checks in the denominator, and disabled protocol-version checks are recorded as skipped.
- [x] Profile responses and reports mask recognizable URL and command-line credentials while preserving masked values on unchanged edits.
- [x] Stdio, Streamable HTTP, and legacy SSE transports are represented in the engine.
- [x] Consent, destructive-tool mode, same-origin local requests, and sensitive argument handling have focused regression tests.
- [x] Unit/API, end-to-end stdio smoke, local authenticated Streamable HTTP, report export, and dependency/security checks have been run; see [verification status](verification.md).
- [x] Windows launcher exists; macOS/Linux shell launcher and client setup examples are documented.
- [x] No known advisories were found by `pip-audit` for the declared dependencies at the last review.

## Required before a public release

- [ ] Current version is `0.1.0`; prepare a release build and release notes only after the remaining release gates below pass.
- [ ] Choose and add a license; no license was present in the inspected project root.
- [ ] Create/attach the Git repository and public project metadata; this workspace did not contain a Git repository or remote.
- [ ] Run the new CI workflow on its Windows/Linux and Python matrix; local execution does not prove CI compatibility.
- [ ] Test Claude Desktop, VS Code, and at least one additional MCP host with supported client versions. Current examples are documented but unverified.
- [ ] Run the new advanced negative-input and repeatability probes against an isolated fixture; verify rejection, response-shape comparison, and consent gates.
- [ ] Re-run report-export redaction checks after the latest changes; historical verification below predates report minimization.
- [ ] Decide whether to upgrade protocol coverage to `2026-07-28` and add tests for its new transport/protocol behaviors.
- [ ] Add an encrypted or OS-backed secret store before team/hosted use; current SQLite values are plaintext.
- [ ] Define and test an isolation model before running untrusted MCP server processes.
- [ ] Add an end-to-end browser test for onboarding, profile editing, report/history pages, and failure recovery.
- [ ] Add a transitive dependency lock with hashes and a repeatable vulnerability-update process.
- [ ] Obtain user interviews and validate the proposed commercial pricing before making market claims.

## Release runbook

1. Review the security report and the supported transport/protocol scope.
2. Install from a clean environment with `requirements.txt`.
3. Run `python -m unittest discover -s tests -v` and `python tests/smoke_test.py`.
4. Run browser conformance in **All tools** mode against the bundled demo with explicit consent; retain the exported report.
5. Run an HTTP conformance check if changing HTTP transport code.
6. Run `pip check` and `pip-audit -r requirements.txt`.
7. Verify the default bind remains loopback-only, the database is excluded from distribution, and no credentials are present in artifacts.
8. Publish only after license, CI, client-verification, and release-note decisions are complete.

## Deployment

Current deployment target: a developer's own machine using `start_toolmesh.bat`, `start_toolmesh.sh`, or `python run_toolmesh.py`. There is no supported hosted, container, or multi-user deployment. A server costs nothing beyond the user's computer; any future hosted product would add infrastructure, security, operations, and support costs that have not been estimated.
