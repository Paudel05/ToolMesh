"""Error classification, secret redaction and schema-based sample argument generation."""

from __future__ import annotations

import re
from typing import Any

import builtins
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

if hasattr(builtins, "BaseExceptionGroup"):
    BaseExceptionGroup = builtins.BaseExceptionGroup
else:  # Python 3.10 (exceptiongroup is installed with anyio)
    from exceptiongroup import BaseExceptionGroup  # type: ignore[no-redef]

SECRET_KEY_PATTERN = re.compile(r"(token|secret|password|passwd|api[_-]?key|apikey|auth|credential|private|session|cookie)", re.I)
MASK = "********"


def is_secret_key(key: str) -> bool:
    return bool(SECRET_KEY_PATTERN.search(key or ""))


def collect_secrets(cfg: dict, extra: Any = None) -> list[str]:
    """All env/header values that should never appear in output (secret-looking keys, any auth header)."""
    vals: list[str] = []
    auth_token = cfg.get("auth_token")
    if auth_token:
        vals.append(str(auth_token))
    for k, v in (cfg.get("env") or {}).items():
        if v and (is_secret_key(k) or len(str(v)) >= 16):
            vals.append(str(v))
    for k, v in (cfg.get("headers") or {}).items():
        if not v:
            continue
        vals.append(str(v))
        # also redact the bare token in "Bearer xyz"
        parts = str(v).split(None, 1)
        if len(parts) == 2:
            vals.append(parts[1])
    args = cfg.get("args") or []
    hide_next = False
    for arg in args:
        arg = str(arg)
        if hide_next:
            if not arg.startswith("-"):
                vals.append(arg)
            hide_next = False
            continue
        if "=" in arg:
            key, value = arg.split("=", 1)
            if is_secret_key(key) and value:
                vals.append(value)
        elif is_secret_key(arg.lstrip("-")):
            hide_next = True
    try:
        parsed_url = urlsplit(cfg.get("url") or "")
        vals.extend(
            candidate
            for value in (parsed_url.username, parsed_url.password)
            if value
            for candidate in (value, unquote(value))
        )
        vals.extend(value for key, value in parse_qsl(parsed_url.query) if is_secret_key(key) and value)
    except ValueError:
        pass
    vals.extend(_sensitive_values(extra))
    return sorted({v for v in vals if len(v) >= 4}, key=len, reverse=True)


def mask_command_args(args: list[str] | None) -> list[str]:
    """Mask values associated with credential-like command-line options."""
    masked = []
    hide_next = False
    for arg in args or []:
        arg = str(arg)
        if hide_next:
            masked.append(MASK if not arg.startswith("-") else arg)
            hide_next = not arg.startswith("-")
            continue
        if "=" in arg:
            key, value = arg.split("=", 1)
            masked.append(f"{key}={MASK}" if value and is_secret_key(key) else arg)
        else:
            masked.append(arg)
            hide_next = is_secret_key(arg.lstrip("-"))
    return masked


