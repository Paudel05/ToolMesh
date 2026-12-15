# ToolMesh — MCP compatibility testing

ToolMesh connects to an MCP server with the official MCP Python SDK. It runs protocol, discovery, schema, tool-execution, auth/config and error-handling checks against it. Every run is saved on your computer, so you can compare runs and catch regressions.

ToolMesh is a local developer test harness, not a hosted or multi-user service. Review [installation](docs/installation.md), [client setup](docs/client-compatibility.md), [check catalog](docs/CHECKS.md), [architecture and security](docs/architecture-and-security.md), the [verification record](docs/verification.md), [contribution guide](CONTRIBUTING.md), [changelog](CHANGELOG.md), and [MIT license](LICENSE).

## 60-second quickstart (Windows)

1. Install **Python 3.11 or newer** from https://www.python.org/downloads/. Tick **"Add python.exe to PATH"** during setup.
2. Run `git clone https://github.com/Paudel05/ToolMesh.git` (needs Git), then open the `ToolMesh` folder.
3. Double-click **`start_toolmesh.bat`**.

4. Your browser opens the dashboard. If port 8420 is busy, ToolMesh selects the next available port and prints the exact URL.

To launch from a terminal (PowerShell) instead:

```powershell
cd C:\ToolMesh
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\toolmesh.exe serve                    # --port 9000  --no-browser
```

You can also launch from PowerShell with `.\start_toolmesh.bat`. Check `http://127.0.0.1:<printed-port>/health` for a simple liveness response.

Self-check (runs the engine against the bundled demo server):

```powershell
.\.venv\Scripts\python.exe tests\smoke_test.py
```

Run the unit and API regression tests with pytest:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## CLI

After installing the project, the `toolmesh` command is available in the
virtual environment. You can also use `python -m toolmesh`.

```powershell
# Start the local dashboard (port fallback and browser opening match the launcher)
.\.venv\Scripts\toolmesh.exe serve

# Test without executing tools; stdio command arguments are passed without a shell
.\.venv\Scripts\toolmesh.exe test --stdio "python server.py" --format console
.\.venv\Scripts\toolmesh.exe test --url http://127.0.0.1:8000/mcp --format json --output report.json
.\.venv\Scripts\toolmesh.exe test --url http://127.0.0.1:8000/sse --transport sse --format html --output report.html

# Execute read-only tools only after explicit consent; fail CI below a score threshold
.\.venv\Scripts\toolmesh.exe test --stdio "python server.py" --execute-mode read_only --consent --fail-under 80

# Compare with the prior ToolMesh JSON report and fail if regressions are detected
.\.venv\Scripts\toolmesh.exe test --config server.json --baseline previous.json --format junit --output results.xml
```

`--config` accepts JSON containing a `server` object and optional `options`
object. A top-level server object with a separate `options` key is also
accepted. Execution defaults to discovery-only; running tools requires
`--execute-mode` and `--consent`. Potentially destructive tools additionally
require `--execute-mode all --unsafe-tools --unsafe-tool-consent`. Formats are
`console`, `json`, `junit`, `markdown`, and self-contained `html`. A failed
check, `--fail-under` threshold, or detected baseline regression returns a
non-zero exit code.

## GitHub Actions

The reusable composite action installs ToolMesh, runs the CLI,
adds a score summary to the workflow run, and uploads a self-contained HTML
report. See the [GitHub Actions guide](docs/github-action.md) and
[example workflow](examples/github-workflow.yml).

## Reports and badges

The Reports page filters the latest 100 completed runs by server, verdict, and
date. Each run has self-contained HTML and sanitized JSON downloads. From a
server page, use **Badge SVG** to download the current compatibility badge; the
loopback endpoint is `/api/servers/{server-id}/badge.svg`. Commit the downloaded
SVG to your repository if you want to display it in a README.

## Import client configs

From **Servers → Import configs**, ToolMesh can find standard Claude Desktop,
Cursor, and VS Code config files on Windows, macOS, and Linux, or preview a
manually uploaded JSON config. Select which server entries to import; no
connection is made during import. See the [config import guide](docs/config-import.md).

