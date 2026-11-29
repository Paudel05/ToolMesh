"""Self-contained HTML and JSON compatibility reports."""

from __future__ import annotations

import html
import json
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

VERDICT_TEXT = {
    "passed": "All checks passed",
    "passed_with_warnings": "Passed with warnings",
    "issues": "Failures found",
    "failed": "Could not complete testing",
}


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def _configuration_summary(server: dict, run: dict) -> dict:
    options = run.get("options") or {}
    transport = server.get("transport")
    endpoint_host = None
    if transport in ("http", "sse") and server.get("url"):
        try:
            endpoint_host = urlsplit(server["url"]).hostname
        except ValueError:
            endpoint_host = None
    command = server.get("command") or ""
    command_name = command.replace("\\", "/").rsplit("/", 1)[-1] if command else None
    selected = options.get("tool_selection")
    return {
        "transport": transport,
        "endpoint_host": endpoint_host,
        "command": command_name,
        "stdio_argument_count": len(server.get("args") or []) if transport == "stdio" else None,
        "working_directory": server.get("cwd") if transport == "stdio" else None,
        "environment_variable_names": sorted((server.get("env") or {}).keys()),
        "http_header_names": sorted((server.get("headers") or {}).keys()),
        "execution_mode": options.get("execute_mode"),
        "safe_mode": options.get("safe_mode", True),
        "unsafe_tool_consent": bool(options.get("unsafe_tool_consent")),
        "selected_tools": selected if isinstance(selected, list) else "all eligible tools",
        "negative_input_probes": bool(options.get("negative_tests")),
        "repeatability_probes": bool(options.get("repeat_tests")),
        "protocol_version_matrix": options.get("version_matrix"),
        "startup_timeout_seconds": options.get("init_timeout"),
        "call_timeout_seconds": options.get("call_timeout"),
    }


def _report_result(run: dict) -> Any:
    result = deepcopy(run.get("result"))
    if not isinstance(result, dict):
        return result
    result.pop("stderr_tail", None)
    if isinstance(result.get("options"), dict):
        result["options"].pop("tool_args", None)
    for execution in result.get("tool_executions") or []:
        for field in ("args", "output_preview", "server_log"):
            execution.pop(field, None)
    for check in result.get("checks") or []:
        check.pop("stderr_excerpt", None)
        for field in ("details", "evidence"):
            details = check.get(field)
            if isinstance(details, dict):
                for sensitive in ("arguments", "result", "server_log", "body_preview"):
                    details.pop(sensitive, None)
    return result


def report_json(server: dict, run: dict, comparison: dict | None) -> str:
    safe_server = {key: server.get(key) for key in ("id", "name", "transport", "sample")}
    return json.dumps({
        "toolmesh_report": 2,
        "server": safe_server,
        "configuration_summary": _configuration_summary(server, run),
        "run_id": run["id"],
        "status": run["status"],
        "result": _report_result(run),
        "comparison_with_previous": comparison,
    }, indent=2)


