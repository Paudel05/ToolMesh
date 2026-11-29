from contextlib import redirect_stdout
from io import StringIO
import socket
import sys
import unittest
from unittest.mock import patch

import run_toolmesh
from run_toolmesh import find_available_port


class StartupPortTests(unittest.TestCase):
    def test_selects_next_bindable_port_when_requested_port_is_busy(self):
        occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            occupied.bind(("127.0.0.1", 0))
            busy_port = occupied.getsockname()[1]

            selected = find_available_port(busy_port)

            self.assertGreater(selected, busy_port)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", selected))
        finally:
            occupied.close()

    def test_rejects_ports_outside_the_tcp_range(self):
        with self.assertRaises(ValueError):
            find_available_port(0)

    def test_default_startup_opens_the_selected_dashboard_url(self):
        output = StringIO()
        with redirect_stdout(output):
            with (
                patch.object(sys, "argv", ["run_toolmesh.py", "--port", "8420"]),
                patch("run_toolmesh.find_available_port", return_value=8423),
                patch("run_toolmesh.threading.Timer") as timer,
                patch("run_toolmesh.webbrowser.open") as browser_open,
                patch("uvicorn.run") as uvicorn_run,
            ):
                run_toolmesh.main()

                uvicorn_run.assert_called_once_with(
                    "toolmesh.app:app",
                    host="127.0.0.1",
                    port=8423,
                    log_level="warning",
                )
                timer.return_value.start.assert_called_once_with()
                timer.call_args.args[1]()

        browser_open.assert_called_once_with("http://127.0.0.1:8423")
        self.assertIn("ToolMesh is ready", output.getvalue())
        self.assertIn("Port 8420 is busy; using port 8423", output.getvalue())
        self.assertIn("http://127.0.0.1:8423", output.getvalue())