## 60-second quickstart (macOS/Linux)

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/toolmesh serve
```

In the browser, choose **Add optional sample server**, then **Run tests**.
Tool execution requires the explicit consent prompts shown in the dashboard.

## Screenshots

![Run details with score](docs/screenshots/run.png)

![Regression comparison](docs/screenshots/compare.png)

## First test in 30 seconds

1. On the dashboard, choose **Add optional sample server** (or **Add server** to connect your own).
2. Choose **All tools**, turn safe mode off, confirm both consent prompts, and select **Run tests**. The bundled demo's destructive tool is a no-op and does not modify data.
3. The bundled profile supplies a demo-only `DEMO_API_KEY`; all seven tools should execute successfully with no schema warnings.
   The score can be 100 when every applicable check passes; skipped checks are shown separately in coverage.
4. Select **Download report** for a self-contained HTML report, or **JSON** for machine-readable output.

ToolMesh generates a per-install demo-only `DEMO_API_KEY` for saved stdio profiles that target `examples/demo_server.py` when the variable is missing. This also repairs older manually named demo profiles on startup. The generated value is stored with the local server configuration and masked in the UI. The fake in-memory demo CRM only checks that the variable is present; it does not use a real credential.

If you run `examples/demo_server.py` outside ToolMesh, `lookup_customer` uses a fake local-only key when `DEMO_API_KEY` is unset. You may set any non-empty value to override it; the demo does not implement real authentication.

To run ToolMesh from PowerShell on Windows:

```powershell
cd C:\ToolMesh
.\.venv\Scripts\python.exe run_toolmesh.py --no-browser
```

Open `http://127.0.0.1:8420`, then follow the bundled demo steps above. To test the MCP demo server directly over stdio, run:

```powershell
.\.venv\Scripts\python.exe examples\demo_server.py
```

On macOS or Linux, see [docs/installation.md](docs/installation.md) for the equivalent setup and launcher.

## Connecting your own server

