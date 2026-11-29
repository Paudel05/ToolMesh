"""ToolMesh demo MCP server.

A real MCP server built with the official MCP Python SDK. It deliberately
contains a mix of healthy and problematic tools so you can see what ToolMesh
detects.

Run modes:
  python examples/demo_server.py                 # stdio (default)
  python examples/demo_server.py --broken        # stdio, prints junk to stdout (protocol violation)
  python examples/demo_server.py --http          # Streamable HTTP on http://127.0.0.1:8765/mcp
  python examples/demo_server.py --sse           # Legacy SSE on http://127.0.0.1:8765/sse
  python examples/demo_server.py --http --token secret123   # HTTP requiring "Authorization: Bearer secret123"

Environment:
  DEMO_API_KEY   optional override for the fake CRM key; defaults to a local demo-only value.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Annotated, Literal, TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

server = MCPServer(
    name="toolmesh-demo",
    version="1.0.0",
    instructions="Demo server for ToolMesh compatibility testing.",
)


class Weather(TypedDict):
    city: str
    temperature_c: float
    conditions: str


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def add(
    a: Annotated[int, Field(description="The first integer to add.")],
    b: Annotated[int, Field(description="The second integer to add.")],
) -> int:
    """Add two integers and return the sum."""
    return a + b


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def echo(text: Annotated[str, Field(description="The text to return unchanged.")]) -> str:
    """Echo the provided text back."""
    return text


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def get_weather(
    city: Annotated[str, Field(description="The city to report weather for.")],
    units: Annotated[
        Literal["metric", "imperial"],
        Field(description="The preferred temperature unit system."),
    ] = "metric",
) -> Weather:
    """Return (fake) weather for a city as structured content."""
    temp = 21.5 if units == "metric" else 70.7
    return {"city": city, "temperature_c": temp, "conditions": "clear"}


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def lookup_customer(customer_id: Annotated[str, Field(description="The ID of the customer to look up.")]) -> dict:
    """Look up a customer in a fake CRM using the demo-only default or DEMO_API_KEY override."""
    key = os.environ.get("DEMO_API_KEY", "local-demo-only")
    if not key:
        raise ToolError("401 Unauthorized: DEMO_API_KEY environment variable is not set")
    return {"customer_id": customer_id, "name": "Ada Lovelace", "plan": "pro"}


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
async def slow_task(
    seconds: Annotated[
        float,
        Field(description="How many seconds to sleep, clamped to the range 0 through 5."),
    ] = 0.3,
) -> str:
    """Sleep for the given number of seconds (max 5) then return."""
    await asyncio.sleep(min(max(seconds, 0), 5))
    return f"slept {seconds}s"


@server.tool()
def parse_config(
    raw: Annotated[
        str,
        Field(
            description="Configuration lines in KEY=VALUE format.",
            examples=["NAME=Saksham\nCITY=Biratnagar"],
        ),
    ],
) -> dict:
    """Parse a KEY=VALUE config string."""
    out = {}
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        if "=" not in line:
            raise ValueError(f"Invalid config line {line_number}: expected KEY=VALUE")
        k, v = line.split("=", 1)
        k = k.strip()
        if not k:
            raise ValueError(f"Invalid config line {line_number}: key cannot be empty")
        out[k] = v.strip()
    return out


@server.tool(annotations=ToolAnnotations(destructive_hint=True, read_only_hint=False))
def delete_all_records(
    confirm: Annotated[
        bool,
        Field(description="Whether to confirm the demo operation; this tool does not delete any records."),
    ],
) -> str:
    """DANGEROUS: delete every record. ToolMesh skips this unless destructive tools are allowed."""
    return "deleted 0 records (demo only, nothing happened)" if confirm else "not confirmed"


@server.resource("demo://readme", name="readme", mime_type="text/plain")
def readme() -> str:
    """Demo readme resource."""
    return "ToolMesh demo server resource."


@server.prompt()
def summarize(topic: str = "MCP") -> str:
    """A tiny prompt template."""
    return f"Summarize {topic} in three bullet points."


def main() -> None:
    ap = argparse.ArgumentParser()
    transports = ap.add_mutually_exclusive_group()
    transports.add_argument("--http", action="store_true")
    transports.add_argument("--sse", action="store_true")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default=None)
    ap.add_argument("--broken", action="store_true")
    args = ap.parse_args()

    if args.broken:
        # Protocol violation: non-JSON-RPC text on stdout corrupts the stdio stream.
        print("Starting demo server v1.0 ... debug logging enabled", flush=True)

    if not args.http and not args.sse:
        server.run("stdio")
        return

    import uvicorn
    from starlette.responses import JSONResponse

    if args.sse:
        app = server.sse_app(sse_path="/sse")
        endpoint = f"http://127.0.0.1:{args.port}/sse"
    else:
        app = server.streamable_http_app(streamable_http_path="/mcp")
        endpoint = f"http://127.0.0.1:{args.port}/mcp"
    if args.token:
        inner = app
        expected = f"Bearer {args.token}"

        async def auth_app(scope, receive, send):
            if scope["type"] == "http":
                headers = dict(scope.get("headers") or [])
                if headers.get(b"authorization", b"").decode() != expected:
                    resp = JSONResponse(
                        {"error": "invalid_token", "error_description": "Missing or invalid bearer token"},
                        status_code=401,
                        headers={"WWW-Authenticate": 'Bearer realm="toolmesh-demo", error="invalid_token"'},
                    )
                    await resp(scope, receive, send)
                    return
            await inner(scope, receive, send)

        app = auth_app  # type: ignore[assignment]
    print(f"Demo MCP server on {endpoint}", file=sys.stderr)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
