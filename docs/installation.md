# Installation and operation

## Requirements

- Python 3.11 or newer. Python 3.11+ is recommended; Python 3.10 is end-of-life.
- Internet access is needed for the first dependency installation.
- ToolMesh's dashboard binds to `127.0.0.1` and opens in a local browser.

Package installs use the dependency ranges in `pyproject.toml`. The Windows
launcher uses exact direct-dependency pins from `requirements.txt`; neither
file is a fully hashed, transitive lock file.

## Windows

1. Extract the project to a writable folder.
2. Double-click `start_toolmesh.bat`, or run it from PowerShell with `.\start_toolmesh.bat`. You can also set up and launch manually:

   ```powershell
   cd C:\ToolMesh
   py -3 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e .
   .\.venv\Scripts\toolmesh.exe serve
   ```

3. ToolMesh opens the dashboard automatically. If port 8420 is busy, it chooses the next available port and prints the exact URL; open that URL if the browser did not open.
4. Stop the server with Ctrl+C in its terminal.

For a terminal-only launch, append `--no-browser`. Use `--port 9000` to choose another port.
The liveness endpoint is `http://127.0.0.1:<printed-port>/health` and returns `{"status":"ok"}` while the app is running.

## macOS and Linux

From the project directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/toolmesh serve
```

For a terminal-only launch, use `.venv/bin/python run_toolmesh.py --no-browser`. Stop with Ctrl+C.

## First run and demo

The dashboard starts with your server list and a clear **Add server** action. To try the bundled sample, choose **Add optional sample server** on an empty dashboard; sample profiles are opt-in and labeled. Select **All tools**, review and accept the execution notice, then run the checks. The demo's destructive tool is explicitly a no-op. The application generates a local demo-only `DEMO_API_KEY` for saved stdio profiles that point to `examples/demo_server.py`; it preserves existing values and masks them in the UI.

The standalone demo server uses a fake local-only default when `DEMO_API_KEY` is unset and accepts any non-empty override. This is demonstration behavior, not real authentication; never reuse it for a production service.

## Data location

By default, profiles and run history are stored in `data/toolmesh.db`. Set `TOOLMESH_DATA` to an absolute directory before launching to use another location:

```powershell
$env:TOOLMESH_DATA = 'D:\ToolMeshData'
.\.venv\Scripts\python.exe run_toolmesh.py --no-browser
```

```sh
TOOLMESH_DATA="$HOME/.local/share/toolmesh" .venv/bin/python run_toolmesh.py --no-browser
```

The Windows and macOS/Linux launch scripts remain available when you prefer
not to install the console command. For development tools, install the
optional extras with `python -m pip install -e ".[dev]"`.

The SQLite database contains server configuration and may contain credentials in plain text. Protect the directory with operating-system permissions and backups; see [architecture and security](architecture-and-security.md).

## Verify the install

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tests\smoke_test.py
```

The self-check launches the bundled stdio demo and deliberately exercises missing-credential and stdout-pollution failure cases. Its diagnostic traceback from the intentionally broken scenario is expected; the command should end with `ALL CHECKS PASSED`.

## Add a server

Use **Add server** and provide either:

- **Local process (stdio):** an executable command, one argument per line, optional working directory, and explicit environment variables.
- **Streamable HTTP or legacy SSE:** an endpoint URL, optional custom headers, Bearer/API-key authentication, connection timeout, and per-call timeout. Use HTTPS for remote endpoints; plain HTTP is only appropriate for trusted local test servers.

The **Test connection** button performs a discovery-only connection and MCP initialize handshake before saving; it never calls server tools.

ToolMesh runs the configured process with a small inherited system environment and only the extra variables saved with that profile. It does not sandbox the process.

### Windows: npm-installed servers

`npx` and `.cmd` wrappers can fail when ToolMesh starts them (for example an npm 404 from `npx`, or `Unknown transport: ...\name.cmd` from the server). The most reliable setup is to install the server globally and start it with `node` and the script path:
Then add the server with:

- **Command:** `node`
- **Arguments** (one per line): the full path to the package's `dist\index.js`, for example `C:\Users\<you>\AppData\Roaming\npm\node_modules\@modelcontextprotocol\server-everything\dist\index.js`, then `stdio` if the server takes a transport argument.

Check the path with `dir "$env:APPDATA\npm\node_modules\@modelcontextprotocol\server-everything\dist"`. The same pattern works for other npm-installed servers. If a server prints usage text to stdout, the **Clean stdout** check fails, which usually means its arguments are wrong.