| Server type     | Command                                                              | Arguments                                                         |
| --------------- | -------------------------------------------------------------------- | ----------------------------------------------------------------- |
| Python script   | `C:\path\to\python.exe` (the interpreter that has the server's deps) | `C:\path\server.py`                                               |
| Python via uv   | `uvx`                                                                | `mcp-server-fetch`                                                |
| Node package    | `npx`                                                                | `-y` and `@modelcontextprotocol/server-everything` (one per line) |
| Streamable HTTP | choose _Streamable HTTP_                                             | URL such as `http://127.0.0.1:8000/mcp`                           |
| Legacy SSE      | choose _Legacy SSE_                                                  | URL such as `http://127.0.0.1:8000/sse`                           |

The add/edit form includes custom headers, Bearer token and API key header authentication, connection timeout, and per-call timeout settings. Use **Test connection** to verify transport and MCP initialization before saving; it does not call tools. HTTP and SSE credentials are sent as configured headers.

The server process starts with **only** the environment variables you configure, plus a minimal system set (PATH, SYSTEMROOT, TEMP…). This limits inherited environment values; it is **not** process sandboxing. A "missing environment variable" finding usually means you need to add the variable to the server config.

## What gets tested

| Area                  | Checks                                                                                                                                                                                                                                                                                                                                       |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Configuration         | command on PATH, script paths, working directory, empty env vars, plain-HTTP to remote hosts                                                                                                                                                                                                                                                 |
| Connection / auth     | process spawn or HTTP reachability, raw HTTP probe that reports exact 401/403/404/405 with `WWW-Authenticate` and OAuth detection                                                                                                                                                                                                            |
| Handshake             | initialize, negotiated protocol revision, serverInfo, declared capabilities, ping                                                                                                                                                                                                                                                            |
| Protocol revisions    | one fresh connection each for 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25, checking the server negotiates per spec                                                                                                                                                                                                                     |
| Discovery             | tools/list (with pagination), resources/list + read, prompts/list + get, capability/behaviour consistency                                                                                                                                                                                                                                    |
| Tool schema           | name rules, duplicate names, valid JSON Schema (2020-12) for input and output, `required` vs `properties`, missing or very short descriptions                                                                                                                                                                                                |
| Tool execution        | real `tools/call` with your arguments or ones generated from the schema. Checks content-block validity, `structuredContent` against `outputSchema`, `isError`, latency and timeouts. Tool failures are classified (AUTH / CONFIG / TOOL_ERROR / PROTOCOL / TIMEOUT), and the root cause is taken from server stderr when the server hides it |
| Error handling        | unknown tool is rejected; missing-required, schema-invalid, and forbidden-extra-argument probes are available as explicit advanced checks                                                                                                                                                                                                    |
| Safety-limited checks | safe mode skips destructive-looking names and `destructiveHint` annotations; unsafe tools require All tools mode, safe mode off, and separate consent. Advanced negative-input and repeatability probes also require an exact tool-name allowlist and acknowledgement                                                                        |
| Performance           | startup time and successful tool-call latency p50/p95                                                                                                                                                                                                                                                                                        |
| stdio hygiene         | detects non-JSON-RPC output on stdout, a common reason desktop clients drop a server                                                                                                                                                                                                                                                         |
| Regressions           | compare two runs of the same server: new failures, check coverage/status changes, tools added/removed or metadata changes, input/output schema changes, significant latency changes, and score delta                                                                                                                                         |

Failed checks show a specific diagnosis (such as command not found, timeout, handshake failure, invalid JSON-RPC, authentication error, or connection refused), a redacted stderr excerpt when available, and a plain-English fix suggestion. Exported reports continue to omit raw server stderr.

### Safety

- Tool execution is **opt-in** for every run and needs explicit consent. _Discovery only_ calls no tools. _Read-only_ calls only tools marked `readOnlyHint`. Safe mode is on by default and skips names suggesting delete/remove/drop/send/pay operations and tools marked `destructiveHint`. Unsafe tools need _All tools_, safe mode off, and a separate acknowledgement.
- Missing/invalid/unexpected-argument and repeatability probes are off by default. They require _All tools_, exact tool names, normal execution consent, and a separate side-effect acknowledgement; use isolated test servers only.
- Scores use registry-defined weights (critical 3, high 2, medium 1) over applicable checks only; a pass earns full weight, a warning half, a fail none, and skips are excluded. Coverage separately reports the percentage of checks that ran. See the [complete check catalog and scoring rules](docs/CHECKS.md).
- ToolMesh does **not** sandbox the server process. It runs with your user permissions, so only test servers you trust, or run ToolMesh inside a VM or Windows Sandbox for untrusted code.
- The web UI listens on `127.0.0.1` only. It rejects requests addressed to other host names (DNS-rebinding protection) and rejects cross-site POSTs.
- Server profiles, including environment values, headers, URLs, and arguments, are stored in plain text in `data\toolmesh.db` on your machine. Recognizable credentials are masked in the UI and configured secrets are redacted from results/logs. JSON exports omit raw tool arguments, output payloads, and server stderr; set `TOOLMESH_DATA` to store data elsewhere.

### What the results mean (and don't)

Results describe conformance to the MCP specification as exercised by ToolMesh's reference client (official MCP Python SDK 2.3.0). ToolMesh has **not** run Claude Desktop, Cursor, VS Code or any other third-party client, and its reports say so. Interactive OAuth flows, sampling/elicitation round-trips, and the stateless 2026-07-28 revision are not covered.

## Project layout

```
run_toolmesh.py          launcher (uvicorn, 127.0.0.1)
start_toolmesh.bat       Windows one-click launcher
start_toolmesh.sh        macOS/Linux launcher
toolmesh/engine.py       test engine (MCP SDK client, all checks)
toolmesh/diagnostics.py  failure classification, redaction, schema-based argument generation
toolmesh/compare.py      regression comparison
toolmesh/report.py       HTML / JSON reports
toolmesh/db.py           SQLite history (data/toolmesh.db)
toolmesh/app.py          REST API + static dashboard (Starlette)
toolmesh/static/         dashboard (vanilla JS, no build step)
examples/demo_server.py  demo MCP server (stdio or --http [--token X])
tests/smoke_test.py      end-to-end self-check
```

## FAQ and troubleshooting

**PowerShell says the launcher is not recognized.** From the project directory,
run `.\start_toolmesh.bat` (include the `.\` prefix). Or use the editable
installation commands above.

**Port 8420 is busy.** ToolMesh scans for the next available loopback port and
prints the exact URL; open that URL rather than assuming port 8420.

**A stdio server cannot be found.** Use an absolute executable path and verify
the working directory and arguments in the server profile. ToolMesh does not
run the command through a shell.

**Why is coverage below 100 when the score is 100?** Skipped checks do not
lower the score, but they reduce coverage. The run details show flags for
optional tool execution, protocol-version checks, and advanced probes; only
enable execution/probes when safe for your server.

**Does a passing report certify Claude Desktop, Cursor, or VS Code?** No. It
reports what ToolMesh's reference client exercised; it does not launch or
certify third-party clients.

Unit and smoke-test CI is defined for Windows and Linux with Python 3.11–3.13
in `.github/workflows/ci.yml`. The GitHub Action and an example MCP workflow are
documented in [docs/github-action.md](docs/github-action.md).

REST API: `GET /health`, `GET/POST /api/servers`, `GET/PUT/DELETE /api/servers/{id}`, `GET/POST /api/servers/{id}/runs`, `GET /api/servers/{id}/badge.svg`, `GET /api/import-configs/detect`, `POST /api/import-configs/preview|import`, `GET /api/runs/{id}`, `GET /api/runs/{id}/report.html|json`, `GET /api/compare?base=&head=`.

![Everything reference server](docs/screenshots/everything-server.png)
