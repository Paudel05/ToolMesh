"""Launch ToolMesh: python run_toolmesh.py [--port 8420] [--no-browser]"""

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def find_available_port(start_port: int, host: str = "127.0.0.1") -> int:
    """Return the first bindable TCP port at or above start_port."""
    if not 1 <= start_port <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    for port in range(start_port, 65536):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind((host, port))
            return port
        except OSError:
            continue
    raise OSError(f"No available port at or above {start_port}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="ToolMesh - MCP compatibility testing")
    ap.add_argument("--port", type=int, default=8420)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)

    if sys.version_info < (3, 10):
        print('ToolMesh needs Python 3.10 or newer.')
        sys.exit(1)
    try:
        import uvicorn  # noqa: F401
        import mcp  # noqa: F401
    except ImportError as e:
        print(f"Missing dependency: {e.name}. Run:  pip install -r requirements.txt")
        sys.exit(1)
    import uvicorn

    try:
        port = find_available_port(args.port)
    except (OSError, ValueError) as e:
        print(f"Could not find an available port: {e}")
        sys.exit(1)
    url = f"http://127.0.0.1:{port}"
    print("\n========================================")
    print("  ToolMesh is ready")
    if port != args.port:
        print(f"  Port {args.port} is busy; using port {port} instead.")
    print(f"  Dashboard: {url}")
    print("  Press Ctrl+C to stop.")
    print("========================================\n")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    # Bound to 127.0.0.1 only: ToolMesh launches local processes and must never be exposed to the network.
    uvicorn.run("toolmesh.app:app", host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
