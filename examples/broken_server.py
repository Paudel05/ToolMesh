"""Intentionally broken stdio MCP server for ToolMesh failure-detection demos.

Run with ``python examples/broken_server.py``. It starts the healthy demo
server after writing non-JSON-RPC text to stdout.
"""

import sys

from demo_server import main


if __name__ == "__main__":
    sys.argv.append("--broken")
    main()
