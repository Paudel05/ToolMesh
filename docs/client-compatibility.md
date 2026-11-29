# MCP client setup and compatibility

## What ToolMesh connects to

ToolMesh is a local dashboard and MCP **client** for testing other MCP servers. It is not itself an MCP server, so Claude Desktop, VS Code, and other MCP hosts should be configured with the server you want to use, not with ToolMesh's dashboard URL.

The bundled demo can be launched directly by a client. Replace `C:\\ToolMesh` with the extracted project directory and use the Python interpreter where ToolMesh installed its dependencies.

## Claude Desktop (local stdio example)

The MCP local-server guide documents the Developer settings **Edit Config** flow and platform-specific config file locations. A Windows configuration for the bundled demo looks like:

```json
{
  "mcpServers": {
    "toolmesh-demo": {
      "command": "C:\\ToolMesh\\.venv\\Scripts\\python.exe",
      "args": ["C:\\ToolMesh\\examples\\demo_server.py"],
      "env": {
        "DEMO_API_KEY": "local-demo-only"
      }
    }
  }
}
```

On macOS/Linux, use the absolute path to `.venv/bin/python` and `examples/demo_server.py`. Restart Claude Desktop after editing the config and inspect its MCP server logs if startup fails. Claude Desktop releases also offer Desktop Extensions; follow the current in-app/vendor procedure if that is the supported path for your version.

The demo uses a fake local-only key when `DEMO_API_KEY` is unset, or accepts any non-empty override. `local-demo-only` is not a secret or production credential.

## VS Code (workspace stdio example)

Create `.vscode/mcp.json` in the workspace that contains ToolMesh:

```json
{
  "servers": {
    "toolmesh-demo": {
      "type": "stdio",
      "command": "${workspaceFolder}\\.venv\\Scripts\\python.exe",
      "args": ["${workspaceFolder}\\examples\\demo_server.py"],
      "env": {
        "DEMO_API_KEY": "local-demo-only"
      }
    }
  }
}
```

On macOS/Linux, change `command` to `${workspaceFolder}/.venv/bin/python` and the script path to `${workspaceFolder}/examples/demo_server.py`. Open VS Code's MCP server controls and inspect the server output after starting it. Workspace policy and VS Code version can affect whether a server is allowed to start.

## Other MCP clients

Most stdio clients need the same four pieces: command, arguments, working directory if needed, and explicitly configured environment. For a remote server, use its Streamable HTTP or legacy SSE endpoint and the client's supported authentication mechanism. Avoid putting credentials in source-controlled config.

## Verified scope and limitations

- **Verified here:** ToolMesh's automated tests run its reference client (official MCP Python SDK 2.3.0) against the bundled demo over stdio, authenticated Streamable HTTP, and legacy SSE. Current local results, including safety-limited skipped checks, are recorded in [verification status](verification.md).
- **Not certified:** Claude Desktop, VS Code, Cursor, or another third-party host has not been launched in this environment. The JSON snippets are based on vendor/MCP configuration docs, not observed client executions.
- **Protocol scope:** the current SDK run negotiates through `2025-11-25`; the newer `2026-07-28` protocol revision and its stateless transport behavior are not tested by this ToolMesh version.
- **Transport scope:** ToolMesh tests stdio, Streamable HTTP, and legacy SSE. Interactive OAuth, sampling, elicitation round-trips, and client-specific UI behavior are not covered.

For current client syntax and trust requirements, see [Claude Desktop local-server guidance](https://modelcontextprotocol.io/docs/develop/connect-local-servers), [VS Code MCP server guidance](https://code.visualstudio.com/docs/agent-customization/mcp-servers), and the [MCP Inspector](https://modelcontextprotocol.io/docs/tools/inspector). Client settings change over time; consult the current vendor docs before distributing a config.
