"""MCP server configuration discovery and normalization for client imports."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Mapping

CLIENTS = ("claude", "cursor", "vscode")
MAX_CONFIG_BYTES = 2 * 1024 * 1024


def default_config_paths(
    system: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> list[tuple[str, Path]]:
    """Return well-known client config locations for the current operating system."""
    system = system or platform.system()
    home = Path.home() if home is None else home
    environ = os.environ if environ is None else environ
    cwd = Path.cwd() if cwd is None else cwd
    if system == "Windows":
        roaming = Path(environ.get("APPDATA") or home / "AppData" / "Roaming")
        paths = [
            ("claude", roaming / "Claude" / "claude_desktop_config.json"),
            ("cursor", home / ".cursor" / "mcp.json"),
            ("vscode", roaming / "Code" / "User" / "mcp.json"),
            ("vscode", roaming / "Code - Insiders" / "User" / "mcp.json"),
        ]
    elif system == "Darwin":
        app_support = home / "Library" / "Application Support"
        paths = [
            ("claude", app_support / "Claude" / "claude_desktop_config.json"),
            ("cursor", home / ".cursor" / "mcp.json"),
            ("vscode", app_support / "Code" / "User" / "mcp.json"),
            ("vscode", app_support / "Code - Insiders" / "User" / "mcp.json"),
        ]
    else:
        config_home = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
        paths = [
            ("claude", config_home / "Claude" / "claude_desktop_config.json"),
            ("cursor", home / ".cursor" / "mcp.json"),
            ("vscode", config_home / "Code" / "User" / "mcp.json"),
            ("vscode", config_home / "Code - Insiders" / "User" / "mcp.json"),
        ]
    paths.append(("vscode", cwd / ".vscode" / "mcp.json"))
    seen: set[Path] = set()
    unique = []
    for client, path in paths:
        normalized = path.resolve(strict=False)
        if normalized not in seen:
            unique.append((client, path))
            seen.add(normalized)
    return unique


def existing_config_paths(
    system: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> list[tuple[str, Path]]:
    """Return only recognized client config paths that currently exist as files."""
    return [
        (client, path)
        for client, path in default_config_paths(system, home, environ, cwd)
        if path.is_file()
    ]


def parse_config_document(document: object, client: str = "auto") -> dict:
    """Normalize supported MCP client server entries and collect per-entry issues."""
    if not isinstance(document, dict):
        raise ValueError("Config file must contain a JSON object")
    if client not in (*CLIENTS, "auto"):
        raise ValueError("Client must be auto, claude, cursor, or vscode")
    if client == "auto":
        client = "vscode" if isinstance(document.get("servers"), dict) else (
            "claude" if isinstance(document.get("mcpServers"), dict) else "auto"
        )
    root_key = "servers" if client == "vscode" else "mcpServers"
    entries = document.get(root_key)
    if not isinstance(entries, dict):
        raise ValueError(f"Config must contain a '{root_key}' object")

    servers = []
    issues = []
    for name, config in entries.items():
        display_name = name if isinstance(name, str) and name.strip() else "(unnamed server)"
        if not isinstance(config, dict):
            issues.append({"name": display_name, "message": "Server entry must be an object"})
            continue
        server, issue = _normalize_server(display_name, config)
        if issue:
            issues.append({"name": display_name, "message": issue})
        else:
            servers.append(server)
    return {"client": client, "servers": servers, "issues": issues}


def _normalize_server(name: str, config: dict) -> tuple[dict | None, str | None]:
    command = config.get("command")
    url = config.get("url")
    transport = config.get("type", config.get("transport"))
    if transport is None:
        transport = "http" if url else "stdio" if command else None
    if isinstance(transport, str):
        transport = transport.lower().replace("_", "-")
    if transport in ("streamable-http", "streamablehttp"):
        transport = "http"
    if transport not in ("stdio", "http", "sse"):
        return None, "Transport must be stdio, http, or sse"

    env = config.get("env", {})
    headers = config.get("headers", {})
    args = config.get("args", [])
    if not isinstance(env, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in env.items()
    ):
        return None, "Environment variables must map strings to strings"
    if not isinstance(headers, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
    ):
        return None, "Headers must map strings to strings"
    if not isinstance(args, list) or not all(isinstance(value, str) for value in args):
        return None, "Arguments must be a list of strings"
    cwd = config.get("cwd")
    if cwd is not None and not isinstance(cwd, str):
        return None, "Working directory must be a string"

    server = {
        "name": name[:120],
        "transport": transport,
        "command": command if isinstance(command, str) else None,
        "args": args,
        "cwd": cwd,
        "url": url if isinstance(url, str) else None,
        "env": env,
        "headers": headers,
        "auth_type": "none",
        "auth_token": None,
        "auth_header": "X-API-Key",
        "connect_timeout": 10,
        "call_timeout": 15,
    }
    if transport == "stdio" and (not isinstance(command, str) or not command.strip()):
        return None, "Command is required for stdio servers"
    if transport in ("http", "sse") and (not isinstance(url, str) or not url.strip()):
        return None, "URL is required for HTTP servers"
    return server, None


def read_config_file(path: Path, client: str) -> dict:
    """Read and normalize a client config file while enforcing a small size limit."""
    try:
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise ValueError(f"Config file exceeds the {MAX_CONFIG_BYTES // 1024 // 1024} MB limit")
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read config file: {error}") from error
    return parse_config_document(document, client)
