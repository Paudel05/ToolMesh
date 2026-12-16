"""ToolMesh test engine: drives a real MCP server through the official MCP Python SDK client."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import shutil
import sys
import tempfile
import time
import traceback
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as pkg_version
from typing import Any, Callable
from urllib.parse import urlparse

import anyio
import jsonschema
from jsonschema import Draft202012Validator

import mcp.types as types
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS, KNOWN_PROTOCOL_VERSIONS

from . import __version__
from .diagnostics import (
   
    classify,
    collect_secrets,
    exc_text,
    redact,
    redact_sensitive_fields,
    sample_from_schema,
)

try:
    SDK_VERSION = pkg_version("mcp")
except PackageNotFoundError:  # pragma: no cover
    SDK_VERSION = "unknown"

TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
UNSAFE_TOOL_NAME_RE = re.compile(
    r"(?:^|[_\-.]|(?<=[a-z0-9])(?=[A-Z]))(?:delete|remove|drop|send|pay|payment)(?:$|[_\-.]|(?=[A-Z]))",
    re.I,
)
KNOWN_CONTENT_TYPES = {"text", "image", "audio", "resource_link", "resource"}

DEFAULT_OPTIONS = {
    "execute_mode": "read_only",   # none | read_only | non_destructive | all
    "tool_args": {},               # {tool_name: {args}}
    "tool_selection": None,        # optional explicit list of tools to execute
    "negative_tests": False,       # malformed/missing/unexpected argument probes require explicit opt-in
    "repeat_tests": False,         # repeat selected tool calls only with explicit opt-in
    "unsafe_probe_consent": False,
    "version_matrix": True,
    "init_timeout": 20.0,
    "call_timeout": 15.0,
    "connect_timeout": 10.0,
    "safe_mode": True,
    "unsafe_tool_consent": False,
    "slow_threshold_ms": 5000,
}


@dataclass(frozen=True)
class CheckDefinition:
    """Registry metadata for one stable compatibility-check identifier."""

    check_id: str
    category: str
    severity: str
    weight: float


_CHECK_CATEGORIES = {
    "AUTH-001": "Authentication",
    "CFG-001": "Configuration", "CFG-002": "Configuration", "CFG-003": "Configuration",
    "CFG-004": "Configuration", "CFG-005": "Configuration", "CFG-010": "Configuration",
    "CFG-011": "Security",
    "CONN-001": "Connection", "CONN-002": "Connection", "NET-001": "Connection", "NET-002": "Connection",
    "ERR-001": "Error handling", "ERR-002": "Error handling", "ERR-003": "Error handling", "ERR-004": "Error handling",
    "EXEC-001": "Tool execution", "EXEC-002": "Tool execution", "EXEC-999": "Tool execution",
    "INIT-001": "Handshake", "INIT-002": "Handshake", "INIT-003": "Handshake",
    "INIT-004": "Handshake", "INIT-005": "Handshake",
    "PING-001": "Protocol", "STDIO-001": "Protocol", "VER-001": "Protocol",
    "PROMPT-001": "Discovery", "PROMPT-002": "Discovery", "RES-001": "Discovery", "RES-002": "Discovery",
    "TOOLS-001": "Discovery", "TOOLS-002": "Discovery",
    "SCHEMA-000": "Tool schema", "SCHEMA-001": "Tool schema",
    "STAB-001": "Stability",
}
_CRITICAL_CHECKS = {"AUTH-001", "CFG-002", "CFG-010", "CONN-001", "INIT-001", "STDIO-001"}
_HIGH_CHECKS = {"EXEC-001", "INIT-002", "NET-001", "SCHEMA-000", "SCHEMA-001", "VER-001"}
CHECK_REGISTRY = {
    check_id: CheckDefinition(
        check_id=check_id,
        category=category,
        severity="critical" if check_id in _CRITICAL_CHECKS else "high" if check_id in _HIGH_CHECKS else "medium",
        weight=3.0 if check_id in _CRITICAL_CHECKS else 2.0 if check_id in _HIGH_CHECKS else 1.0,
    )
    for check_id, category in _CHECK_CATEGORIES.items()
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dump(model: Any) -> Any:
    if model is None:
        return None
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json", by_alias=True, exclude_none=True)
    return model


def schema_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _failure_category(cid: str, failure_class: str | None, message: str) -> str:
    """Map internal failure classes to stable, user-facing diagnostic categories."""
    lower_message = message.lower()
    if cid == "CFG-002" and "not found" in lower_message:
        return "command_not_found"
    if cid == "INIT-001":
        if failure_class == "TIMEOUT":
            return "timeout"
        if failure_class == "AUTH":
            return "auth_error"
        if failure_class == "CONNECTION" and "refused" in lower_message:
            return "connection_refused"
        return "handshake_failed"
    if cid == "STDIO-001" or "invalid json-rpc" in lower_message or "non-json-rpc" in lower_message:
        return "invalid_json_rpc"
    if failure_class == "AUTH":
        return "auth_error"
    if failure_class == "TIMEOUT":
        return "timeout"
    if failure_class == "CONNECTION":
        return "connection_refused" if "refused" in lower_message else "connection_error"
    if failure_class == "CONFIG":
        return "configuration_error"
    if failure_class == "PROTOCOL":
        return "protocol_error"
    if failure_class == "SERVER_ERROR":
        return "process_crashed" if "traceback" in lower_message or "crash" in lower_message else "server_error"
    if failure_class == "TOOL_ERROR":
        return "tool_error"
    return "server_error"


def _failure_hint(diagnostic_category: str) -> str:
    """Provide a useful fallback remedy when a check has no specialized hint."""
    hints = {
        "command_not_found": "Check the executable name and PATH, or enter the full path to the server runtime.",
        "process_crashed": "Inspect the stderr excerpt for the server exception and fix the startup/runtime error.",
        "timeout": "Check whether the server is stuck or slow; increase the configured timeout if appropriate.",
        "handshake_failed": "Verify the server implements MCP initialize and supports a protocol version offered by ToolMesh.",
        "invalid_json_rpc": "Send valid MCP JSON-RPC messages only; for stdio, write logs to stderr instead of stdout.",
        "auth_error": "Provide a valid, unexpired credential with the required permissions.",
        "connection_refused": "Start the server and verify the configured host, port, and endpoint path.",
        "connection_error": "Check network reachability and confirm the configured endpoint is correct.",
        "configuration_error": "Review the server command, paths, environment variables, and connection settings.",
        "protocol_error": "Check the response against the MCP specification and the reported request details.",
        "tool_error": "Review the tool error and provide valid arguments or fix the server-side tool.",
        "server_error": "Inspect the stderr excerpt and server logs for the cause of the failure.",
    }
    return hints.get(diagnostic_category, hints["server_error"])


class Recorder:
    def __init__(self, progress: Callable[[str], None] | None):
        self.checks: list[dict] = []
        self.progress = progress or (lambda m: None)

    def add(self, cid: str, category: str, name: str, status: str, message: str = "", *,
            target: str | None = None, details: Any = None, hint: str | None = None,
            failure_class: str | None = None, duration_ms: float | None = None,
            diagnostic_category: str | None = None, stderr_excerpt: str = "") -> dict:
        definition = CHECK_REGISTRY.get(cid)
        if definition is None:
            raise ValueError(f"Check '{cid}' is not registered")
        if definition.category != category:
            raise ValueError(
                f"Check '{cid}' is registered under '{definition.category}', not '{category}'"
            )
        if status == "fail":
            diagnostic_category = diagnostic_category or _failure_category(cid, failure_class, message)
            hint = hint or _failure_hint(diagnostic_category)
            if isinstance(details, dict):
                stderr_excerpt = stderr_excerpt or str(details.get("stderr_excerpt") or details.get("server_log") or "")
        c = {"id": cid, "category": category, "name": name, "status": status, "message": message,
             "target": target, "details": details, "hint": hint, "failure_class": failure_class,
             "evidence": details, "severity": definition.severity, "weight": definition.weight,
             "diagnostic_category": diagnostic_category,
             "stderr_excerpt": stderr_excerpt[-1200:].strip(),
             "duration_ms": round(duration_ms, 1) if duration_ms is not None else None}
        self.checks.append(c)
        icon = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "skip": "SKIP", "info": "INFO"}.get(status, status)
        self.progress(f"[{icon}] {name}{' - ' + target if target else ''}{': ' + message if message and status != 'pass' else ''}")
        return c

    def fail_exc(self, cid, category, name, exc, stderr="", target=None, prefix=""):
        cl = classify(exc, stderr)
        diagnostic_category = cl["diagnostic_category"]
        if cid == "INIT-001" and diagnostic_category in ("protocol_error", "server_error"):
            diagnostic_category = "handshake_failed"
        return self.add(cid, category, name, "fail", f"{prefix}{cl['title']}: {exc_text(exc)}", target=target,
                        hint=cl["hint"], failure_class=cl["category"],
                        details={"exception": exc_text(exc), "traceback": "".join(traceback.format_exception(exc))[-3000:]},
                        diagnostic_category=diagnostic_category, stderr_excerpt=stderr[-1200:])


# --------------------------------------------------------------------------- transport

class StderrSink:
    """A real file the server's stderr is written into (required by subprocess on Windows)."""

    def __init__(self):
        self.f = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")

    def read(self) -> str:
        try:
            self.f.flush()
            self.f.seek(0)
            return self.f.read()
        except Exception:
            return ""

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


