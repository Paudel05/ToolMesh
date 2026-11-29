"""ToolMesh web application (Starlette ASGI app + REST API + static dashboard)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import secrets
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__, db
from .compare import compare
from .diagnostics import (
    MASK,
    collect_secrets,
    mask_command_args,
    mask_mapping,
    mask_url,
    redact,
    redact_sensitive_fields,
)
from .engine import DEFAULT_OPTIONS, SDK_VERSION, run_suite
from .importers import MAX_CONFIG_BYTES, existing_config_paths, parse_config_document, read_config_file
from .report import report_html, report_json

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
STATIC = ROOT / "static"
DEMO_SERVER = PROJECT / "examples" / "demo_server.py"
DEMO_SERVER_NAME = "ToolMesh demo server (stdio)"
DEMO_API_KEY = secrets.token_urlsafe(32)
MAX_CONCURRENT = 3
_active: set[str] = set()
_active_lock = threading.Lock()

logging.getLogger("mcp").setLevel(logging.CRITICAL)  # the engine reports transport errors itself


# --------------------------------------------------------------------------- security middleware

class LocalOnlyMiddleware:
    """ToolMesh launches processes, so only accept requests addressed to localhost (blocks DNS rebinding)
    and reject cross-site state-changing requests."""

    ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers") or []}
            host_parts = urlsplit(f"//{headers.get('host', '')}")
            try:
                host, host_port = host_parts.hostname, host_parts.port
            except ValueError:
                host, host_port = None, None
            if (
                host not in self.ALLOWED_HOSTS
                or host_parts.username is not None
                or host_parts.password is not None
                or host_parts.path
                or host_parts.query
                or host_parts.fragment
            ):
                await JSONResponse({"error": "ToolMesh only accepts requests to localhost"}, 403)(scope, receive, send)
                return
            origin = headers.get("origin")
            if scope["method"] not in ("GET", "HEAD", "OPTIONS") and origin:
                try:
                    origin_parts = urlsplit(origin)
                    origin_port = origin_parts.port
                    scheme = scope.get("scheme", "http").lower()
                    default_port = 443 if scheme == "https" else 80
                    same_origin = (
                        origin_parts.scheme.lower() == scheme
                        and origin_parts.hostname == host
                        and (origin_port or default_port) == (host_port or default_port)
                        and origin_parts.username is None
                        and origin_parts.password is None
                        and not origin_parts.path
                        and not origin_parts.query
                        and not origin_parts.fragment
                    )
                except ValueError:
                    same_origin = False
                if not same_origin:
                    await JSONResponse({"error": "Cross-origin request blocked"}, 403)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


# --------------------------------------------------------------------------- helpers

def public_server(s: dict) -> dict:
    out = dict(s)
    out["env"] = mask_mapping(s.get("env"))
    out["headers"] = mask_mapping(s.get("headers"), force=True)
    out["args"] = mask_command_args(s.get("args"))
    out["url"] = mask_url(s.get("url"))
    if out.get("auth_token"):
        out["auth_token"] = MASK
    out["sample"] = is_bundled_demo_server(s)
    return out


def merge_secrets(new: dict, old: dict) -> dict:
    """Keep stored secret values when the UI sends back the mask."""
    return {k: (old.get(k, "") if v == MASK else v) for k, v in (new or {}).items()}


def merge_masked_args(new: list[str], old: list[str]) -> list[str]:
    return [old[i] if value == MASK and i < len(old) else value for i, value in enumerate(new)]


def is_bundled_demo_server(server: dict) -> bool:
    if server.get("transport") != "stdio":
        return False
    expected = os.path.normcase(os.path.abspath(DEMO_SERVER))
    cwd = Path(server.get("cwd") or PROJECT)
    for argument in server.get("args") or []:
        if not isinstance(argument, str):
            continue
        path = Path(argument)
        if not path.is_absolute():
            path = cwd / path
        if os.path.normcase(os.path.abspath(path)) == expected:
            return True
    return False


def ensure_demo_server_key(server: dict) -> dict:
    if not is_bundled_demo_server(server):
        return server
    env = server.get("env") or {}
    if not isinstance(env, dict):
        raise ValueError("Stored demo server environment must be an object")
    if str(env.get("DEMO_API_KEY", "")).strip():
        return server
    return db.save_server(
        {**server, "env": {**env, "DEMO_API_KEY": DEMO_API_KEY}},
        server["id"],
    )


def ensure_bundled_demo_server_keys() -> None:
    """Keep one bundled-demo profile, preserve its runs, and repair its demo key."""
    bundled = [server for server in db.list_servers() if is_bundled_demo_server(server)]
    if not bundled:
        return

    bundled.sort(key=lambda server: (server.get("created_at") or "", server["id"]))
    primary = bundled[0]
    primary_env = dict(primary.get("env") or {})
    if not str(primary_env.get("DEMO_API_KEY", "")).strip():
        for duplicate in bundled[1:]:
            candidate = (duplicate.get("env") or {}).get("DEMO_API_KEY")
            if str(candidate or "").strip():
                primary_env["DEMO_API_KEY"] = candidate
                break

    duplicates = bundled[1:]
    if duplicates:
        with db.connect() as connection:
            for duplicate in duplicates:
                connection.execute(
                    "UPDATE runs SET server_id=? WHERE server_id=?",
                    (primary["id"], duplicate["id"]),
                )
                connection.execute("DELETE FROM servers WHERE id=?", (duplicate["id"],))
    if primary_env != (primary.get("env") or {}):
        primary = db.save_server({**primary, "env": primary_env}, primary["id"])
    ensure_demo_server_key(primary)


def validate_server_payload(p: dict) -> tuple[dict | None, str | None]:
    if not isinstance(p, dict):
        return None, "Request body must be a JSON object"
    name = p.get("name")
    if not isinstance(name, str):
        return None, "Name is required"
    name = name.strip()
    transport = p.get("transport")
    if not name:
        return None, "Name is required"
    if transport not in ("stdio", "http", "sse"):
        return None, "Transport must be 'stdio', 'http', or 'sse'"
    args = p.get("args")
    if args is None:
        args = []
    elif not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return None, "args must be a list of strings"
    for key in ("command", "cwd", "url", "auth_token", "auth_header"):
        if p.get(key) is not None and not isinstance(p[key], str):
            return None, f"{key} must be a string"
    for key in ("env", "headers"):
        if p.get(key) is not None and not isinstance(p[key], dict):
            return None, f"{key} must be an object"
        if p.get(key) is not None and not all(isinstance(k, str) and isinstance(v, str) for k, v in p[key].items()):
            return None, f"{key} keys and values must be strings"
    if any("\x00" in value for value in (p.get("command") or "", p.get("cwd") or "", *args)):
        return None, "Command, arguments and working directory cannot contain NUL characters"
    if any(not key or "=" in key or "\x00" in key for key in (p.get("env") or {})):
        return None, "Environment variable names must be non-empty and cannot contain '=' or NUL"
    if any("\r" in key or "\n" in key or "\r" in value or "\n" in value
           for key, value in (p.get("headers") or {}).items()):
        return None, "HTTP header names and values cannot contain line breaks"
    auth_type = p.get("auth_type", "none")
    if auth_type not in ("none", "bearer", "api_key"):
        return None, "auth_type must be 'none', 'bearer', or 'api_key'"
    auth_token = p.get("auth_token") or None
    auth_header = (p.get("auth_header") or "X-API-Key").strip()
    if auth_type != "none" and not auth_token:
        return None, "An authentication token is required for the selected authentication type"
    if auth_type == "api_key" and (not auth_header or any(ch in auth_header for ch in "\r\n:")):
        return None, "API key header must be a valid HTTP header name"
    if auth_token and any(ch in auth_token for ch in "\r\n"):
        return None, "Authentication token cannot contain line breaks"
    connect_timeout, msg = bounded_number(p.get("connect_timeout"), "connect_timeout", 10, 1, 300)
    if msg:
        return None, msg
    call_timeout, msg = bounded_number(p.get("call_timeout"), "call_timeout", 15, 1, 300)
    if msg:
        return None, msg
    data = {
        "name": name[:120], "transport": transport,
        "command": (p.get("command") or "").strip() or None,
        "args": args,
        "cwd": (p.get("cwd") or "").strip() or None,
        "url": (p.get("url") or "").strip() or None,
        "env": {k.strip(): v for k, v in (p.get("env") or {}).items() if k.strip()},
        "headers": {k.strip(): v for k, v in (p.get("headers") or {}).items() if k.strip()},
        "auth_type": auth_type,
        "auth_token": auth_token if auth_type != "none" else None,
        "auth_header": auth_header,
        "connect_timeout": connect_timeout,
        "call_timeout": call_timeout,
    }
    if transport == "stdio" and not data["command"]:
        return None, "Command is required for stdio servers"
    if transport in ("http", "sse") and not data["url"]:
        return None, "URL is required for HTTP transports"
    return data, None


def err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def request_json_object(request: Request) -> tuple[dict, str | None]:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}, "Request body must be valid JSON"
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object"
    return body, None


async def limited_request_json_object(request: Request) -> tuple[dict, str | None]:
    raw = await request.body()
    if len(raw) > MAX_CONFIG_BYTES:
        return {}, f"Request exceeds the {MAX_CONFIG_BYTES // 1024 // 1024} MB limit"
    try:
        body = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}, "Request body must be valid JSON"
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object"
    return body, None


def bounded_number(value, name: str, default: int | float, lower: int, upper: int, integer: bool = False):
    if value is None:
        value = default
    if isinstance(value, bool):
        return None, f"{name} must be a finite number"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"{name} must be a finite number"
    if not math.isfinite(number):
        return None, f"{name} must be a finite number"
    number = min(max(number, lower), upper)
    return (int(number) if integer else number), None


def _run_thread(run_id: str, cfg: dict, options: dict) -> None:
    """Each run gets its own event loop in its own thread so a hung server never blocks the API.
    On Windows a Proactor loop is required for subprocess support."""
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()  # type: ignore[attr-defined]
    try:
        asyncio.set_event_loop(loop)
        result = loop.run_until_complete(run_suite(cfg, options, lambda m: db.append_log(run_id, m)))
        db.finish_run(run_id, result)
    except BaseException as e:  # noqa: BLE001
        details = f"{type(e).__name__}: {e}\n{traceback.format_exc()[-2000:]}"
        db.finish_run(run_id, None, redact(details, collect_secrets(cfg, options)))
    finally:
        try:
            loop.close()
        except Exception:
            pass
        with _active_lock:
            _active.discard(run_id)


# --------------------------------------------------------------------------- endpoints

async def meta(request: Request):
    return JSONResponse({
        "version": __version__, "mcp_sdk": SDK_VERSION, "python": sys.executable,
        "platform": sys.platform, "demo_server": str(DEMO_SERVER) if DEMO_SERVER.exists() else None,
        "default_options": DEFAULT_OPTIONS, "data_dir": str(db.DATA_DIR),
    })


async def health(request: Request) -> JSONResponse:
    """Return a simple liveness response for local monitoring and startup checks."""
    return JSONResponse({"status": "ok"})


async def servers_list(request: Request):
    return JSONResponse([public_server(s) for s in db.list_servers()])


async def runs_list(request: Request):
    return JSONResponse(db.list_runs(limit=100))


async def servers_create(request: Request):
    payload, msg = await request_json_object(request)
    if msg:
        return err(msg)
    data, msg = validate_server_payload(payload)
    if msg:
        return err(msg)
    return JSONResponse(public_server(db.save_server(data)), status_code=201)


async def import_configs_detect(_request: Request) -> JSONResponse:
    """Preview recognized MCP client configuration files at standard local paths."""
    files = []
    for client, path in existing_config_paths():
        try:
            parsed = read_config_file(path, client)
            files.append({"source": str(path), **parsed})
        except ValueError as error:
            files.append({
                "source": str(path),
                "client": client,
                "servers": [],
                "issues": [{"name": "Config file", "message": str(error)}],
            })
    return JSONResponse({"files": files})


async def import_configs_preview(request: Request) -> JSONResponse:
    """Normalize an uploaded client config for review without persisting it."""
    body, message = await limited_request_json_object(request)
    if message:
        return err(message, 413 if "exceeds" in message else 400)
    try:
        preview = parse_config_document(body.get("document"), body.get("client", "auto"))
    except ValueError as error:
        return err(str(error))
    source = body.get("source")
    return JSONResponse({"source": source if isinstance(source, str) else "Uploaded file", **preview})


async def import_configs_save(request: Request) -> JSONResponse:
    """Validate and save server profiles explicitly selected from an import preview."""
    body, message = await limited_request_json_object(request)
    if message:
        return err(message, 413 if "exceeds" in message else 400)
    entries = body.get("servers")
    if not isinstance(entries, list) or not entries or len(entries) > 100:
        return err("Select between 1 and 100 valid server entries to import")
    normalized = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            return err(f"Imported server {index} must be an object")
        data, validation_error = validate_server_payload(entry)
        if validation_error:
            return err(f"Imported server {index}: {validation_error}")
        normalized.append(data)
    saved = [public_server(db.save_server(server)) for server in normalized]
    return JSONResponse({"servers": saved}, status_code=201)


async def test_connection(request: Request):
    """Run a bounded, discovery-only session test without persisting the server profile."""
    payload, msg = await request_json_object(request)
    if msg:
        return err(msg)
    server_id = payload.pop("server_id", None)
    stored = db.get_server(server_id) if isinstance(server_id, str) else None
    if server_id is not None and stored is None:
        return err("Server not found", 404)
    data, msg = validate_server_payload(payload)
    if msg:
        return err(msg)
    if stored:
        data["env"] = merge_secrets(data["env"], stored["env"])
        data["headers"] = merge_secrets(data["headers"], stored["headers"])
        data["args"] = merge_masked_args(data["args"], stored["args"])
        if data["url"] == mask_url(stored.get("url")):
            data["url"] = stored["url"]
        if payload.get("auth_token") == MASK:
            data["auth_token"] = stored.get("auth_token")
    result = await asyncio.to_thread(
        lambda: asyncio.run(run_suite(
            data,
            {
                "execute_mode": "none",
                "version_matrix": False,
                "connect_timeout": data["connect_timeout"],
                "init_timeout": data["connect_timeout"],
                "call_timeout": data["call_timeout"],
            },
        ))
    )
    essential = {"CONN-001", "INIT-001"}
    successful = {
        check["id"] for check in result["checks"]
        if check["status"] == "pass" and check["id"] in essential
    }
    return JSONResponse({
        "ok": successful == essential,
        "protocol_version": result.get("protocol_version"),
        "server_info": result.get("server_info"),
        "failures": [
            {
                "name": check["name"],
                "diagnostic_category": check.get("diagnostic_category"),
                "message": check["message"],
                "stderr_excerpt": check.get("stderr_excerpt"),
                "hint": check.get("hint"),
            }
            for check in result["checks"] if check["status"] == "fail"
        ],
    })


async def servers_demo(request: Request):
    if not DEMO_SERVER.exists():
        return err("Demo server file not found", 404)
    ensure_bundled_demo_server_keys()
    existing = [s for s in db.list_servers() if is_bundled_demo_server(s)]
    if existing:
        s = ensure_demo_server_key(existing[0])
        return JSONResponse(public_server(s))
    s = db.save_server({"name": DEMO_SERVER_NAME, "transport": "stdio", "command": sys.executable,
                        "args": [str(DEMO_SERVER)], "cwd": str(PROJECT),
                        "env": {"DEMO_API_KEY": DEMO_API_KEY}, "headers": {}})
    return JSONResponse(public_server(s), status_code=201)


async def server_detail(request: Request):
    sid = request.path_params["sid"]
    s = db.get_server(sid)
    if not s:
        return err("Server not found", 404)
    if request.method == "GET":
        return JSONResponse(public_server(s))
    if request.method == "DELETE":
        db.delete_server(sid)
        return JSONResponse({"ok": True})
    payload, msg = await request_json_object(request)
    if msg:
        return err(msg)
    if payload.get("env") is not None and not isinstance(payload["env"], dict):
        return err("env must be an object")
    if payload.get("headers") is not None and not isinstance(payload["headers"], dict):
        return err("headers must be an object")
    payload["env"] = merge_secrets(payload.get("env") or {}, s["env"])
    payload["headers"] = merge_secrets(payload.get("headers") or {}, s["headers"])
    if payload.get("auth_token") == MASK:
        payload["auth_token"] = s.get("auth_token")
    if payload.get("auth_token") == MASK:
        payload["auth_token"] = s.get("auth_token")
    if payload.get("args") is not None:
        if not isinstance(payload["args"], list) or not all(isinstance(a, str) for a in payload["args"]):
            return err("args must be a list of strings")
        payload["args"] = merge_masked_args(payload["args"], s.get("args") or [])
    if payload.get("url") == mask_url(s.get("url")):
        payload["url"] = s["url"]
    data, msg = validate_server_payload(payload)
    if msg:
        return err(msg)
    return JSONResponse(public_server(db.save_server(data, sid)))


async def runs_for_server(request: Request):
    sid = request.path_params["sid"]
    s = db.get_server(sid)
    if not s:
        return err("Server not found", 404)
    if request.method == "GET":
        return JSONResponse(db.list_runs(sid))

    body, msg = await request_json_object(request)
    if msg:
        return err(msg)
    mode = body.get("execute_mode", "read_only")
    if mode not in ("none", "read_only", "non_destructive", "all"):
        return err("Invalid execute_mode")
    if mode != "none" and body.get("consent") is not True:
        return err("Tool execution requires explicit consent: the server's tools will really run on this machine "
                   "with your user permissions. Set consent=true or choose execute_mode='none'.", 400)
    version_matrix = body.get("version_matrix", True)
    if not isinstance(version_matrix, bool):
        return err("version_matrix must be a boolean")
    tool_args = body.get("tool_args")
    if tool_args is None:
        tool_args = {}
    if not isinstance(tool_args, dict) or not all(isinstance(v, dict) for v in tool_args.values()):
        return err("tool_args must map tool names to argument objects")
    sel = body.get("tool_selection")
    if sel is not None and (
        not isinstance(sel, list)
        or len(sel) > 128
        or not all(isinstance(name, str) and 0 < len(name) <= 128 and "\x00" not in name for name in sel)
        or len(set(sel)) != len(sel)
    ):
        return err("tool_selection must be a list of up to 128 unique, non-empty tool names")
    negative_tests = body.get("negative_tests", False)
    repeat_tests = body.get("repeat_tests", False)
    unsafe_probe_consent = body.get("unsafe_probe_consent", False)
    safe_mode = body.get("safe_mode", True)
    unsafe_tool_consent = body.get("unsafe_tool_consent", False)
    if not all(isinstance(value, bool) for value in (
        negative_tests, repeat_tests, unsafe_probe_consent, safe_mode, unsafe_tool_consent
    )):
        return err(
            "negative_tests, repeat_tests, unsafe_probe_consent, safe_mode, and unsafe_tool_consent must be booleans"
        )
    if not safe_mode and mode != "all":
        return err("Disabling safe mode requires execute_mode='all'", 400)
    if not safe_mode and not unsafe_tool_consent:
        return err("Disabling safe mode requires unsafe_tool_consent=true", 400)
    if unsafe_tool_consent and (safe_mode or mode != "all"):
        return err("unsafe_tool_consent requires execute_mode='all' with safe mode disabled", 400)
    if negative_tests or repeat_tests:
        if mode != "all" or sel is None or not sel or unsafe_probe_consent is not True:
            return err(
                "Advanced probes require execute_mode='all', an explicit non-empty tool_selection, "
                "and unsafe_probe_consent=true. Probes can trigger side effects; use an isolated test server.",
                400,
            )
    connect_timeout, msg = bounded_number(
        body.get("connect_timeout"), "connect_timeout", s.get("connect_timeout", 10), 1, 300
    )
    if msg:
        return err(msg)
    init_timeout, msg = bounded_number(
        body.get("init_timeout"), "init_timeout", connect_timeout, 1, 300
    )
    if msg:
        return err(msg)
    call_timeout, msg = bounded_number(
        body.get("call_timeout"), "call_timeout", s.get("call_timeout", 15), 1, 300
    )
    if msg:
        return err(msg)
    slow_threshold_ms, msg = bounded_number(
        body.get("slow_threshold_ms"), "slow_threshold_ms", 5000, 0, 2147483647, integer=True
    )
    if msg:
        return err(msg)
    options = {
        "execute_mode": mode, "tool_args": tool_args, "tool_selection": sel,
        "negative_tests": negative_tests, "repeat_tests": repeat_tests,
        "unsafe_probe_consent": unsafe_probe_consent,
        "safe_mode": safe_mode,
        "unsafe_tool_consent": unsafe_tool_consent,
        "version_matrix": version_matrix,
        "init_timeout": init_timeout,
        "call_timeout": call_timeout,
        "connect_timeout": connect_timeout,
        "slow_threshold_ms": slow_threshold_ms,
    }
    with _active_lock:
        if len(_active) >= MAX_CONCURRENT:
            return err(f"{MAX_CONCURRENT} runs already in progress; wait for one to finish.", 429)
        stored_options = {**options, "tool_args": redact_sensitive_fields(tool_args)}
        rid = db.create_run(sid, stored_options)
        _active.add(rid)
    threading.Thread(target=_run_thread, args=(rid, s, options), daemon=True, name=f"run-{rid}").start()
    return JSONResponse({"id": rid, "status": "queued"}, status_code=202)


def _comparison_for(run: dict) -> dict | None:
    if run["status"] != "done" or not run.get("result"):
        return None
    prev = db.previous_completed_run(run)
    if not prev or not prev.get("result"):
        return None
    c = compare(prev["result"], run["result"])
    c["base_run_id"] = prev["id"]
    return c


async def run_detail(request: Request):
    rid = request.path_params["rid"]
    run = db.get_run(rid)
    if not run:
        return err("Run not found", 404)
    if request.method == "DELETE":
        db.delete_run(rid)
        return JSONResponse({"ok": True})
    run["comparison"] = _comparison_for(run)
    return JSONResponse(run)


async def run_report(request: Request):
    rid, fmt = request.path_params["rid"], request.path_params["fmt"]
    run = db.get_run(rid)
    if not run or run["status"] != "done":
        return err("Completed run not found", 404)
    server = public_server(db.get_server(run["server_id"]) or {"name": "deleted server"})
    comp = _comparison_for(run)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in server.get("name", "server"))[:60]
    fname = f"toolmesh-{safe}-{rid}.{fmt}"
    if fmt == "html":
        return Response(report_html(server, run, comp), media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"'})
    if fmt == "json":
        return Response(report_json(server, run, comp), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"'})
    return err("Unknown format", 404)


def compatibility_badge_svg(score: int | None) -> str:
    """Render a self-contained SVG badge for the latest compatibility score."""
    if score is None:
        value, color = "not tested", "#6b7280"
    else:
        value = f"{score}/100"
        color = "#1f8a5b" if score >= 90 else "#b7791f" if score >= 75 else "#c8323b"
    label = "MCP compatibility"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="190" height="20" role="img" '
        f'aria-label="{label}: {value}"><title>{label}: {value}</title>'
        '<linearGradient id="b" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" '
        'stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>'
        '<clipPath id="a"><rect width="190" height="20" rx="3"/></clipPath>'
        '<g clip-path="url(#a)"><path fill="#555" d="M0 0h130v20H0z"/>'
        f'<path fill="{color}" d="M130 0h60v20h-60z"/>'
        '<path fill="url(#b)" d="M0 0h190v20H0z"/></g>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        'text-rendering="geometricPrecision" font-size="11">'
        '<text x="65" y="14">MCP compatibility</text>'
        f'<text x="160" y="14">{value}</text></g></svg>'
    )


async def server_badge(request: Request) -> Response:
    """Download a badge showing the server's latest completed compatibility score."""
    sid = request.path_params["sid"]
    server = db.get_server(sid)
    if not server:
        return err("Server not found", 404)
    run = db.latest_completed_run(sid)
    summary = run.get("summary") if run else None
    score = summary.get("score") if isinstance(summary, dict) else None
    try:
        numeric_score = float(score) if not isinstance(score, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        numeric_score = math.nan
    if not math.isfinite(numeric_score):
        score = None
    else:
        score = max(0, min(100, round(numeric_score)))
    return Response(
        compatibility_badge_svg(score),
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="toolmesh-badge-{sid}.svg"',
        },
    )


