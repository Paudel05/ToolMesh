# GitHub Actions

ToolMesh provides a composite GitHub Action at the repository root. It installs
the runtime dependencies, runs the CLI in CI, writes a score and check summary
to the workflow summary, exposes `score` and `verdict` outputs, and uploads a
self-contained HTML report as the `toolmesh-report` artifact.

Copy [the example workflow](../examples/github-workflow.yml) into
`.github/workflows/mcp-compatibility.yml`. The example runs the included stdio
demo. To test your own server, replace the action input with one of:

```yaml
- uses: OWNER/REPOSITORY@v0.2.0 # replace with the published repository
  with:
    stdio-command: python path/to/server.py
    report-path: artifacts/mcp-report.html
    fail-under: "80"
```

```yaml
- uses: toolmesh/toolmesh@v0.2.0
  with:
    url: https://mcp.example.com/mcp
    transport: http
```

Or provide `config: path/to/toolmesh-server.json`. Exactly one target
(`stdio-command`, `url`, or `config`) is required. URL transport accepts
`http` (Streamable HTTP) or `sse` (legacy SSE). A config file uses the same
shape as the CLI's `--config` option.

Tool execution defaults to discovery-only. To call tools, set an
`execute-mode` and `consent: true`; safe mode remains enabled. Disabling safe
mode requires both `unsafe-tools: true` and `unsafe-tool-consent: true`.
Treat the action as running untrusted server code with the runner's user
permissions; use isolated runners and do not expose production credentials.
Store secrets in GitHub Actions secrets and pass them through a config or
environment only when needed. Reports omit raw server arguments and configured
secret values.

Inputs include `python-version`, `stdio-command`, `url`, `transport`, `config`,
`execute-mode`, `consent`, `unsafe-tools`, `unsafe-tool-consent`, `fail-under`,
`baseline`, and `report-path`. When supplied, `baseline` must be a prior
ToolMesh JSON report and the action fails if regressions are detected. The
action uploads the report even when checks fail, then returns a failing action
status so CI can block a merge.

This action currently runs the source checkout with its declared runtime
dependencies. After packaging is introduced in Phase 9, the action install
step will use ToolMesh's editable/installable package metadata.