def stdout_error_text(exc: Exception) -> str:
    import re
    txt = str(exc)
    m = re.search(r"input_value='(.*?)', input_type", txt, re.S)
    if m:
        return f"non-JSON-RPC line on stdout: {m.group(1)!r}"
    return exc_text(exc)


def http_headers(cfg: dict) -> dict[str, str]:
    """Combine custom headers with the configured bearer or API-key credential."""
    headers = dict(cfg.get("headers") or {})
    token = cfg.get("auth_token")
    auth_type = cfg.get("auth_type", "none")
    if token and auth_type == "bearer":
        headers["Authorization"] = f"Bearer {token}"
    elif token and auth_type == "api_key":
        headers[cfg.get("auth_header") or "X-API-Key"] = token
    return headers


@asynccontextmanager
async def open_session(
    cfg: dict,
    stderr: StderrSink,
    stream_errors: list[str],
    timeout: float,
    connect_timeout: float | None = None,
):
    """Open an MCP session using the configured stdio or HTTP transport."""
    async def on_message(msg):
        if isinstance(msg, Exception):
            stream_errors.append(stdout_error_text(msg))

    connect_timeout = connect_timeout or timeout
    async with AsyncExitStack() as stack:
        if cfg["transport"] == "stdio":
            params = StdioServerParameters(
                command=cfg["command"], args=cfg.get("args") or [], env=cfg.get("env") or None,
                cwd=cfg.get("cwd") or None, encoding_error_handler="replace",
            )
            read, write = await stack.enter_async_context(stdio_client(params, errlog=stderr.f))
        else:
            import httpx2
            headers = http_headers(cfg)
            client_timeout = httpx2.Timeout(timeout, connect=connect_timeout, read=max(timeout, 60))
            if cfg["transport"] == "sse":
                read, write = await stack.enter_async_context(
                    sse_client(cfg["url"], headers=headers, timeout=connect_timeout,
                               sse_read_timeout=max(timeout, 60))
                )
            else:
                client = await stack.enter_async_context(
                    create_mcp_http_client(headers=headers, timeout=client_timeout)
                )
                read, write = await stack.enter_async_context(
                    streamable_http_client(cfg["url"], http_client=client)
                )
        session = ClientSession(
            read, write, read_timeout_seconds=timeout, message_handler=on_message,
            client_info=types.Implementation(name="toolmesh", version=__version__),
        )
        await stack.enter_async_context(session)
        yield session


# --------------------------------------------------------------------------- preflight

def preflight(cfg: dict, rec: Recorder) -> bool:
    """Static configuration checks. Returns False if testing cannot proceed."""
    ok = True
    t = cfg.get("transport")
    if t not in ("stdio", "http", "sse"):
        rec.add("CFG-001", "Configuration", "Transport type", "fail", f"Unknown transport '{t}'",
                failure_class="CONFIG", hint="Use 'stdio', 'http' (Streamable HTTP), or 'sse' (legacy SSE).")
        return False

    if t == "stdio":
        cmd = (cfg.get("command") or "").strip()
        if not cmd:
            rec.add("CFG-002", "Configuration", "Launch command", "fail", "No command configured", failure_class="CONFIG",
                    hint="Enter the executable, e.g. python, node, npx, uvx or a full path.")
            return False
        resolved = shutil.which(cmd) or (cmd if os.path.isfile(cmd) else None)
        if resolved:
            rec.add("CFG-002", "Configuration", "Launch command", "pass", f"'{cmd}' resolves to {resolved}")
        else:
            ok = False
            rec.add("CFG-002", "Configuration", "Launch command", "fail", f"'{cmd}' was not found on PATH or as a file",
                    failure_class="CONFIG",
                    hint="Install the runtime or use an absolute path (e.g. C:\\Python313\\python.exe). Note the server runs with a minimal environment.")
        cwd = cfg.get("cwd") or None
        if cwd and not os.path.isdir(cwd):
            ok = False
            rec.add("CFG-003", "Configuration", "Working directory", "fail", f"Directory does not exist: {cwd}",
                    failure_class="CONFIG", hint="Fix or clear the working directory.")
        elif cwd:
            rec.add("CFG-003", "Configuration", "Working directory", "pass", cwd)
        base = cwd or os.getcwd()
        for a in cfg.get("args") or []:
            if a.lower().endswith((".py", ".js", ".mjs", ".cjs", ".ts", ".exe")) and not a.startswith("-"):
                p = a if os.path.isabs(a) else os.path.join(base, a)
                if not os.path.exists(p):
                    ok = False
                    rec.add("CFG-004", "Configuration", "Server script path", "fail", f"File not found: {p}",
                            target=a, failure_class="CONFIG",
                            hint="Relative paths are resolved against the working directory. Use an absolute path or set the working directory.")
                else:
                    rec.add("CFG-004", "Configuration", "Server script path", "pass", p, target=a)
    else:
        url = (cfg.get("url") or "").strip()
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.netloc:
            rec.add("CFG-010", "Configuration", "Server URL", "fail", f"Invalid URL '{url}'", failure_class="CONFIG",
                    hint="Use a full URL such as http://127.0.0.1:8000/mcp")
            return False
        rec.add("CFG-010", "Configuration", "Server URL", "pass", url)
        if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
            rec.add("CFG-011", "Security", "Transport encryption", "warn",
                    "Remote server over plain HTTP - credentials would be sent unencrypted", failure_class="CONFIG",
                    hint="Use HTTPS for any non-local server.")

    empty = [k for k, v in (cfg.get("env") or {}).items() if not str(v).strip()]
    if empty:
        rec.add("CFG-005", "Configuration", "Environment variables", "warn", f"Empty values: {', '.join(empty)}",
                failure_class="CONFIG", hint="Empty variables usually mean a missing API key or setting.")
    return ok


