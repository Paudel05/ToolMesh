# Contributing

Thanks for helping improve ToolMesh. Keep changes focused, preserve Windows
support, and avoid sending server configuration or credentials to external
services. ToolMesh does not sandbox processes that it tests.

## Development setup

Windows PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check toolmesh tests run_toolmesh.py
```

macOS/Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check toolmesh tests run_toolmesh.py
```

The end-to-end smoke test starts the bundled demo server and deliberately
exercises authentication and stdio-protocol failures:

```sh
python tests/smoke_test.py
```

## Pull requests

- Add or update focused pytest coverage for behavior changes.
- Keep report and log output free of configured secrets and raw tool payloads.
- Update user-facing documentation and `docs/ROADMAP_PROGRESS.md` when relevant.
- Run the tests, smoke test, Ruff, and `python -m pip check` before submitting.
- Never add real tokens, private server configurations, generated databases, or
  local `.venv` files to a change.