def mask_url(url: str | None) -> str | None:
    """Remove URL userinfo and mask sensitive query values for presentation."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        if parts.port is not None:
            host = f"{host}:{parts.port}"
        query = urlencode(
            [(key, MASK if is_secret_key(key) and value else value)
             for key, value in parse_qsl(parts.query, keep_blank_values=True)],
            quote_via=quote,
            safe="*",
        )
        return urlunsplit((parts.scheme, host, parts.path, query, ""))
    except ValueError:
        return "[invalid URL]"


def _string_values(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _string_values(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _string_values(nested)


def _sensitive_values(value: Any):
    if isinstance(value, dict):
        for key, nested in value.items():
            if is_secret_key(str(key)):
                yield from _string_values(nested)
            else:
                yield from _sensitive_values(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _sensitive_values(nested)


def redact(obj: Any, secrets: list[str]) -> Any:
    if not secrets:
        return obj
    if isinstance(obj, str):
        for s in secrets:
            if s in obj:
                obj = obj.replace(s, "[REDACTED]")
        return obj
    if isinstance(obj, list):
        return [redact(x, secrets) for x in obj]
    if isinstance(obj, dict):
        return {k: redact(v, secrets) for k, v in obj.items()}
    return obj


def redact_sensitive_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            key: ("[REDACTED]" if is_secret_key(str(key)) and value not in (None, "") else redact_sensitive_fields(value))
            for key, value in obj.items()
        }
    if isinstance(obj, list):
        return [redact_sensitive_fields(value) for value in obj]
    return obj


def mask_mapping(d: dict | None, force: bool = False) -> dict:
    out = {}
    for k, v in (d or {}).items():
        out[k] = MASK if (v and (force or is_secret_key(k) or len(str(v)) >= 16)) else v
    return out


# --------------------------------------------------------------------------- error classification

AUTH_PATTERNS = re.compile(
    r"(401|403|unauthori[sz]ed|forbidden|invalid[_ ]?(api[_ ]?)?(key|token)|missing[_ ]?(api[_ ]?)?(key|token)|"
    r"authentication (failed|required)|not authenticated|access denied|permission denied for api|expired token|bad credentials)",
    re.I,
)
ENV_PATTERNS = re.compile(
    r"(KeyError: ['\"][A-Z0-9_]{3,}['\"]|environment variable\s+['\"]?[A-Z0-9_]+['\"]?\s+(is\s+)?(not set|missing|required)|"
    r"[A-Z0-9_]{3,}\s+(env(ironment)? var(iable)?\s+)?(is\s+)?(not set|missing|required))",
)
MISSING_CREDENTIAL_PATTERNS = re.compile(
    r"(?:(?:missing|not set|unset|required).{0,40}(?:api[_ -]?key|token|credential|secret|authorization)|"
    r"(?:api[_ -]?key|token|credential|secret|authorization).{0,40}(?:missing|not set|unset|required))",
    re.I,
)
MODULE_PATTERN = re.compile(r"(ModuleNotFoundError|ImportError|Cannot find module|ERR_MODULE_NOT_FOUND)[^\n]*")


def unwrap(exc: BaseException) -> BaseException:
    """Find the most informative leaf of (possibly nested) exception groups / chains."""
    seen = 0
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions and seen < 20:
        # prefer non-cancellation leaves
        candidates = [e for e in exc.exceptions if type(e).__name__ not in ("CancelledError", "Cancelled")]
        exc = (candidates or list(exc.exceptions))[0]
        seen += 1
    return exc


def exc_text(exc: BaseException) -> str:
    exc = unwrap(exc)
    msg = str(exc).strip()
    name = type(exc).__name__
    code = getattr(exc, "code", None)
    if name == "MCPError" and code is not None:
        return f"MCPError {code}: {getattr(exc, 'message', msg)}"
    return f"{name}: {msg}" if msg else name


def classify(exc: BaseException | None, stderr: str = "", text: str = "") -> dict:
    """Return broad and user-facing categories, a title, and a remediation hint.

    Categories: AUTH, CONFIG, CONNECTION, TIMEOUT, PROTOCOL, TOOL_ERROR, SERVER_ERROR.
    ``diagnostic_category`` uses stable labels such as ``command_not_found`` and
    ``connection_refused`` for actionable UI presentation.
    """
    leaf = unwrap(exc) if exc else None
    name = type(leaf).__name__ if leaf else ""
    blob = "\n".join(x for x in [text, exc_text(leaf) if leaf else "", stderr[-6000:] if stderr else ""] if x)

    if name in ("FileNotFoundError",) or "No such file or directory" in blob and "spawn" in blob.lower():
        return dict(category="CONFIG", diagnostic_category="command_not_found", title="Server command not found",
                    hint="Check the command path. On Windows use the full path to python.exe/node.exe, or make sure it is on PATH.")
    if name == "PermissionError" and leaf is not None and getattr(leaf, "filename", None):
        return dict(category="CONFIG", diagnostic_category="configuration_error", title="Permission denied launching server",
                    hint="The command exists but cannot be executed. Check file permissions / antivirus blocking.")
    if name in ("TimeoutError", "TimeoutException", "ReadTimeout", "ConnectTimeout") or "timed out" in blob.lower():
        return dict(category="TIMEOUT", diagnostic_category="timeout", title="Timed out waiting for the server",
                    hint="The server did not respond in time. It may be waiting on input, stuck on startup, or too slow. Increase the timeout or check server logs.")
    m = MODULE_PATTERN.search(blob)
    if m:
        return dict(category="CONFIG", diagnostic_category="configuration_error", title="Missing dependency in server environment",
                    hint=f"{m.group(0).strip()[:200]} - install the server's dependencies in the interpreter you configured.")
    if ENV_PATTERNS.search(blob):
        m2 = ENV_PATTERNS.search(blob)
        return dict(category="CONFIG", diagnostic_category="configuration_error", title="Missing or invalid environment configuration",
                    hint=f"Detected: {m2.group(0)[:160]}. Add the variable under Environment in the server configuration.")
    if MISSING_CREDENTIAL_PATTERNS.search(blob):
        return dict(category="CONFIG", diagnostic_category="configuration_error", title="Missing credential configuration",
                    hint="Provide the missing API key, token, or credential in the server environment or HTTP authentication settings.")
    if AUTH_PATTERNS.search(blob):
        return dict(category="AUTH", diagnostic_category="auth_error", title="Authentication / authorization failure",
                    hint="Provide valid credentials (env var or Authorization header). Check the key has not expired and has the required scopes.")
    if name in ("ConnectError", "ConnectionRefusedError") or "connection refused" in blob.lower() or "All connection attempts failed" in blob:
        refused = name == "ConnectionRefusedError" or "refused" in blob.lower()
        return dict(category="CONNECTION",
                    diagnostic_category="connection_refused" if refused else "connection_error",
                    title="Server not reachable",
                    hint="Nothing is listening at that URL. Start the server and verify host, port and path.")
    if "SyntaxError" in blob or "Traceback" in blob:
        return dict(category="SERVER_ERROR", diagnostic_category="process_crashed", title="Server crashed",
                    hint="The server process raised an exception. See the captured stderr below for the traceback.")
    if any(token in blob.lower() for token in ("invalid json-rpc", "non-json-rpc", "failed to parse json", "invalid json")):
        return dict(category="PROTOCOL", diagnostic_category="invalid_json_rpc", title="Invalid JSON-RPC message",
                    hint="Send only valid MCP JSON-RPC messages on stdout (stdio) or in the HTTP response. Send process logs to stderr.")
    if name in ("EndOfStream", "ClosedResourceError", "BrokenResourceError") or "Connection closed" in blob:
        return dict(category="CONNECTION", diagnostic_category="process_crashed", title="Server closed the connection",
                    hint="The server process exited or closed stdio. Check stderr output; the server may have crashed on startup or printed to stdout.")
    if name in ("MCPError", "McpError", "ValidationError", "RuntimeError"):
        return dict(category="PROTOCOL", diagnostic_category="protocol_error", title="Protocol error",
                    hint="The server returned a response that does not match the MCP specification.")
    return dict(category="SERVER_ERROR", diagnostic_category="server_error",
                title="Unexpected failure", hint="See error details and stderr output.")


# --------------------------------------------------------------------------- sample args from JSON Schema

def sample_from_schema(schema: Any, depth: int = 0, name: str = "") -> Any:
    if not isinstance(schema, dict) or depth > 6:
        return None
    for key in ("const",):
        if key in schema:
            return schema[key]
    if "default" in schema:
        return schema["default"]
    if schema.get("examples"):
        return schema["examples"][0]
    if schema.get("enum"):
        return schema["enum"][0]
    for comb in ("anyOf", "oneOf"):
        if schema.get(comb):
            opts = [o for o in schema[comb] if not (isinstance(o, dict) and o.get("type") == "null")]
            return sample_from_schema((opts or schema[comb])[0], depth + 1, name)
    if schema.get("allOf"):
        merged: dict = {}
        for part in schema["allOf"]:
            if isinstance(part, dict):
                merged.update(part)
        return sample_from_schema(merged, depth + 1, name)

    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), t[0] if t else None)
    if t is None:
        t = "object" if "properties" in schema else "string"

    if t == "string":
        fmt = schema.get("format")
        by_fmt = {"email": "test@example.com", "uri": "https://example.com", "url": "https://example.com",
                  "date": "2026-01-01", "date-time": "2026-01-01T00:00:00Z", "uuid": "00000000-0000-4000-8000-000000000000"}
        if fmt in by_fmt:
            return by_fmt[fmt]
        lname = name.lower()
        if "url" in lname or "uri" in lname:
            val = "https://example.com"
        elif "email" in lname:
            val = "test@example.com"
        elif "city" in lname:
            val = "London"
        elif "path" in lname or "file" in lname:
            val = "README.md"
        else:
            val = "toolmesh test"
        mn = schema.get("minLength", 0)
        if len(val) < mn:
            val = val + "x" * (mn - len(val))
        mx = schema.get("maxLength")
        if mx is not None:
            val = val[:mx]
        return val
    if t in ("integer", "number"):
        lo = schema.get("minimum", schema.get("exclusiveMinimum"))
        hi = schema.get("maximum", schema.get("exclusiveMaximum"))
        v: float = 1
        if lo is not None:
            v = lo + (1 if "exclusiveMinimum" in schema and "minimum" not in schema else 0)
        if hi is not None and v > hi:
            v = hi
        return int(v) if t == "integer" else float(v)
    if t == "boolean":
        return False
    if t == "array":
        n = schema.get("minItems", 1) or 0
        item = sample_from_schema(schema.get("items", {"type": "string"}), depth + 1, name)
        return [item for _ in range(max(n, 1))] if n or item is not None else []
    if t == "object":
        props = schema.get("properties") or {}
        req = schema.get("required") or []
        out = {}
        for k in req:
            out[k] = sample_from_schema(props.get(k, {"type": "string"}), depth + 1, k)
        return out
    if t == "null":
        return None
    return None