async def http_probe(cfg: dict, rec: Recorder, timeout: float) -> bool:
    """Raw HTTP probe of the Streamable HTTP endpoint to diagnose auth / routing problems precisely."""
    import httpx2
    body = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": HANDSHAKE_PROTOCOL_VERSIONS[-1], "capabilities": {},
                       "clientInfo": {"name": "toolmesh-probe", "version": __version__}}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
           **http_headers(cfg)}
    t0 = time.perf_counter()
    try:
        async with httpx2.AsyncClient(timeout=timeout) as c:
            r = await c.post(cfg["url"], json=body, headers=headers)
            dt = (time.perf_counter() - t0) * 1000
            sid = r.headers.get("mcp-session-id")
            if sid:
                try:
                    await c.delete(cfg["url"], headers={**headers, "mcp-session-id": sid})
                except Exception:
                    pass
    except Exception as e:
        rec.fail_exc("NET-001", "Connection", "HTTP endpoint reachable", e)
        return False

    status = r.status_code
    www = r.headers.get("www-authenticate")
    details = {"status": status, "content_type": r.headers.get("content-type"), "www_authenticate": www,
               "body_preview": r.text[:500]}
    if status in (401, 403):
        hint = "Add an 'Authorization: Bearer <token>' header (or the header your server expects) in the server configuration."
        if www and "resource_metadata" in www:
            hint = ("Server requires OAuth 2.1 (Protected Resource Metadata advertised in WWW-Authenticate). "
                    "Obtain a token from the authorization server and add it as an Authorization header. "
                    "Interactive OAuth flows are not run by ToolMesh in this version.")
        rec.add("AUTH-001", "Authentication", "HTTP authentication", "fail",
                f"Server rejected the request with HTTP {status}" + (f" (WWW-Authenticate: {www})" if www else ""),
                failure_class="AUTH", hint=hint, details=details, duration_ms=dt)
        return False
    if status == 404:
        rec.add("NET-002", "Connection", "MCP endpoint path", "fail", "HTTP 404 - no MCP endpoint at this path",
                failure_class="CONFIG", details=details,
                hint="Check the path. Common endpoints are /mcp (Streamable HTTP). Legacy SSE servers (/sse) are not supported in this version.")
        return False
    if status in (405, 406, 415):
        rec.add("NET-002", "Connection", "MCP endpoint path", "fail",
                f"HTTP {status} - endpoint does not accept Streamable HTTP POST", failure_class="PROTOCOL", details=details,
                hint="This may be a legacy HTTP+SSE server or a non-MCP URL. ToolMesh tests the Streamable HTTP transport.")
        return False
    if status >= 500:
        rec.add("NET-002", "Connection", "MCP endpoint path", "fail", f"HTTP {status} server error on initialize",
                failure_class="SERVER_ERROR", details=details, hint="Check the server logs.")
        return False
    if status >= 400:
        rec.add("NET-002", "Connection", "MCP endpoint path", "fail", f"HTTP {status} on initialize",
                failure_class="PROTOCOL", details=details)
        return False
    rec.add("NET-001", "Connection", "HTTP endpoint reachable", "pass", f"HTTP {status} in {dt:.0f} ms", duration_ms=dt)
    if cfg.get("headers"):
        rec.add("AUTH-001", "Authentication", "HTTP authentication", "pass", "Configured credentials accepted")
    return True


# --------------------------------------------------------------------------- validation helpers

def validate_schema_doc(schema: Any) -> str | None:
    try:
        Draft202012Validator.check_schema(schema)
        return None
    except jsonschema.SchemaError as e:
        return f"{e.message} (at /{'/'.join(str(p) for p in e.absolute_path)})"


def validate_instance(schema: dict, instance: Any) -> list[str]:
    try:
        v = Draft202012Validator(schema)
        errs = sorted(v.iter_errors(instance), key=lambda e: list(e.absolute_path))
        return [f"{'/' + '/'.join(str(p) for p in e.absolute_path) if e.absolute_path else '(root)'}: {e.message}" for e in errs[:10]]
    except Exception as e:  # invalid schema
        return [f"schema could not be applied: {e}"]


def validate_content_blocks(content: list[dict]) -> list[str]:
    problems = []
    for i, b in enumerate(content):
        t = b.get("type")
        if t not in KNOWN_CONTENT_TYPES:
            problems.append(f"content[{i}]: unknown content type '{t}'")
        elif t == "text" and not isinstance(b.get("text"), str):
            problems.append(f"content[{i}]: text block without string 'text'")
        elif t in ("image", "audio"):
            if not b.get("data") or not b.get("mimeType"):
                problems.append(f"content[{i}]: {t} block missing 'data' or 'mimeType'")
        elif t == "resource_link" and not b.get("uri"):
            problems.append(f"content[{i}]: resource_link without 'uri'")
        elif t == "resource" and not isinstance(b.get("resource"), dict):
            problems.append(f"content[{i}]: embedded resource without 'resource' object")
    return problems


def root_cause_line(log: str) -> str:
    import re
    lines = [line.strip() for line in log.splitlines()]
    flattened = " ".join(line for line in lines if line)
    for marker in ("Error executing tool", "Traceback (most recent call last):"):
        start = flattened.find(marker)
        if start >= 0:
            quoted = start > 0 and flattened[start - 1] in ("'", '"')
            root = flattened[start:]
            if quoted and root.endswith(flattened[start - 1]):
                root = root[:-1]
            return root
    exception = re.search(r"\b[\w.]+(?:Error|Exception):", flattened)
    if exception:
        return flattened[exception.start():]
    hits = [
        line
        for line in lines
        if re.match(r"^[\w.]+(Error|Exception|Exit)\b.*", line)
        and "UnexpectedToolError" not in line
        and "ToolError" not in line.split(":")[0]
    ]
    return hits[0] if hits else (lines[-1] if lines else "")


def preview_content(content: list[dict], structured: Any) -> str:
    parts = []
    for b in content[:5]:
        if b.get("type") == "text":
            parts.append(b.get("text", ""))
        else:
            parts.append(f"<{b.get('type')} {b.get('mimeType') or b.get('uri') or ''}>")
    txt = "\n".join(parts)
    if not txt and structured is not None:
        txt = json.dumps(structured)[:2000]
    return txt[:2000]


def execution_decision(tool: dict, opts: dict) -> tuple[bool, str]:
    name = tool["name"]
    ann = tool.get("annotations") or {}
    sel = opts.get("tool_selection")
    mode = opts.get("execute_mode", "read_only")
    if mode == "none":
        return False, "tool execution disabled for this run"
    unsafe = ann.get("destructiveHint") is True or UNSAFE_TOOL_NAME_RE.search(name) is not None
    if unsafe and (
        mode != "all"
        or opts.get("safe_mode", True)
        or opts.get("unsafe_tool_consent") is not True
    ):
        return False, "potentially destructive tool requires All tools mode, safe mode off, and explicit unsafe-tool consent"
    if mode == "read_only" and ann.get("readOnlyHint") is not True:
        return False, "not annotated readOnlyHint=true (choose 'non-destructive' or 'all tools')"
    if sel is not None and name not in sel:
        return False, "not selected for execution"
    return True, ""


def latency_summary(executions: list[dict]) -> dict[str, float | int | None]:
    """Summarize successful tool-call latencies using nearest-rank percentiles."""
    values = sorted(
        float(entry["latency_ms"])
        for entry in executions
        if entry.get("status") in ("pass", "warn") and entry.get("latency_ms") is not None
    )
    if not values:
        return {"count": 0, "p50_ms": None, "p95_ms": None}

    def percentile(rank: float) -> float:
        index = max(0, math.ceil(rank * len(values)) - 1)
        return round(values[index], 1)

    return {"count": len(values), "p50_ms": percentile(0.5), "p95_ms": percentile(0.95)}


# --------------------------------------------------------------------------- main suite

