# ToolMesh check catalog

Each check result has a stable ID, category, status (`pass`, `warn`, `fail`, or
`skip`), severity, weight, message, evidence, and (where applicable) a fix
suggestion. Check metadata lives in `CHECK_REGISTRY` in `toolmesh/engine.py`;
the transport, discovery, schema, execution, and probe helpers produce the
results. A check ID may appear more than once when it is evaluated for
multiple tools.

## Scoring

The score is the sum of earned check weights divided by the weights of
applicable (non-skipped) checks, multiplied by 100. A pass earns its full
weight, a warning earns half, and a failure earns zero. Skipped checks are
excluded from both sides of the score formula. Coverage is reported separately
as the percentage of pass, fail, and warning checks out of those checks plus
skips. Critical checks weigh 3, high checks weigh 2, and medium checks weigh 1.
The dashboard and CLI use the same engine summary and category-level weights.
A run that cannot complete the MCP session still has a failed verdict; its
score reflects only the applicable checks that were evaluated.

| Severity | Weight | Meaning |
|---|---:|---|
| Critical | 3 | Basic reachability, authentication/configuration, initialization, or stdio protocol integrity |
| High | 2 | MCP negotiation, tool contracts, and actual tool execution |
| Medium | 1 | Supporting discovery, safety, and diagnostic coverage |

## Check catalog

| ID | Severity | What is checked |
|---|---|---|
| `AUTH-001` | Critical | HTTP credentials are accepted or rejected with an actionable authentication result. |
| `CFG-001` | Medium | Transport is one of stdio, Streamable HTTP, or legacy SSE. |
| `CFG-002` | Critical | Stdio launch command is present and resolves to an executable. |
| `CFG-003` | Medium | Configured working directory exists. |
| `CFG-004` | Medium | Script-like stdio arguments resolve to existing files. |
| `CFG-005` | Medium | Environment variables do not contain empty values. |
| `CFG-010` | Critical | HTTP/SSE URL has a valid HTTP(S) scheme and host. |
| `CFG-011` | Medium | Warns when a non-loopback HTTP server would receive credentials without TLS. |
| `CONN-001` | Critical | Stdio process or HTTP/SSE transport can be opened. |
| `CONN-002` | Medium | MCP client session closes cleanly; teardown errors are reported as warnings. |
| `NET-001` | High | Streamable HTTP endpoint is reachable and returns a non-error response. |
| `NET-002` | Medium | HTTP endpoint path and initialize response are appropriate for Streamable HTTP. |
| `INIT-001` | Critical | MCP initialize handshake completes within the configured timeout. |
| `INIT-002` | High | Negotiated protocol revision is recognized by the client. |
| `INIT-003` | Medium | Reports whether the newest revision offered by ToolMesh was negotiated. |
| `INIT-004` | Medium | `serverInfo` includes both a name and a version. |
| `INIT-005` | Medium | Reports capabilities declared by the server during initialization. |
| `VER-001` | High | Optional fresh-connection matrix checks protocol-version negotiation; skipped when disabled. |
| `PING-001` | Medium | Server responds to an MCP ping. |
| `TOOLS-001` | Medium | `tools/list` works and agrees with the declared tools capability. |
| `TOOLS-002` | Medium | Reports tool pagination that exceeds the 50-page safety limit. |
| `SCHEMA-000` | High | Tool names are unique. |
| `SCHEMA-001` | High | Tool names and input/output schemas are valid; descriptions are present and at least 20 characters; parameter descriptions and legacy-client schema compatibility are reviewed. |
| `EXEC-001` | High | A selected, eligible tool call returns an MCP-compatible response matching its declared output contract; records latency. |
| `EXEC-002` | Medium | Explicitly selected tool names exist in discovery results. |
| `EXEC-999` | Medium | Remaining tool calls are marked skipped after a timeout or connection loss. |
| `ERR-001` | Medium | Calling a nonexistent tool is rejected. |
| `ERR-002` | Medium | Optional missing-required-argument probe; skipped when inapplicable or not enabled. |
| `ERR-003` | Medium | Optional invalid-argument probe; skipped when unsafe, inapplicable, or not enabled. |
| `ERR-004` | Medium | Optional unexpected-argument probe; skipped when the schema permits extras or the probe is not enabled. |
| `RES-001` | Medium | `resources/list` pagination and response when the resource capability is declared; otherwise skipped. |
| `RES-002` | Medium | Reads one listed resource; not applicable if none are listed. |
| `PROMPT-001` | Medium | `prompts/list` pagination and response when the prompt capability is declared; otherwise skipped. |
| `PROMPT-002` | Medium | Calls `prompts/get` for one prompt without required arguments, when available. |
| `STDIO-001` | Critical | Stdio stdout contains only MCP JSON-RPC messages. |
| `STAB-001` | Medium | Optional repeated call checks response-shape stability; skipped by default to avoid repeating side effects. |

## Safe tool execution

Tool calls are opt-in. Safe mode is on by default and skips tools whose names
contain a destructive/action token (`delete`, `remove`, `drop`, `send`, `pay`,
or `payment`) or whose annotations set `destructiveHint`. Tool names and
annotations are only heuristics, not a sandbox or proof of safety.

To allow these tools, select **All tools**, turn safe mode off, confirm the
separate unsafe-tool acknowledgement, and confirm the normal execution
consent. ToolMesh does not isolate a stdio process or restrict its network and
filesystem access. Use an isolated test server.

Schema-generated arguments are validated against `inputSchema` before each
eligible call. Custom arguments can override generated arguments by tool name.
Missing, invalid, and unexpected-argument probes, as well as repeatability
probes, remain off by default and require an exact tool allowlist plus a
separate acknowledgement.

## Performance and evidence

Startup time measures transport opening through initialize completion. The
latency summary uses successful and warning tool calls, with nearest-rank p50
and p95 values. Failed and skipped calls are excluded. Individual results
retain their evidence for the local dashboard; exported reports omit raw
arguments, tool outputs, and server stderr to reduce accidental disclosure.
