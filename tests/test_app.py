import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient


ROOT = Path(__file__).resolve().parent.parent


class ToolMeshAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_data_dir = os.environ.get("TOOLMESH_DATA")
        cls._data_dir = tempfile.TemporaryDirectory()
        os.environ["TOOLMESH_DATA"] = cls._data_dir.name

        from toolmesh import app

        cls.app_module = app

    @classmethod
    def tearDownClass(cls):
        if cls._old_data_dir is None:
            os.environ.pop("TOOLMESH_DATA", None)
        else:
            os.environ["TOOLMESH_DATA"] = cls._old_data_dir
        cls._data_dir.cleanup()

    def setUp(self):
        with self.app_module.db.connect() as connection:
            connection.execute("DELETE FROM runs")
            connection.execute("DELETE FROM servers")
        self.client = TestClient(self.app_module.app, base_url="http://127.0.0.1")

    def tearDown(self):
        self.client.close()

    def _demo_server_data(self, env):
        return {
            "name": self.app_module.DEMO_SERVER_NAME,
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(ROOT / "examples" / "demo_server.py")],
            "cwd": str(ROOT),
            "env": env,
            "headers": {},
        }

    def test_demo_profile_adds_key_when_created(self):
        response = self.client.post("/api/servers/demo")

        self.assertEqual(response.status_code, 201)
        server = self.app_module.db.get_server(response.json()["id"])
        self.assertEqual(server["env"]["DEMO_API_KEY"], self.app_module.DEMO_API_KEY)
        self.assertEqual(response.json()["env"]["DEMO_API_KEY"], "********")

    def test_demo_profiles_are_deduplicated_without_losing_run_history(self):
        first = self.app_module.db.save_server(self._demo_server_data({}))
        duplicate = self.app_module.db.save_server(
            self._demo_server_data({"DEMO_API_KEY": "custom-demo-key"})
        )
        first_run = self.app_module.db.create_run(first["id"], {})
        duplicate_run = self.app_module.db.create_run(duplicate["id"], {})

        self.app_module.ensure_bundled_demo_server_keys()
        self.app_module.ensure_bundled_demo_server_keys()

        sample_servers = [
            server for server in self.app_module.db.list_servers()
            if self.app_module.is_bundled_demo_server(server)
        ]
        self.assertEqual(len(sample_servers), 1)
        canonical = sample_servers[0]
        self.assertEqual(canonical["env"]["DEMO_API_KEY"], "custom-demo-key")
        self.assertEqual(
            {run["id"] for run in self.app_module.db.list_runs(canonical["id"])},
            {first_run, duplicate_run},
        )
        self.assertIsNone(self.app_module.db.get_server(duplicate["id"] if duplicate["id"] != canonical["id"] else first["id"]))

    def test_demo_endpoint_reuses_sample_with_a_custom_name(self):
        existing = self.app_module.db.save_server(self._demo_server_data({}))
        existing["name"] = "My local sample"
        self.app_module.db.save_server(existing, existing["id"])

        response = self.client.post("/api/servers/demo")
        repeated_response = self.client.post("/api/servers/demo")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(response.json()["id"], existing["id"])
        self.assertEqual(repeated_response.json()["id"], existing["id"])
        self.assertEqual(len(self.app_module.db.list_servers()), 1)

    def test_health_endpoint_reports_ok(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_server_badge_is_downloadable_before_and_after_a_completed_run(self):
        server = self.app_module.db.save_server({"name": "Badge demo", "transport": "stdio"})

        untested = self.client.get(f"/api/servers/{server['id']}/badge.svg")

        self.assertEqual(untested.status_code, 200)
        self.assertEqual(untested.headers["content-type"], "image/svg+xml")
        self.assertIn("MCP compatibility: not tested", untested.text)
        self.assertIn("attachment; filename=", untested.headers["content-disposition"])

        run_id = self.app_module.db.create_run(server["id"], {})
        self.app_module.db.finish_run(run_id, {"summary": {"score": 92}})
        response = self.client.get(f"/api/servers/{server['id']}/badge.svg")

        self.assertEqual(response.status_code, 200)
        self.assertIn("MCP compatibility: 92/100", response.text)
        self.assertIn("#1f8a5b", response.text)
        self.assertEqual(self.client.get("/api/servers/missing/badge.svg").status_code, 404)

    def test_config_import_requires_preview_and_saves_confirmed_profiles(self):
        preview = self.client.post("/api/import-configs/preview", json={
            "client": "claude",
            "source": "claude_desktop_config.json",
            "document": {
                "mcpServers": {
                    "Imported local": {
                        "command": sys.executable,
                        "args": [str(ROOT / "examples" / "demo_server.py")],
                        "env": {"DEMO_API_KEY": "imported-secret"},
                    },
                },
            },
        })

        self.assertEqual(preview.status_code, 200)
        candidate = preview.json()["servers"][0]
        self.assertEqual(candidate["transport"], "stdio")
        self.assertEqual(candidate["env"]["DEMO_API_KEY"], "imported-secret")
        self.assertEqual(self.app_module.db.list_servers(), [])

        imported = self.client.post("/api/import-configs/import", json={"servers": [candidate]})

        self.assertEqual(imported.status_code, 201)
        self.assertEqual(imported.json()["servers"][0]["name"], "Imported local")
        self.assertEqual(imported.json()["servers"][0]["env"]["DEMO_API_KEY"], "********")
        self.assertEqual(
            self.app_module.db.get_server(imported.json()["servers"][0]["id"])["env"]["DEMO_API_KEY"],
            "imported-secret",
        )

    def test_config_import_detect_endpoint_reads_known_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "mcp.json"
            path.write_text(
                '{"mcpServers":{"Detected":{"command":"python"}}}',
                encoding="utf-8",
            )
            with patch("toolmesh.app.existing_config_paths", return_value=[("cursor", path)]):
                response = self.client.get("/api/import-configs/detect")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["files"][0]["servers"][0]["name"], "Detected")

    def test_config_import_rejects_malformed_profiles_without_saving_any(self):
        response = self.client.post("/api/import-configs/import", json={
            "servers": [
                {"name": "Valid", "transport": "stdio", "command": "python"},
                {"name": "Invalid", "transport": "http"},
            ],
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.app_module.db.list_servers(), [])

    def test_demo_profile_repairs_missing_key_on_existing_configuration(self):
        existing = self.app_module.db.save_server(self._demo_server_data({}))

        response = self.client.post("/api/servers/demo")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], existing["id"])
        server = self.app_module.db.get_server(existing["id"])
        self.assertEqual(server["env"]["DEMO_API_KEY"], self.app_module.DEMO_API_KEY)

    def test_demo_profile_preserves_existing_key(self):
        existing = self.app_module.db.save_server(self._demo_server_data({"DEMO_API_KEY": "custom-demo-key"}))

        response = self.client.post("/api/servers/demo")

        self.assertEqual(response.status_code, 200)
        server = self.app_module.db.get_server(existing["id"])
        self.assertEqual(server["env"]["DEMO_API_KEY"], "custom-demo-key")

    def test_startup_migration_repairs_legacy_profile_by_script_path(self):
        legacy = self._demo_server_data({})
        legacy["name"] = "TOOLMESH demo server"
        existing = self.app_module.db.save_server(legacy)

        self.app_module.ensure_bundled_demo_server_keys()

        server = self.app_module.db.get_server(existing["id"])
        self.assertEqual(server["env"]["DEMO_API_KEY"], self.app_module.DEMO_API_KEY)

    def test_server_creation_rejects_malformed_field_types(self):
        invalid_payloads = [
            {"name": 7, "transport": "stdio", "command": sys.executable},
            {"name": "Demo", "transport": "stdio", "command": sys.executable, "args": "server.py"},
            {"name": "Demo", "transport": "stdio", "command": sys.executable, "args": ["server.py", 7]},
            {"name": "Demo", "transport": "stdio", "command": sys.executable, "env": []},
        ]

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post("/api/servers", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())

    def test_sse_profile_auth_and_timeout_settings_are_saved_and_masked(self):
        response = self.client.post(
            "/api/servers",
            json={
                "name": "SSE server",
                "transport": "sse",
                "url": "https://example.test/sse",
                "auth_type": "api_key",
                "auth_token": "api-key-test-secret",
                "auth_header": "X-Custom-Key",
                "connect_timeout": 23,
                "call_timeout": 47,
            },
        )

        self.assertEqual(response.status_code, 201)
        public = response.json()
        stored = self.app_module.db.get_server(public["id"])
        self.assertEqual(public["transport"], "sse")
        self.assertEqual(public["auth_token"], "********")
        self.assertEqual(stored["auth_type"], "api_key")
        self.assertEqual(stored["auth_token"], "api-key-test-secret")
        self.assertEqual(stored["auth_header"], "X-Custom-Key")
        self.assertEqual(stored["connect_timeout"], 23)
        self.assertEqual(stored["call_timeout"], 47)
        self.assertNotIn("api-key-test-secret", str(public))

    def test_profile_update_preserves_masked_auth_token(self):
        saved = self.app_module.db.save_server({
            "name": "Bearer server",
            "transport": "http",
            "url": "https://example.test/mcp",
            "auth_type": "bearer",
            "auth_token": "preserved-bearer-secret",
        })

        response = self.client.put(
            f"/api/servers/{saved['id']}",
            json={
                "name": "Bearer server",
                "transport": "http",
                "url": "https://example.test/mcp",
                "auth_type": "bearer",
                "auth_token": "********",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.app_module.db.get_server(saved["id"])["auth_token"], "preserved-bearer-secret")

    def test_connection_test_reports_diagnostic_without_creating_a_server_or_run(self):
        response = self.client.post(
            "/api/test-connection",
            json={
                "name": "Missing command",
                "transport": "stdio",
                "command": "toolmesh-no-such-command",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["ok"])
        self.assertEqual(response.json()["failures"][0]["diagnostic_category"], "command_not_found")
        self.assertTrue(response.json()["failures"][0]["hint"])
        self.assertEqual(self.app_module.db.list_servers(), [])
        self.assertEqual(self.app_module.db.list_runs(), [])

    def test_database_adds_transport_settings_to_legacy_schema(self):
        with tempfile.TemporaryDirectory() as old_data_dir:
            old_path = Path(old_data_dir) / "legacy.db"
            connection = sqlite3.connect(old_path)
            try:
                connection.executescript("""
                    CREATE TABLE servers (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, transport TEXT NOT NULL,
                        command TEXT, args TEXT, cwd TEXT, url TEXT, env TEXT, headers TEXT,
                        created_at TEXT, updated_at TEXT
                    );
                    CREATE TABLE runs (
                        id TEXT PRIMARY KEY, server_id TEXT NOT NULL, status TEXT NOT NULL,
                        started_at TEXT, finished_at TEXT, options TEXT, summary TEXT, result TEXT, log TEXT
                    );
                """)
            finally:
                connection.close()
            with patch.object(self.app_module.db, "DATA_DIR", Path(old_data_dir)), patch.object(
                self.app_module.db, "DB_PATH", old_path
            ):
                self.app_module.db.init()
                with self.app_module.db.connect() as connection:
                    columns = {row["name"] for row in connection.execute("PRAGMA table_info(servers)")}

            self.assertTrue({
                "auth_type", "auth_token", "auth_header", "connect_timeout", "call_timeout",
            }.issubset(columns))

    def test_server_update_rejects_malformed_environment_mappings(self):
        server = self.client.post(
            "/api/servers",
            json={"name": "Test server", "transport": "stdio", "command": sys.executable},
        ).json()
        payload = {
            "name": "Test server",
            "transport": "stdio",
            "command": sys.executable,
        }

        invalid_env = self.client.put(f"/api/servers/{server['id']}", json={**payload, "env": []})
        self.assertEqual(invalid_env.status_code, 400)
        self.assertEqual(invalid_env.json()["error"], "env must be an object")

        invalid_headers = self.client.put(f"/api/servers/{server['id']}", json={**payload, "headers": []})
        self.assertEqual(invalid_headers.status_code, 400)
        self.assertEqual(invalid_headers.json()["error"], "headers must be an object")

    def test_server_lifecycle_and_global_run_listing(self):
        created = self.client.post(
            "/api/servers",
            json={"name": "Lifecycle server", "transport": "stdio", "command": sys.executable},
        )
        self.assertEqual(created.status_code, 201)
        server = created.json()

        updated = self.client.put(
            f"/api/servers/{server['id']}",
            json={"name": "Edited server", "transport": "stdio", "command": sys.executable},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["name"], "Edited server")
        self.assertEqual(len(self.client.get("/api/servers").json()), 1)
        self.assertEqual(self.client.get("/api/runs").json(), [])

        deleted = self.client.delete(f"/api/servers/{server['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/servers").json(), [])

    def test_server_configuration_masks_credentials_and_preserves_them_on_edit(self):
        url = "https://user:password@example.com/mcp?access_token=query-secret&region=west"
        args = ["--api-key", "command-line-token-123", "--mode=check"]
        created = self.client.post(
            "/api/servers",
            json={
                "name": "Credentialed server",
                "transport": "http",
                "url": url,
                "args": args,
            },
        )
        self.assertEqual(created.status_code, 201)
        server = created.json()

        self.assertEqual(server["url"], "https://example.com/mcp?access_token=********&region=west")
        self.assertEqual(server["args"], ["--api-key", "********", "--mode=check"])
        self.assertNotIn("password", str(server))
        self.assertNotIn("query-secret", str(server))
        self.assertNotIn("command-line-token-123", str(server))

        updated = self.client.put(f"/api/servers/{server['id']}", json=server)
        self.assertEqual(updated.status_code, 200)
        stored = self.app_module.db.get_server(server["id"])
        self.assertEqual(stored["url"], url)
        self.assertEqual(stored["args"], args)

    def test_cross_port_local_origin_cannot_post_state_changes(self):
        payload = {"name": "Origin test", "transport": "stdio", "command": sys.executable}

        rejected = self.client.post(
            "/api/servers",
            json=payload,
            headers={"origin": "http://127.0.0.1:9000"},
        )
        self.assertEqual(rejected.status_code, 403)

        accepted = self.client.post(
            "/api/servers",
            json=payload,
            headers={"origin": "http://127.0.0.1"},
        )
        self.assertEqual(accepted.status_code, 201)

    def test_run_endpoint_rejects_invalid_json_non_objects_and_bad_options(self):
        server = self.client.post(
            "/api/servers",
            json={"name": "Test server", "transport": "stdio", "command": sys.executable},
        ).json()
        url = f"/api/servers/{server['id']}/runs"

        invalid_json = self.client.post(
            url,
            content=b"{",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(invalid_json.status_code, 400)
        self.assertEqual(invalid_json.json()["error"], "Request body must be valid JSON")

        non_object = self.client.post(url, json=[])
        self.assertEqual(non_object.status_code, 400)
        self.assertEqual(non_object.json()["error"], "Request body must be a JSON object")

        invalid_arguments = self.client.post(url, json={"tool_args": []})
        self.assertEqual(invalid_arguments.status_code, 400)

        invalid_timeout = self.client.post(url, json={"call_timeout": "not-a-number"})
        self.assertEqual(invalid_timeout.status_code, 400)

        invalid_consent = self.client.post(
            url,
            json={"execute_mode": "all", "consent": "false"},
        )
        self.assertEqual(invalid_consent.status_code, 400)

        invalid_version_matrix = self.client.post(url, json={"version_matrix": "false"})
        self.assertEqual(invalid_version_matrix.status_code, 400)

    def test_advanced_probes_require_all_mode_selection_and_separate_consent(self):
        server = self.client.post(
            "/api/servers",
            json={"name": "Test server", "transport": "stdio", "command": sys.executable},
        ).json()
        url = f"/api/servers/{server['id']}/runs"
        base = {"execute_mode": "all", "consent": True, "negative_tests": True}

        no_selection = self.client.post(
            url,
            json={**base, "unsafe_probe_consent": True},
        )
        self.assertEqual(no_selection.status_code, 400)

        no_probe_consent = self.client.post(
            url,
            json={**base, "tool_selection": ["lookup_customer"]},
        )
        self.assertEqual(no_probe_consent.status_code, 400)

        wrong_mode = self.client.post(
            url,
            json={
                **base,
                "execute_mode": "read_only",
                "tool_selection": ["lookup_customer"],
                "unsafe_probe_consent": True,
            },
        )
        self.assertEqual(wrong_mode.status_code, 400)

        invalid_selection = self.client.post(
            url,
            json={
                **base,
                "tool_selection": ["lookup_customer", "lookup_customer"],
                "unsafe_probe_consent": True,
            },
        )
        self.assertEqual(invalid_selection.status_code, 400)

    def test_unsafe_tool_execution_requires_explicit_safe_mode_opt_out(self):
        server = self.client.post(
            "/api/servers",
            json={
                "name": "Missing test server",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(ROOT / "missing-server.py")],
            },
        ).json()
        url = f"/api/servers/{server['id']}/runs"
        base = {"execute_mode": "all", "consent": True, "version_matrix": False}

        no_unsafe_consent = self.client.post(
            url,
            json={**base, "safe_mode": False},
        )
        self.assertEqual(no_unsafe_consent.status_code, 400)

        unsafe_consent_with_safe_mode = self.client.post(
            url,
            json={**base, "safe_mode": True, "unsafe_tool_consent": True},
        )
        self.assertEqual(unsafe_consent_with_safe_mode.status_code, 400)

        accepted = self.client.post(
            url,
            json={**base, "safe_mode": False, "unsafe_tool_consent": True},
        )
        self.assertEqual(accepted.status_code, 202)
        run = self.app_module.db.get_run(accepted.json()["id"])
        self.assertFalse(run["options"]["safe_mode"])
        self.assertTrue(run["options"]["unsafe_tool_consent"])
        deadline = time.monotonic() + 5
        while run["status"] in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.01)
            run = self.app_module.db.get_run(accepted.json()["id"])
        self.assertNotIn(run["status"], ("queued", "running"))

    def test_run_options_redact_secret_arguments_before_persistence(self):
        server = self.client.post(
            "/api/servers",
            json={
                "name": "Test server",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(ROOT / "missing-server.py")],
            },
        ).json()

        response = self.client.post(
            f"/api/servers/{server['id']}/runs",
            json={
                "execute_mode": "all",
                "consent": True,
                "version_matrix": False,
                "tool_args": {"lookup_customer": {"api_key": "persisted-secret-value"}},
            },
        )

        self.assertEqual(response.status_code, 202)
        run = self.app_module.db.get_run(response.json()["id"])
        self.assertEqual(
            run["options"]["tool_args"]["lookup_customer"]["api_key"],
            "[REDACTED]",
        )
        deadline = time.monotonic() + 5
        while run["status"] in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.01)
            run = self.app_module.db.get_run(response.json()["id"])
        self.assertNotIn(run["status"], ("queued", "running"))

    def test_compare_api_requires_completed_runs_from_the_same_server(self):
        first_server = self.app_module.db.save_server({"name": "First", "transport": "stdio"})
        other_server = self.app_module.db.save_server({"name": "Other", "transport": "stdio"})
        baseline = {
            "summary": {"score": 80},
            "checks": [{"id": "INIT-001", "name": "Handshake", "status": "pass"}],
            "tools": [],
            "tool_executions": [],
        }
        current = {
            "summary": {"score": 50},
            "checks": [
                {"id": "INIT-001", "name": "Handshake", "status": "pass"},
                {"id": "EXEC-001", "name": "Tool call", "target": "lookup", "status": "fail"},
            ],
            "tools": [],
            "tool_executions": [],
        }
        base_id = self.app_module.db.create_run(first_server["id"], {})
        head_id = self.app_module.db.create_run(first_server["id"], {})
        other_id = self.app_module.db.create_run(other_server["id"], {})
        pending_id = self.app_module.db.create_run(first_server["id"], {})
        self.app_module.db.finish_run(base_id, baseline)
        self.app_module.db.finish_run(head_id, current)
        self.app_module.db.finish_run(other_id, baseline)

        same_server = self.client.get(f"/api/compare?base={base_id}&head={head_id}")
        cross_server = self.client.get(f"/api/compare?base={base_id}&head={other_id}")
        incomplete = self.client.get(f"/api/compare?base={base_id}&head={pending_id}")

        self.assertEqual(same_server.status_code, 200)
        self.assertTrue(same_server.json()["has_regressions"])
        self.assertEqual(cross_server.status_code, 400)
        self.assertIn("same server", cross_server.json()["error"])
        self.assertEqual(incomplete.status_code, 409)

    def test_database_connection_closes_after_context_exit(self):
        with self.app_module.db.connect() as connection:
            connection.execute("SELECT 1")

        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