async def run_suite(cfg: dict, options: dict | None = None, progress: Callable[[str], None] | None = None) -> dict:
    opts = {**DEFAULT_OPTIONS, **(options or {})}
    secrets = collect_secrets(cfg, opts)
    rec = Recorder(lambda m: progress(redact(m, secrets)) if progress else None)
    started = time.perf_counter()
    result: dict[str, Any] = {
        "started_at": now_iso(), "options": opts,
        "environment": {"toolmesh": __version__, "mcp_sdk": SDK_VERSION, "python": sys.version.split()[0],
                        "platform": platform.platform(), "client_protocol_offer": HANDSHAKE_PROTOCOL_VERSIONS[-1]},
        "server_info": None, "protocol_version": None, "capabilities": None, "instructions": None,
        "tools": [], "resources": [], "prompts": [], "tool_executions": [], "version_matrix": [],
    }
    stderr = StderrSink()
    stream_errors: list[str] = []
    fatal = False

    rec.progress(f"ToolMesh {__version__} - MCP SDK {SDK_VERSION} - transport {cfg.get('transport')}")
    if not preflight(cfg, rec):
        fatal = True
    elif cfg["transport"] == "http":
        if not await http_probe(cfg, rec, opts.get("connect_timeout", opts["init_timeout"])):
            fatal = True

    if not fatal:
        try:
            await _main_session(cfg, opts, rec, result, stderr, stream_errors)
        except BaseException as e:  # noqa: BLE001 - we report everything
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            se = stderr.read()
            if not any(c["status"] == "fail" and c["category"] in ("Connection", "Handshake") for c in rec.checks):
                rec.fail_exc("CONN-001", "Connection", "Session", e, se)
            fatal = True

    if not fatal and opts.get("version_matrix"):
        await _version_matrix(cfg, opts, rec, result, stream_errors)
    elif not fatal:
        rec.add("VER-001", "Protocol", "Protocol version negotiation", "skip",
                "Protocol version matrix disabled for this run",
                hint="Enable the version matrix to test each protocol revision supported by this client.")

    se = stderr.read()
    stderr.close()
    if cfg["transport"] == "stdio" and not fatal:
        if stream_errors:
            rec.add("STDIO-001", "Protocol", "Clean stdout (JSON-RPC only)", "fail",
                    f"{len(stream_errors)} invalid message(s) on stdout: {stream_errors[0][:300]}",
                    failure_class="PROTOCOL", details={"errors": stream_errors[:10]},
                    hint="stdio servers must write ONLY JSON-RPC messages to stdout. Send logs/print() output to stderr. "
                         "Clients like desktop apps may disconnect or ignore the server when this happens.")
        else:
            rec.add("STDIO-001", "Protocol", "Clean stdout (JSON-RPC only)", "pass", "No non-protocol output detected")

    result["stderr_tail"] = se[-8000:]
    result["checks"] = rec.checks
    result["finished_at"] = now_iso()
    result["duration_ms"] = round((time.perf_counter() - started) * 1000)
    result["latency_summary"] = latency_summary(result["tool_executions"])
    result["summary"] = summarize(rec.checks, fatal)
    result["compatibility_statement"] = compatibility_statement(result)
    safe_result = redact(result, secrets)
    safe_result["options"]["tool_args"] = redact_sensitive_fields(opts.get("tool_args") or {})
    for execution in safe_result["tool_executions"]:
        if "args" in execution:
            execution["args"] = redact_sensitive_fields(execution["args"])
    for check in safe_result["checks"]:
        details = check.get("details")
        if isinstance(details, dict) and "arguments" in details:
            details["arguments"] = redact_sensitive_fields(details["arguments"])
    return safe_result