async def compare_runs(request: Request):
    a, b = db.get_run(request.query_params.get("base", "")), db.get_run(request.query_params.get("head", ""))
    if not a or not b:
        return err("Both runs must exist", 404)
    if a["status"] != "done" or b["status"] != "done" or not a.get("result") or not b.get("result"):
        return err("Both runs must be complete", 409)
    if a["server_id"] != b["server_id"]:
        return err("Runs must belong to the same server", 400)
    return JSONResponse(compare(a["result"], b["result"]))


async def index(request: Request):
    return FileResponse(STATIC / "index.html")


def create_app() -> Starlette:
    db.init()
    ensure_bundled_demo_server_keys()
    routes = [
        Route("/", index),
        Route("/health", health, methods=["GET"]),
        Route("/api/meta", meta),
        Route("/api/servers", servers_list, methods=["GET"]),
        Route("/api/servers", servers_create, methods=["POST"]),
        Route("/api/import-configs/detect", import_configs_detect, methods=["GET"]),
        Route("/api/import-configs/preview", import_configs_preview, methods=["POST"]),
        Route("/api/import-configs/import", import_configs_save, methods=["POST"]),
        Route("/api/test-connection", test_connection, methods=["POST"]),
        Route("/api/runs", runs_list, methods=["GET"]),
        Route("/api/servers/demo", servers_demo, methods=["POST"]),
        Route("/api/servers/{sid}/badge.svg", server_badge, methods=["GET"]),
        Route("/api/servers/{sid}", server_detail, methods=["GET", "PUT", "DELETE"]),
        Route("/api/servers/{sid}/runs", runs_for_server, methods=["GET", "POST"]),
        Route("/api/runs/{rid}", run_detail, methods=["GET", "DELETE"]),
        Route("/api/runs/{rid}/report.{fmt}", run_report),
        Route("/api/compare", compare_runs),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    return Starlette(routes=routes, middleware=[Middleware(LocalOnlyMiddleware)])


app = create_app()
