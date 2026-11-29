# Import MCP client configurations

Open **Servers → Import configs** to inspect common local MCP client config
locations. ToolMesh checks the standard Claude Desktop, Cursor, and VS Code
paths for Windows, macOS, and Linux, plus the current workspace's
`.vscode/mcp.json`. It reads files only after you select **Find local config
files**.

You can also upload a JSON config file manually. Choose the client format or
leave **Auto-detect** selected. ToolMesh recognizes:

- Claude Desktop and Cursor `mcpServers` entries for stdio, HTTP, and SSE.
- VS Code `servers` entries, including stdio, HTTP, and SSE.

Review the preview, uncheck any entries you do not want, then select **Import
selected**. Invalid server entries are listed separately and are not imported.
Environment-variable and header values are hidden in the preview; saved
profiles remain on this computer and use the existing local SQLite storage.
Imports do not run or connect to a server. After import, open a profile and use
**Test connection** before running checks; it does not call tools.

The upload is limited to 2 MB. OAuth flows, client-specific input substitution,
and non-JSON configuration formats are not resolved by the importer. Values
such as `${input:token}` are preserved as literal strings for you to review.