async def _main_session(cfg, opts, rec: Recorder, result: dict, stderr: StderrSink, stream_errors: list[str]):
    t0 = time.perf_counter()
    state = {"connected": False, "init_failed": False}
    try:
        async with open_session(
            cfg, stderr, stream_errors, opts["call_timeout"], opts.get("connect_timeout")
        ) as session:
            state["connected"] = True
            rec.add("CONN-001", "Connection", "Transport established", "pass",
                    "Process spawned" if cfg["transport"] == "stdio" else "HTTP stream opened",
                    duration_ms=(time.perf_counter() - t0) * 1000)
            t1 = time.perf_counter()
            try:
                with anyio.fail_after(opts["init_timeout"]):
                    init = await session.initialize()
                result["startup_time_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            except BaseException as e:
                state["init_failed"] = True
                await anyio.sleep(0.5)  # let stderr flush
                rec.fail_exc("INIT-001", "Handshake", "Initialize handshake", e, stderr.read())
                if stream_errors:
                    rec.add("STDIO-001", "Protocol", "Clean stdout (JSON-RPC only)", "fail",
                            f"Non-JSON output on stdout: {stream_errors[0][:300]}", failure_class="PROTOCOL",
                            hint="stdio servers must write only JSON-RPC to stdout; move logging to stderr.")
                raise
            await _session_tests(session, init, opts, rec, result, stderr, t1)
        rec.add("CONN-002", "Connection", "Clean shutdown", "pass", "Client session closed cleanly")
    except BaseException as e:
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        if not state["connected"]:
            await anyio.sleep(0.3)
            rec.fail_exc("CONN-001", "Connection", "Transport established", e, stderr.read())
            raise
        if state["init_failed"]:
            raise
        # errors during teardown after tests ran are reported but not fatal
        rec.add("CONN-002", "Connection", "Clean shutdown", "warn", exc_text(e)[:300],
                hint="The server did not shut down cleanly when the client closed the connection.")


async def _session_tests(session: ClientSession, init, opts, rec: Recorder, result, stderr: StderrSink, t1: float):
    dt = (time.perf_counter() - t1) * 1000
    pv = init.protocol_version
    result["protocol_version"] = pv
    result["server_info"] = dump(init.server_info)
    caps = dump(init.capabilities) or {}
    result["capabilities"] = caps
    result["instructions"] = init.instructions
    rec.add("INIT-001", "Handshake", "Initialize handshake", "pass", f"Completed in {dt:.0f} ms", duration_ms=dt)

    if pv in KNOWN_PROTOCOL_VERSIONS:
        rec.add("INIT-002", "Handshake", "Protocol version negotiated", "pass", f"{pv}")
    else:
        rec.add("INIT-002", "Handshake", "Protocol version negotiated", "fail", f"Unknown protocol version '{pv}'",
                failure_class="PROTOCOL", hint=f"Known versions: {', '.join(KNOWN_PROTOCOL_VERSIONS)}")
    if pv != HANDSHAKE_PROTOCOL_VERSIONS[-1]:
        rec.add("INIT-003", "Handshake", "Latest protocol revision", "warn",
                f"Server answered {pv} when offered {HANDSHAKE_PROTOCOL_VERSIONS[-1]}",
                hint="Valid per spec, but newer clients may require features of newer revisions. Consider upgrading your MCP SDK.")
    else:
        rec.add("INIT-003", "Handshake", "Latest protocol revision", "pass", pv)

    si = result["server_info"] or {}
    if si.get("name") and si.get("version"):
        rec.add("INIT-004", "Handshake", "Server identity (serverInfo)", "pass", f"{si['name']} {si['version']}")
    else:
        rec.add("INIT-004", "Handshake", "Server identity (serverInfo)", "warn", "serverInfo name or version missing",
                hint="Set name and version so clients and logs can identify the server.")
    declared = [k for k in ("tools", "resources", "prompts", "logging", "completions") if k in caps]
    rec.add("INIT-005", "Handshake", "Capabilities declared", "pass" if declared else "warn",
            ", ".join(declared) if declared else "No capabilities declared", details=caps)

    # ping
    t = time.perf_counter()
    try:
        await session.send_ping()
        rec.add("PING-001", "Protocol", "Ping", "pass", duration_ms=(time.perf_counter() - t) * 1000)
    except BaseException as e:
        rec.fail_exc("PING-001", "Protocol", "Ping", e, stderr.read())

    # tools/list with pagination
    tools: list[dict] = []
    if "tools" in caps:
        t = time.perf_counter()
        try:
            tools, pages, truncated = await _all_pages(session.list_tools, "tools")
            status = "warn" if truncated else "pass"
            message = f"{len(tools)} tool(s) in {pages} page(s)"
            if truncated:
                message += " (stopped after the 50-page safety limit)"
            rec.add("TOOLS-001", "Discovery", "tools/list", status, message,
                    duration_ms=(time.perf_counter() - t) * 1000)
        except BaseException as e:
            rec.fail_exc("TOOLS-001", "Discovery", "tools/list", e, stderr.read())
    else:
        try:
            tools, pages, truncated = await _all_pages(session.list_tools, "tools")
            if tools:
                rec.add("TOOLS-001", "Discovery", "tools/list", "warn",
                        "Server returned tools but did not declare the 'tools' capability",
                        hint="Declare capabilities.tools in initialize; strict clients will never call tools/list.")
                if truncated:
                    rec.add("TOOLS-002", "Discovery", "tools/list pagination", "warn",
                            "Stopped after the 50-page safety limit; some tools were not inspected.")
            else:
                rec.add("TOOLS-001", "Discovery", "tools/list", "skip",
                        "Capability not declared and no tools were returned")
        except BaseException:
            rec.add("TOOLS-001", "Discovery", "tools/list", "skip", "Server does not declare the tools capability")

    for tl in tools:
        tl["schema_hash"] = schema_hash({"i": tl.get("inputSchema"), "o": tl.get("outputSchema")})
    result["tools"] = tools
    _check_tool_definitions(tools, rec)

    # resources & prompts
    await _check_resources(session, caps, rec, result, stderr)
    await _check_prompts(session, caps, rec, result, stderr)

    # negative: unknown tool must not succeed
    if tools or "tools" in caps:
        bogus = "toolmesh_nonexistent_tool_7f3a"
        try:
            r = await session.send_request(
                types.CallToolRequest(params=types.CallToolRequestParams(name=bogus, arguments={})),
                types.CallToolResult)
            if r.is_error:
                rec.add("ERR-001", "Error handling", "Unknown tool rejected", "pass", "Returned isError=true")
            else:
                rec.add("ERR-001", "Error handling", "Unknown tool rejected", "fail",
                        "Calling a non-existent tool returned success", failure_class="PROTOCOL",
                        hint="Return a JSON-RPC error (or isError result) for unknown tool names.")
        except BaseException as e:
            from mcp import MCPError
            leaf = e
            if isinstance(e, BaseExceptionGroup):
                from .diagnostics import unwrap
                leaf = unwrap(e)
            if isinstance(leaf, MCPError):
                rec.add("ERR-001", "Error handling", "Unknown tool rejected", "pass", f"JSON-RPC error {leaf.code}: {leaf.message}")
            else:
                rec.fail_exc("ERR-001", "Error handling", "Unknown tool rejected", e, stderr.read())

    # tool execution
    await _execute_tools(session, tools, opts, rec, result, stderr)
    if tools:
        rec.add("STAB-001", "Stability", "Repeated tool execution", "skip",
                "Not run automatically because repeating tools can repeat side effects",
                hint="Use an isolated test server and run selected tools repeatedly to assess stability.")


def _check_tool_definitions(tools: list[dict], rec: Recorder):
    names = [t.get("name", "") for t in tools]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        rec.add("SCHEMA-000", "Tool schema", "Unique tool names", "fail", f"Duplicate names: {', '.join(sorted(dupes))}",
                failure_class="PROTOCOL", hint="Tool names must be unique within a server.")
    for tl in tools:
        n = tl.get("name", "")
        problems, warnings = [], []
        if not TOOL_NAME_RE.match(n):
            warnings.append("name should be 1-128 chars of A-Z a-z 0-9 _ - . (some clients reject other characters)")
        description = (tl.get("description") or "").strip()
        if not description:
            warnings.append("missing description (models rely on it to choose the tool)")
        elif len(description) < 20:
            warnings.append("description is very short; explain the tool's purpose, inputs, and side effects")
        ins = tl.get("inputSchema")
        if not isinstance(ins, dict):
            problems.append("inputSchema missing or not an object")
        else:
            if ins.get("type") != "object":
                problems.append(f"inputSchema.type must be 'object' (got {ins.get('type')!r})")
            err = validate_schema_doc(ins)
            if err:
                problems.append(f"inputSchema is not valid JSON Schema: {err}")
            req = ins.get("required") or []
            props = ins.get("properties") or {}
            missing = [r for r in req if r not in props]
            if missing:
                problems.append(f"required lists undefined properties: {missing}")
            undocumented = [k for k, v in props.items() if isinstance(v, dict) and not v.get("description")]
            if undocumented and len(props) > 0:
                warnings.append(f"parameters without description: {', '.join(undocumented[:8])}")
        outs = tl.get("outputSchema")
        if outs is not None:
            if not isinstance(outs, dict) or outs.get("type") != "object":
                warnings.append("outputSchema.type should be 'object' for revisions before 2026-07-28")
            err = validate_schema_doc(outs)
            if err:
                problems.append(f"outputSchema is not valid JSON Schema: {err}")
        if problems:
            rec.add("SCHEMA-001", "Tool schema", "Tool definition", "fail", "; ".join(problems), target=n,
                    failure_class="PROTOCOL", details={"warnings": warnings, "inputSchema": ins},
                    hint="Fix the tool's input/output JSON Schema.")
        elif warnings:
            # description quality issues are warnings
            rec.add("SCHEMA-001", "Tool schema", "Tool definition", "warn", "; ".join(warnings), target=n)
        else:
            rec.add("SCHEMA-001", "Tool schema", "Tool definition", "pass", "Valid name and JSON Schema", target=n)


async def _check_resources(session, caps, rec, result, stderr):
    if "resources" not in caps:
        rec.add("RES-001", "Discovery", "resources/list", "skip", "Capability not declared")
        return
    try:
        items, pages, truncated = await _all_pages(session.list_resources, "resources")
        result["resources"] = items
        status = "warn" if truncated else "pass"
        message = f"{len(items)} resource(s) in {pages} page(s)"
        if truncated:
            message += " (stopped after the 50-page safety limit)"
        rec.add("RES-001", "Discovery", "resources/list", status, message)
        if items:
            uri = items[0]["uri"]
            try:
                rr = await session.read_resource(uri)
                n = len(rr.contents)
                rec.add("RES-002", "Discovery", "resources/read", "pass" if n else "warn",
                        f"{n} content item(s)", target=uri)
            except BaseException as e:
                rec.fail_exc("RES-002", "Discovery", "resources/read", e, stderr.read(), target=uri)
    except BaseException as e:
        rec.fail_exc("RES-001", "Discovery", "resources/list", e, stderr.read())


async def _check_prompts(session, caps, rec, result, stderr):
    if "prompts" not in caps:
        rec.add("PROMPT-001", "Discovery", "prompts/list", "skip", "Capability not declared")
        return
    try:
        items, pages, truncated = await _all_pages(session.list_prompts, "prompts")
        result["prompts"] = items
        status = "warn" if truncated else "pass"
        message = f"{len(items)} prompt(s) in {pages} page(s)"
        if truncated:
            message += " (stopped after the 50-page safety limit)"
        rec.add("PROMPT-001", "Discovery", "prompts/list", status, message)
        target = next((p for p in items if not any(a.get("required") for a in (p.get("arguments") or []))), None)
        if target:
            try:
                g = await session.get_prompt(target["name"], {})
                rec.add("PROMPT-002", "Discovery", "prompts/get", "pass", f"{len(g.messages)} message(s)", target=target["name"])
            except BaseException as e:
                rec.fail_exc("PROMPT-002", "Discovery", "prompts/get", e, stderr.read(), target=target["name"])
    except BaseException as e:
        rec.fail_exc("PROMPT-001", "Discovery", "prompts/list", e, stderr.read())


async def _all_pages(list_method, field: str, max_pages: int = 50) -> tuple[list[dict], int, bool]:
    items = []
    cursor = None
    for pages in range(1, max_pages + 1):
        params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
        response = await list_method(params=params)
        items.extend(dump(item) for item in getattr(response, field))
        cursor = response.next_cursor
        if not cursor:
            return items, pages, False
    return items, max_pages, bool(cursor)


async def _call_raw(session, name, args, timeout):
    with anyio.fail_after(timeout):
        return await session.send_request(
            types.CallToolRequest(params=types.CallToolRequestParams(name=name, arguments=args)),
            types.CallToolResult)


def _record_unexecuted_tool_checks(name: str, input_schema: dict, reason: str, rec: Recorder,
                                   record_execution: bool = True):
    if record_execution:
        rec.add("EXEC-001", "Tool execution", "Tool call", "skip", reason, target=name)
    if input_schema.get("required"):
        rec.add("ERR-002", "Error handling", "Missing required arguments rejected", "skip",
                "Tool was not executed under the selected mode or could not be reached", target=name)
    rec.add("ERR-003", "Error handling", "Invalid arguments rejected", "skip",
            "Negative-input probes are disabled by default",
            target=name,
            hint="Enable advanced probes only against isolated test servers and select the exact tools to probe.")
    rec.add("ERR-004", "Error handling", "Unexpected arguments rejected", "skip",
            "Negative-input probes are disabled by default",
            target=name,
            hint="Enable advanced probes only against isolated test servers and select the exact tools to probe.")
    rec.add("STAB-001", "Stability", "Repeated tool execution", "skip",
            "Repeatability probes are disabled by default", target=name,
            hint="Enable repeat probes only against isolated test servers and select the exact tools to repeat.")


def _invalid_probe_arguments(input_schema: dict, args: dict) -> dict | None:
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        return None
    candidates = (0, "toolmesh-invalid", None, False, [], {})
    for name, property_schema in properties.items():
        if not isinstance(property_schema, dict):
            continue
        for value in candidates:
            if not validate_instance(property_schema, value):
                continue
            probe = dict(args)
            probe[name] = value
            if validate_instance(input_schema, probe):
                return probe
    return None


async def _record_rejection_probe(session, name: str, args: dict, check_id: str, check_name: str,
                                  rec: Recorder, stderr: StderrSink, timeout: float):
    from mcp import MCPError
    from .diagnostics import unwrap

    try:
        response = await _call_raw(session, name, args, timeout)
        if response.is_error:
            rec.add(check_id, "Error handling", check_name, "pass", "Server returned isError=true", target=name)
        else:
            rec.add(check_id, "Error handling", check_name, "fail",
                    "Server accepted arguments that violate the declared input schema", target=name,
                    failure_class="PROTOCOL",
                    hint="Validate tool arguments against inputSchema and reject invalid input with isError=true.")
    except BaseException as error:
        if isinstance(unwrap(error), MCPError):
            rec.add(check_id, "Error handling", check_name, "pass",
                    "Server rejected the call with a JSON-RPC error", target=name)
        else:
            rec.fail_exc(check_id, "Error handling", check_name, error, stderr.read(), target=name)


async def _check_negative_inputs(session, tool: dict, input_schema: dict, args: dict, required: list,
                                opts: dict, rec: Recorder, stderr: StderrSink, executable: bool):
    name = tool["name"]
    if not opts.get("negative_tests"):
        reason = "Negative-input probes are disabled by default"
        if required:
            rec.add("ERR-002", "Error handling", "Missing required arguments rejected", "skip",
                    reason, target=name,
                    hint="Enable advanced probes only against an isolated test server.")
        else:
            rec.add("ERR-002", "Error handling", "Missing required arguments rejected", "skip",
                    "Tool schema declares no required arguments", target=name)
        rec.add("ERR-003", "Error handling", "Invalid arguments rejected", "skip", reason, target=name,
                hint="Enable advanced probes only against an isolated test server.")
        rec.add("ERR-004", "Error handling", "Unexpected arguments rejected", "skip", reason, target=name,
                hint="Enable advanced probes only against an isolated test server.")
        return

    if not executable:
        reason = "Skipped because the baseline tool call did not complete successfully"
        for check_id, check_name in (
            ("ERR-002", "Missing required arguments rejected"),
            ("ERR-003", "Invalid arguments rejected"),
            ("ERR-004", "Unexpected arguments rejected"),
        ):
            rec.add(check_id, "Error handling", check_name, "skip", reason, target=name)
        return

    if required:
        await _record_rejection_probe(
            session, name, {}, "ERR-002", "Missing required arguments rejected", rec, stderr,
            opts["call_timeout"],
        )
    else:
        rec.add("ERR-002", "Error handling", "Missing required arguments rejected", "skip",
                "Tool schema declares no required arguments", target=name)

    if validate_instance(input_schema, args):
        invalid_args = None
    else:
        invalid_args = _invalid_probe_arguments(input_schema, args)
    if invalid_args is None:
        rec.add("ERR-003", "Error handling", "Invalid arguments rejected", "skip",
                "No schema-invalid value could be generated for this tool", target=name)
    else:
        await _record_rejection_probe(
            session, name, invalid_args, "ERR-003", "Invalid arguments rejected", rec, stderr,
            opts["call_timeout"],
        )

    properties = input_schema.get("properties")
    if input_schema.get("additionalProperties") is not False:
        rec.add("ERR-004", "Error handling", "Unexpected arguments rejected", "skip",
                "inputSchema permits additional properties", target=name)
    elif input_schema.get("patternProperties"):
        rec.add("ERR-004", "Error handling", "Unexpected arguments rejected", "skip",
                "patternProperties makes a safe unexpected-property probe ambiguous", target=name)
    elif not isinstance(properties, dict) or validate_instance(input_schema, args):
        rec.add("ERR-004", "Error handling", "Unexpected arguments rejected", "skip",
                "No valid baseline arguments are available for this probe", target=name)
    else:
        unexpected_args = dict(args)
        unexpected_name = "__toolmesh_unexpected_property__"
        while unexpected_name in properties:
            unexpected_name += "_"
        unexpected_args[unexpected_name] = "toolmesh-probe"
        await _record_rejection_probe(
            session, name, unexpected_args, "ERR-004", "Unexpected arguments rejected", rec, stderr,
            opts["call_timeout"],
        )


async def _check_repeated_execution(session, tool: dict, entry: dict, opts: dict, rec: Recorder,
                                   stderr: StderrSink):
    name = tool["name"]
    if not opts.get("repeat_tests"):
        rec.add("STAB-001", "Stability", "Repeated tool execution", "skip",
                "Repeatability probes are disabled by default", target=name,
                hint="Enable repeat probes only against an isolated test server.")
        return
    if entry.get("status") not in ("pass", "warn"):
        rec.add("STAB-001", "Stability", "Repeated tool execution", "skip",
                "Skipped because the baseline tool call did not complete successfully", target=name)
        return

    started = time.perf_counter()
    try:
        repeated = await _call_raw(session, name, entry["args"], opts["call_timeout"])
        latency = (time.perf_counter() - started) * 1000
        repeated_dump = dump(repeated)
        content = repeated_dump.get("content") or []
        structured = repeated_dump.get("structuredContent")
        problems = validate_content_blocks(content)
        output_schema = tool.get("outputSchema")
        if output_schema and not repeated.is_error:
            if structured is None:
                problems.append("tool declares outputSchema but returned no structuredContent")
            else:
                problems += [f"structuredContent {problem}" for problem in validate_instance(output_schema, structured)]
        if not content and structured is None and not repeated.is_error:
            problems.append("result has no content and no structuredContent")

        repeated_types = [block.get("type") for block in content]
        same_shape = (
            bool(repeated.is_error) == entry.get("is_error")
            and repeated_types == entry.get("content_types")
            and (structured is not None) == entry.get("has_structured")
        )
        if repeated.is_error or problems or not same_shape:
            details = "; ".join(problems) or (
                "repeated call changed its error state or output shape" if not same_shape
                else "repeated call returned isError=true"
            )
            rec.add("STAB-001", "Stability", "Repeated tool execution", "fail", details[:500],
                    target=name, failure_class="PROTOCOL", duration_ms=latency)
        else:
            slow = latency > opts["slow_threshold_ms"]
            rec.add("STAB-001", "Stability", "Repeated tool execution", "warn" if slow else "pass",
                    f"Repeated call returned a valid, shape-consistent response in {latency:.0f} ms",
                    target=name, duration_ms=latency,
                    hint="Repeated call exceeded the configured slow threshold." if slow else None)
        entry["repeat_latency_ms"] = round(latency, 1)
    except BaseException as error:
        rec.fail_exc("STAB-001", "Stability", "Repeated tool execution", error, stderr.read(), target=name)


async def _execute_tools(session, tools, opts, rec: Recorder, result, stderr: StderrSink):
    from mcp import MCPError
    from .diagnostics import unwrap
    custom = opts.get("tool_args") or {}
    selected = opts.get("tool_selection")
    if selected is not None:
        discovered = {tool["name"] for tool in tools}
        missing = sorted(set(selected) - discovered)
        if missing:
            rec.add("EXEC-002", "Tool execution", "Selected tools discovered", "fail",
                    f"Selected tool(s) were not discovered: {', '.join(missing)}",
                    failure_class="CONFIG",
                    hint="Refresh discovery and use exact tool names returned by the server.")
    for index, tl in enumerate(tools):
        name = tl["name"]
        schema = tl.get("inputSchema")
        ins = schema if isinstance(schema, dict) else {"type": "object"}
        req = ins.get("required") or []
        run_it, reason = execution_decision(tl, opts)
        entry: dict[str, Any] = {"tool": name, "status": "skip", "skipped_reason": reason or None}
        if not run_it:
            result["tool_executions"].append(entry)
            _record_unexecuted_tool_checks(name, ins, reason, rec)
            continue
        if name in custom and isinstance(custom[name], dict):
            args, source = custom[name], "custom"
        else:
            args, source = sample_from_schema(ins) or {}, "generated"
        entry.update(args=args, args_source=source)
        arg_errs = validate_instance(ins, args) if isinstance(ins, dict) else []
        if arg_errs:
            entry["arg_warnings"] = arg_errs

        log_off = len(stderr.read())
        t = time.perf_counter()
        try:
            r = await _call_raw(session, name, args, opts["call_timeout"])
            await anyio.sleep(0.05)
            server_log = stderr.read()[log_off:][-3000:]
            if server_log.strip():
                entry["server_log"] = server_log
            lat = (time.perf_counter() - t) * 1000
            rd = dump(r)
            content = rd.get("content") or []
            structured = rd.get("structuredContent")
            entry.update(latency_ms=round(lat, 1), is_error=bool(r.is_error),
                         content_types=[b.get("type") for b in content], has_structured=structured is not None,
                         output_preview=preview_content(content, structured))
            problems = validate_content_blocks(content)
            outs = tl.get("outputSchema")
            if outs and not r.is_error:
                if structured is None:
                    problems.append("tool declares outputSchema but returned no structuredContent")
                else:
                    problems += [f"structuredContent {e}" for e in validate_instance(outs, structured)]
            if not content and structured is None and not r.is_error:
                problems.append("result has no content and no structuredContent")
            entry["validation_errors"] = problems

            if r.is_error:
                cl = classify(None, server_log, entry["output_preview"])
                entry["status"] = "fail"
                entry["failure_class"] = cl["category"] if cl["category"] in ("AUTH", "CONFIG", "TIMEOUT") else "TOOL_ERROR"
                hint = cl["hint"] if entry["failure_class"] != "TOOL_ERROR" else (
                    "The tool reported an error. If the generated arguments are unrealistic, provide custom arguments for this tool and re-run.")
                rec.add("EXEC-001", "Tool execution", "Tool call", "fail",
                        f"isError=true ({source} args)", target=name,
                        failure_class=entry["failure_class"], hint=hint, duration_ms=lat,
                        details={"arguments": args, "result": rd, "server_log": server_log or None})
                if server_log and entry["output_preview"].strip().startswith("Error executing tool"):
                    entry["note"] = "Server hid the exception from the client; cause recovered from server stderr."
                    root_cause = root_cause_line(server_log)
                    if len(root_cause) < 40 and entry["output_preview"].strip():
                        root_cause = entry["output_preview"].strip()
                    rec.checks[-1]["message"] += f"  | root cause (server log): {root_cause}"
            elif problems:
                entry["status"] = "fail"
                entry["failure_class"] = "PROTOCOL"
                rec.add("EXEC-001", "Tool execution", "Tool call", "fail", "; ".join(problems)[:500], target=name,
                        failure_class="PROTOCOL", duration_ms=lat, details={"arguments": args, "result": rd},
                        hint="The response does not match the tool's declared contract / MCP content rules.")
            else:
                slow = lat > opts["slow_threshold_ms"]
                entry["status"] = "warn" if slow else "pass"
                rec.add("EXEC-001", "Tool execution", "Tool call", entry["status"],
                        f"{'SLOW ' if slow else ''}{lat:.0f} ms, content: {', '.join(entry['content_types']) or 'none'}"
                        f"{', structured output valid' if outs else ''}", target=name, duration_ms=lat,
                        details={"arguments": args, "result": rd},
                        hint="Responses slower than the threshold can hit client timeouts." if slow else None)
        except BaseException as e:
            lat = (time.perf_counter() - t) * 1000
            leaf = unwrap(e)
            cl = classify(e, stderr.read())
            entry.update(status="fail", latency_ms=round(lat, 1), error=exc_text(e), failure_class=cl["category"])
            if isinstance(leaf, MCPError):
                msg = f"JSON-RPC error {leaf.code}: {leaf.message}"
                rec.add("EXEC-001", "Tool execution", "Tool call", "fail", msg, target=name, failure_class=cl["category"]
                        if cl["category"] in ("AUTH", "CONFIG") else "PROTOCOL",
                        hint="Tool execution errors should be returned as a result with isError=true so the model can see them, "
                             "not as protocol errors." if leaf.code in (-32603, -32000) else cl["hint"],
                        duration_ms=lat, details={"arguments": args, "error": msg})
            else:
                rec.fail_exc("EXEC-001", "Tool execution", "Tool call", e, stderr.read(), target=name)
                if cl["category"] in ("TIMEOUT", "CONNECTION"):
                    result["tool_executions"].append(entry)
                    _record_unexecuted_tool_checks(
                        name, ins, "Not tested after a timeout/connection failure", rec,
                        record_execution=False,
                    )
                    rec.add("EXEC-999", "Tool execution", "Remaining tool calls", "skip",
                            "Stopped after a timeout/connection failure to avoid cascading errors")
                    for remaining in tools[index + 1:]:
                        remaining_name = remaining["name"]
                        remaining_schema = remaining.get("inputSchema") or {"type": "object"}
                        result["tool_executions"].append({
                            "tool": remaining_name,
                            "status": "skip",
                            "skipped_reason": "stopped after a timeout/connection failure",
                        })
                        _record_unexecuted_tool_checks(
                            remaining_name,
                            remaining_schema if isinstance(remaining_schema, dict) else {},
                            "Stopped after a timeout/connection failure",
                            rec,
                        )
                    break
        result["tool_executions"].append(entry)
        can_probe = entry.get("status") in ("pass", "warn")
        await _check_negative_inputs(session, tl, ins, args, req, opts, rec, stderr, can_probe)
        await _check_repeated_execution(session, tl, entry, opts, rec, stderr)


async def _version_matrix(cfg, opts, rec: Recorder, result, stream_errors):
    rec.progress("Protocol version matrix: opening one fresh connection per revision...")
    rows = []
    for v in HANDSHAKE_PROTOCOL_VERSIONS:
        sink = StderrSink()
        row = {"offered": v}
        try:
            with anyio.fail_after(opts["init_timeout"]):
                async with open_session(
                    cfg, sink, [], opts["call_timeout"], opts.get("connect_timeout")
                ) as s:
                    r = await s.send_request(
                        types.InitializeRequest(params=types.InitializeRequestParams(
                            protocol_version=v, capabilities=types.ClientCapabilities(),
                            client_info=types.Implementation(name="toolmesh", version=__version__))),
                        types.InitializeResult)
                    row["server_version"] = r.protocol_version
                    if r.protocol_version == v:
                        row["status"] = "accepted"
                    elif r.protocol_version in KNOWN_PROTOCOL_VERSIONS:
                        row["status"] = "counter-offer"
                    else:
                        row["status"] = "invalid"
        except BaseException as e:
            row["status"] = "error"
            row["error"] = exc_text(e)
        finally:
            sink.close()
        rows.append(row)
    result["version_matrix"] = rows
    accepted = [r["offered"] for r in rows if r["status"] == "accepted"]
    bad = [r for r in rows if r["status"] in ("error", "invalid")]
    if bad:
        rec.add("VER-001", "Protocol", "Protocol version negotiation", "fail",
                "; ".join(f"{r['offered']}: {r.get('error') or 'returned ' + str(r.get('server_version'))}" for r in bad)[:500],
                failure_class="PROTOCOL", details=rows,
                hint="Per spec, a server that does not support the offered version must reply with another version it supports, not fail.")
    else:
        rec.add("VER-001", "Protocol", "Protocol version negotiation", "pass",
                f"Accepts {', '.join(accepted) or 'none directly'}; counter-offers otherwise", details=rows)


# --------------------------------------------------------------------------- summary

def _coverage_hint(checks: list[dict]) -> str:
    skipped = [check for check in checks if check.get("status") == "skip"]
    if not skipped:
        return "All checks ran; no additional flags are needed."

    suggestions: list[str] = []
    messages = {
        check_id: " ".join(
            item.get("message", "").lower() for item in skipped if item.get("id") == check_id
        )
        for check_id in {check.get("id") for check in skipped}
    }
    execution_message = messages.get("EXEC-001", "")
    if "tool execution disabled" in execution_message or "readonlyhint" in execution_message:
        suggestions.append("run eligible tools with --execute-mode non_destructive --consent")
    if "potentially destructive" in execution_message:
        suggestions.append(
            "include destructive tools only with --execute-mode all --unsafe-tools "
            "--unsafe-tool-consent --consent"
        )
    if "not selected for execution" in execution_message:
        suggestions.append("select additional tools with --tool NAME")
    if "timeout" in execution_message or "connection failure" in execution_message:
        suggestions.append("fix the earlier timeout or connection failure before rerunning")

    if "VER-001" in messages:
        suggestions.append("run protocol-version checks with --version-matrix")
    probe_ids = ("ERR-002", "ERR-003", "ERR-004")
    if any("disabled" in messages.get(check_id, "") for check_id in probe_ids):
        suggestions.append(
            "enable negative-input probes with --execute-mode all --consent --tool NAME "
            "--negative-tests --unsafe-probe-consent"
        )
    if "disabled by default" in messages.get("STAB-001", ""):
        suggestions.append(
            "enable repeatability probes with --execute-mode all --consent --tool NAME "
            "--repeat-tests --unsafe-probe-consent"
        )
    if any(
        check.get("id") in ("RES-001", "PROMPT-001", "TOOLS-001")
        and "capability" in str(check.get("message", "")).lower()
        for check in skipped
    ):
        suggestions.append("resource and prompt checks require the server to declare those capabilities")

    if suggestions:
        return "To run more checks: " + "; ".join(dict.fromkeys(suggestions)) + "."
    return "Some checks were skipped after earlier failures; resolve those findings and rerun."


def summarize(checks: list[dict], fatal: bool) -> dict:
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in ("pass", "fail", "warn", "skip", "info")}
    scored = counts["pass"] + counts["fail"] + counts["warn"]
    coverage_total = scored + counts["skip"]
    category_totals: dict[str, dict[str, float | int | str | None]] = {}
    earned_weight = 0.0
    available_weight = 0.0
    for check in checks:
        status = check["status"]
        if status not in ("pass", "fail", "warn", "skip"):
            continue
        definition = CHECK_REGISTRY.get(check.get("id"))
        category = check.get("category") or (definition.category if definition else "Other")
        weight = float(check.get("weight") or (definition.weight if definition else 1.0))
        category_row = category_totals.setdefault(category, {
            "category": category, "passed": 0, "failed": 0, "warnings": 0, "skipped": 0,
            "earned_weight": 0.0, "available_weight": 0.0,
        })
        category_row[{"pass": "passed", "fail": "failed", "warn": "warnings", "skip": "skipped"}[status]] += 1
        if status == "skip":
            continue
        available_weight += weight
        category_row["available_weight"] += weight
        earned = weight if status == "pass" else weight * 0.5 if status == "warn" else 0.0
        earned_weight += earned
        category_row["earned_weight"] += earned
    score = round(100 * earned_weight / available_weight) if available_weight else 0
    coverage = round(100 * scored / coverage_total, 1) if coverage_total else 0.0
    breakdown = []
    for category_row in category_totals.values():
        row_weight = float(category_row["available_weight"])
        row_earned = float(category_row["earned_weight"])
        category_row["score"] = round(100 * row_earned / row_weight) if row_weight else None
        category_row["earned_weight"] = round(row_earned, 1)
        category_row["available_weight"] = round(row_weight, 1)
        breakdown.append(category_row)
    classes: dict[str, int] = {}
    for c in checks:
        if c["status"] == "fail" and c.get("failure_class"):
            classes[c["failure_class"]] = classes.get(c["failure_class"], 0) + 1
    if fatal:
        verdict = "failed"
        score = 0  # no MCP session: a partial score would be misleading
    elif counts["fail"]:
        verdict = "issues"
    elif counts["warn"]:
        verdict = "passed_with_warnings"
    else:
        verdict = "passed"
    return {"total": len(checks), "passed": counts["pass"], "failed": counts["fail"], "warnings": counts["warn"],
            "skipped": counts["skip"], "scored_checks": scored, "checks_run": scored,
            "checks_total": coverage_total, "coverage_percent": coverage,
            "coverage_hint": _coverage_hint(checks), "score": score,
            "score_formula": "(earned weight / applicable non-skipped weight) * 100; pass=1, warn=0.5, fail=0",
            "score_breakdown": {
                "earned_weight": round(earned_weight, 1),
                "available_weight": round(available_weight, 1),
                "categories": breakdown,
            },
            "verdict": verdict, "failure_classes": classes}


def compatibility_statement(result: dict) -> str:
    env = result["environment"]
    pv = result.get("protocol_version")
    if not pv:
        return ("No MCP session could be established, so no compatibility claim can be made. "
                "Fix the failures above and re-run.")
    return (f"Tested with the ToolMesh reference client built on the official MCP Python SDK {env['mcp_sdk']}, "
            f"negotiated protocol revision {pv}. Results describe conformance to the MCP specification as exercised by "
            f"this client. They are not a certification of compatibility with any specific third-party client "
            f"(e.g. Claude Desktop, Cursor, VS Code), which ToolMesh has not executed.")