def report_html(server: dict, run: dict, comparison: dict | None) -> str:
    r = run.get("result") or {}
    s = r.get("summary") or {}
    checks = r.get("checks") or []
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    recommendations = list(dict.fromkeys(
        c["hint"] for c in checks if c["status"] in ("fail", "warn") and c.get("hint")
    ))
    recommendations_html = (
        "<ul>" + "".join(f"<li>{e(item)}</li>" for item in recommendations) + "</ul>"
        if recommendations else "<p>No recommendations from this run.</p>"
    )
    si = r.get("server_info") or {}
    configuration = _configuration_summary(server, run)
    target = configuration["endpoint_host"] if server.get("transport") in ("http", "sse") else configuration["command"]

    def check_rows(items):
        out = []
        for c in items:
            out.append(
                f"<tr class='{e(c['status'])}'><td><span class='st {e(c['status'])}'>{e(c['status'])}</span></td>"
                f"<td>{e(c['id'])}</td><td>{e(c['category'])}</td><td>{e(c['name'])}{(' <code>' + e(c['target']) + '</code>') if c.get('target') else ''}</td>"
                f"<td>{e(c.get('message'))}{('<div class=hint>' + e(c['hint']) + '</div>') if c.get('hint') and c['status'] in ('fail', 'warn') else ''}</td>"
                f"<td>{e(c.get('severity') or 'medium')} / {e(c.get('weight') or 1)}</td>"
                f"<td>{e(c.get('failure_class') or '')}</td></tr>")
        return "\n".join(out)

    tool_rows = []
    ex = {x["tool"]: x for x in r.get("tool_executions") or []}
    for t in r.get("tools") or []:
        x = ex.get(t["name"], {})
        ann = t.get("annotations") or {}
        flags = ", ".join(k.replace("Hint", "") for k, v in ann.items() if v is True and k.endswith("Hint"))
        tool_rows.append(
            f"<tr><td><code>{e(t['name'])}</code></td><td>{e((t.get('description') or '')[:160])}</td>"
            f"<td>{e(', '.join((t.get('inputSchema') or {}).get('properties', {}).keys()))}</td><td>{e(flags)}</td>"
            f"<td><span class='st {e(x.get('status', 'skip'))}'>{e(x.get('status', 'not run'))}</span></td>"
            f"<td>{e(str(x['latency_ms']) + ' ms') if x.get('latency_ms') is not None else ''}</td></tr>")

    vm = "".join(f"<tr><td>{e(v['offered'])}</td><td>{e(v.get('server_version') or '')}</td><td>{e(v['status'])}</td>"
                 f"<td>{e(v.get('error') or '')}</td></tr>" for v in r.get("version_matrix") or [])
    breakdown = (s.get("score_breakdown") or {}).get("categories") or []
    breakdown_rows = "".join(
        f"<tr><td>{e(row.get('category'))}</td><td>{e(row.get('score')) + '%' if row.get('score') is not None else '—'}</td>"
        f"<td>{e(row.get('earned_weight'))}</td><td>{e(row.get('available_weight'))}</td></tr>"
        for row in breakdown
    )
    if s.get("coverage_percent") is None:
        coverage_markup = '<p class="meta">Coverage was not recorded for this run.</p>'
        scoring_note = "This run uses the scoring formula recorded when it was completed."
    else:
        coverage_markup = (
            f'<p class="meta"><b>Coverage:</b> {e(s.get("coverage_percent"))}% of checks ran '
            f'({e(s.get("checks_run", 0))}/{e(s.get("checks_total", 0))}).</p>'
            f'<p class="meta">{e(s.get("coverage_hint"))}</p>'
        )
        scoring_note = "Skipped checks are excluded from the score denominator."
    latency = r.get("latency_summary") or {}

    resources = r.get("resources") or []
    resource_rows = "".join(
        f"<tr><td>{e(resource.get('name'))}</td><td><code>{e(resource.get('uri'))}</code></td>"
        f"<td>{e(resource.get('mimeType'))}</td><td>{e(resource.get('description'))}</td></tr>"
        for resource in resources
    )
    prompts = r.get("prompts") or []
    prompt_rows = "".join(
        f"<tr><td><code>{e(prompt.get('name'))}</code></td><td>{e(prompt.get('description'))}</td>"
        f"<td>{e(', '.join((arg.get('name', '') + ('*' if arg.get('required') else '')) for arg in prompt.get('arguments') or []))}</td></tr>"
        for prompt in prompts
    )

    cmp_html = ""
    if comparison:
        def li(rows, fmt):
            return "".join(f"<li>{fmt(x)}</li>" for x in rows) or "<li>None</li>"
        check_changes = (
            [(row, "Changed") for row in comparison.get("changed", [])]
            + [(row, "Added") for row in comparison.get("new_checks", [])]
            + [(row, "Removed") for row in comparison.get("removed_checks", [])]
        )
        cmp_html = f"""
<h2>Regression comparison with previous run</h2>
<p>Previous run {e(comparison['base_started_at'])} (score {e(comparison['score_before'])}) &rarr; this run (score {e(comparison['score_after'])}).
Server version {e(comparison['server_version_before'])} &rarr; {e(comparison['server_version_after'])}.</p>
<h3>Regressions</h3><ul>{li(comparison['regressions'], lambda x: f"<b>{e(x['name'])}</b> {e(x.get('target') or '')}: {e(x['before'])} &rarr; {e(x['after'])} &mdash; {e(x['message'])}")}</ul>
<h3>Fixed</h3><ul>{li(comparison['fixes'], lambda x: f"<b>{e(x['name'])}</b> {e(x.get('target') or '')}: {e(x['before'])} &rarr; {e(x['after'])}")}</ul>
<h3>Check coverage and status</h3><ul>{li(check_changes, lambda row: f"{e(row[1])} <b>{e(row[0]['name'])}</b> {e(row[0].get('target') or '')}: {e(row[0].get('before') or '')}{' &rarr; ' if row[0].get('before') else ''}{e(row[0].get('after') or '')}")}</ul>
<h3>Tool surface changes</h3><ul>
<li>Added: {e(', '.join(comparison['tools_added']) or 'none')}</li>
<li>Removed: {e(', '.join(comparison['tools_removed']) or 'none')}</li>
{''.join(f"<li>Tool changed: <code>{e(x['tool'])}</code>{' description' if x.get('description_changed') else ''}{' annotations' if x.get('annotations_changed') else ''}{' output schema' if x.get('output_schema_changed') else ''}</li>" for x in comparison.get('tools_changed', []))}
{''.join(f"<li>Schema changed: <code>{e(x['tool'])}</code>{' (BREAKING)' if x['breaking'] else ''} added {e(x['params_added'])} removed {e(x['params_removed'])} newly required {e(x['newly_required'])} changed parameters {e(x.get('changed_parameters', []))}{' output schema changed' if x.get('output_schema_changed') else ''}</li>" for x in comparison['schema_changed'])}
{''.join(f"<li>Latency: <code>{e(x['tool'])}</code> {e(x['before_ms'])} &rarr; {e(x['after_ms'])} ms {'slower' if x['slower'] else 'faster'}</li>" for x in comparison.get('latency_changes', []))}
</ul>"""

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ToolMesh report - {e(server.get('name'))}</title>
<style>
:root{{--bg:#fff;--ink:#1A2230;--mute:#5B6676;--line:#D3D9E2;--pass:#1F8A5B;--fail:#C8323B;--warn:#B7791F;--skip:#8A94A3}}
body{{font:14px/1.5 "IBM Plex Sans",-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:var(--bg);max-width:1100px;margin:32px auto;padding:0 20px}}
h1{{font-size:26px;margin:0 0 4px}} h2{{font-size:18px;margin:32px 0 8px;border-bottom:2px solid var(--ink);padding-bottom:4px}} h3{{font-size:15px;margin:16px 0 4px}}
.meta{{color:var(--mute)}} code{{font:12.5px "IBM Plex Mono",Consolas,monospace;background:#F1F4F8;padding:1px 4px;border-radius:3px}}
table{{width:100%;border-collapse:collapse;margin:8px 0}} th,td{{text-align:left;vertical-align:top;padding:6px 8px;border-bottom:1px solid var(--line)}}
th{{font-size:12px;color:var(--mute);font-weight:600}}
.st{{display:inline-block;min-width:44px;text-align:center;font-size:11.5px;font-weight:700;padding:1px 6px;border-radius:3px;color:#fff;background:var(--skip)}}
.st.pass{{background:var(--pass)}} .st.fail{{background:var(--fail)}} .st.warn{{background:var(--warn)}}
.hint{{color:var(--mute);font-size:12.5px;margin-top:3px}}
.verdict{{display:flex;gap:28px;align-items:baseline;margin:20px 0;padding:16px 20px;border:2px solid var(--ink)}}
.verdict b{{font-size:34px}} .statement{{background:#F1F4F8;padding:12px 16px;border-left:4px solid var(--ink)}}
pre{{font:12px/1.45 "IBM Plex Mono",Consolas,monospace;background:#F1F4F8;padding:12px;overflow:auto;max-height:420px;white-space:pre-wrap}}
</style></head><body>
<h1>MCP compatibility report: {e(server.get('name'))}</h1>
<div class="meta">Run {e(run['id'])} &middot; {e(r.get('started_at'))} &middot; {e(r.get('duration_ms'))} ms &middot; ToolMesh {e((r.get('environment') or {}).get('toolmesh'))}, MCP Python SDK {e((r.get('environment') or {}).get('mcp_sdk'))}</div>
<div class="verdict"><div><b>{e(s.get('score'))}</b>/100</div><div><b style="font-size:20px">{e(VERDICT_TEXT.get(s.get('verdict'), s.get('verdict')))}</b><br>
{e(s.get('passed'))} passed, {e(s.get('failed'))} failed, {e(s.get('warnings'))} warnings, {e(s.get('skipped'))} skipped</div></div>
{coverage_markup}
<p class="meta">Score formula: {e(s.get('score_formula') or '(earned weight / applicable non-skipped weight) * 100; pass=1, warn=0.5, fail=0')}. {e(scoring_note)}</p>
{('<h2>Weighted score by category</h2><table><tr><th>Category</th><th>Score</th><th>Earned weight</th><th>Available weight</th></tr>' + breakdown_rows + '</table>') if breakdown_rows else ''}
<p class="statement">{e(r.get('compatibility_statement'))}</p>
<h2>Server</h2>
<table><tr><th>Transport</th><td>{e(server.get('transport'))}</td></tr><tr><th>Target</th><td><code>{e(target)}</code></td></tr>
<tr><th>Server info</th><td>{e(si.get('name'))} {e(si.get('version'))}</td></tr><tr><th>Protocol</th><td>{e(r.get('protocol_version'))}</td></tr>
<tr><th>Capabilities</th><td><code>{e(json.dumps(r.get('capabilities')))}</code></td></tr>
<tr><th>Run configuration (secret values omitted)</th><td><pre>{e(json.dumps(configuration, indent=2))}</pre></td></tr></table>
<h2>Performance</h2>
<p>Startup: {e(r.get('startup_time_ms'))} ms. Successful tool-call latency: p50 {e(latency.get('p50_ms'))} ms, p95 {e(latency.get('p95_ms'))} ms ({e(latency.get('count', 0))} calls).</p>
<h2>Failures ({len(fails)})</h2>
{('<table><tr><th>Status</th><th>ID</th><th>Category</th><th>Check</th><th>Exact result</th><th>Severity / weight</th><th>Class</th></tr>' + check_rows(fails) + '</table>') if fails else '<p>No failures.</p>'}
<h2>Warnings ({len(warns)})</h2>
{('<table><tr><th>Status</th><th>ID</th><th>Category</th><th>Check</th><th>Detail</th><th>Severity / weight</th><th>Class</th></tr>' + check_rows(warns) + '</table>') if warns else '<p>No warnings.</p>'}
{cmp_html}
<h2>Tools ({len(r.get('tools') or [])})</h2>
<table><tr><th>Name</th><th>Description</th><th>Parameters</th><th>Annotations</th><th>Execution</th><th>Latency</th></tr>{''.join(tool_rows)}</table>
<h2>Resources ({len(resources)})</h2>
{('<table><tr><th>Name</th><th>URI</th><th>MIME type</th><th>Description</th></tr>' + resource_rows + '</table>') if resources else '<p>None discovered.</p>'}
<h2>Prompts ({len(prompts)})</h2>
{('<table><tr><th>Name</th><th>Description</th><th>Arguments (* required)</th></tr>' + prompt_rows + '</table>') if prompts else '<p>None discovered.</p>'}
<h2>Protocol version matrix</h2>
{('<table><tr><th>Client offered</th><th>Server answered</th><th>Result</th><th>Error</th></tr>' + vm + '</table>') if vm else '<p>Not run.</p>'}
<h2>All checks ({len(checks)})</h2>
<table><tr><th>Status</th><th>ID</th><th>Category</th><th>Check</th><th>Result</th><th>Severity / weight</th><th>Class</th></tr>{check_rows(checks)}</table>
<h2>Recommendations</h2>
{recommendations_html}
<h2>Server stderr</h2><p>Server stderr and raw tool arguments/output are omitted from exported reports to reduce accidental disclosure. Review the local run detail for diagnostics.</p>
</body></html>"""
