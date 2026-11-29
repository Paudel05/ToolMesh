import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import anyio

from toolmesh.engine import run_suite


ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo_server.py"


class HttpTransportTests(unittest.TestCase):
    def run_demo_transport(self, transport, *, token=None):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        command = [sys.executable, str(DEMO), "--port", str(port)]
        if transport == "http":
            command.append("--http")
        else:
            command.append("--sse")
        if token:
            command.extend(["--token", token])
        environment = {**os.environ, "DEMO_API_KEY": "toolmesh-integration-key"}
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    stderr = process.stderr.read() if process.stderr else ""
                    self.fail(f"Demo server exited before listening: {stderr}")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                self.fail(f"Demo server did not start listening on port {port}")

            config = {
                "transport": transport,
                "url": f"http://127.0.0.1:{port}/{'mcp' if transport == 'http' else 'sse'}",
                "headers": {},
                "auth_type": "none",
                "connect_timeout": 3,
            }
            if token:
                config.update(auth_type="bearer", auth_token=token)
            return anyio.run(
                run_suite,
                config,
                {
                    "execute_mode": "none",
                    "version_matrix": False,
                    "connect_timeout": 3,
                    "init_timeout": 5,
                    "call_timeout": 3,
                },
                None,
            )
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            if process.stderr:
                process.stderr.close()

    def test_streamable_http_transport_connects_and_authenticates(self):
        result = self.run_demo_transport("http", token="phase-two-demo-token")

        self.assertIsNotNone(result["protocol_version"])
        self.assertEqual(len(result["tools"]), 7)
        self.assertTrue(any(check["id"] == "INIT-001" and check["status"] == "pass" for check in result["checks"]))

    def test_legacy_sse_transport_connects(self):
        result = self.run_demo_transport("sse")

        self.assertIsNotNone(result["protocol_version"])
        self.assertEqual(len(result["tools"]), 7)
        self.assertTrue(any(check["id"] == "INIT-001" and check["status"] == "pass" for check in result["checks"]))


if __name__ == "__main__":
    unittest.main()
