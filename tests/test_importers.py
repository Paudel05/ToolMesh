import json
import tempfile
import unittest
from pathlib import Path

from toolmesh.importers import default_config_paths, existing_config_paths, parse_config_document, read_config_file


class ImporterTests(unittest.TestCase):
    def test_claude_and_cursor_stdio_and_http_entries_are_normalized(self):
        parsed = parse_config_document({
            "mcpServers": {
                "Local tool": {
                    "command": "python",
                    "args": ["server.py"],
                    "cwd": "C:\\servers",
                    "env": {"TOKEN": "${input:token}"},
                },
                "Remote tool": {
                    "type": "http",
                    "url": "https://example.test/mcp",
                    "headers": {"Authorization": "Bearer ${input:token}"},
                },
            },
        }, "claude")

        self.assertEqual(parsed["client"], "claude")
        self.assertEqual(len(parsed["servers"]), 2)
        self.assertEqual(parsed["servers"][0]["args"], ["server.py"])
        self.assertEqual(parsed["servers"][0]["env"], {"TOKEN": "${input:token}"})
        self.assertEqual(parsed["servers"][1]["transport"], "http")
        self.assertEqual(parsed["servers"][1]["headers"]["Authorization"], "Bearer ${input:token}")
        self.assertEqual(parsed["issues"], [])

    def test_vscode_config_and_auto_detection_are_supported(self):
        document = {
            "servers": {
                "SSE server": {
                    "type": "sse",
                    "url": "https://example.test/sse",
                },
            },
        }

        explicit = parse_config_document(document, "vscode")
        automatic = parse_config_document(document)

        self.assertEqual(explicit["servers"][0]["transport"], "sse")
        self.assertEqual(automatic["client"], "vscode")

    def test_invalid_entries_are_reported_without_discarding_valid_entries(self):
        parsed = parse_config_document({
            "mcpServers": {
                "Valid": {"command": "python"},
                "Missing command": {"type": "stdio"},
                "Bad environment": {"command": "python", "env": {"TOKEN": 42}},
            },
        }, "cursor")

        self.assertEqual([server["name"] for server in parsed["servers"]], ["Valid"])
        self.assertEqual([issue["name"] for issue in parsed["issues"]], ["Missing command", "Bad environment"])

    def test_default_paths_cover_windows_macos_and_linux(self):
        home = Path("C:/Users/example")
        windows = dict(default_config_paths(
            "Windows", home, {"APPDATA": "C:/Users/example/AppData/Roaming"}, Path("C:/project")
        ))
        macos = dict(default_config_paths("Darwin", home, {}, home / "project"))
        linux = default_config_paths("Linux", home, {"XDG_CONFIG_HOME": "/home/example/.config"}, home)

        self.assertEqual(windows["claude"], Path("C:/Users/example/AppData/Roaming/Claude/claude_desktop_config.json"))
        self.assertEqual(macos["cursor"], home / ".cursor" / "mcp.json")
        self.assertIn(
            ("vscode", Path("/home/example/.config/Code/User/mcp.json")),
            linux,
        )

    def test_existing_paths_and_config_file_size_are_checked(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            path = home / "Claude" / "claude_desktop_config.json"
            path.parent.mkdir()
            path.write_text(
                "\ufeff" + json.dumps({"mcpServers": {"Local": {"command": "python"}}}),
                encoding="utf-8",
            )

            existing = existing_config_paths(
                "Windows", home, {"APPDATA": str(home)}, home / "project"
            )
            parsed = read_config_file(path, "claude")

        self.assertEqual(existing, [("claude", path)])
        self.assertEqual(parsed["servers"][0]["name"], "Local")


if __name__ == "__main__":
    unittest.main()
