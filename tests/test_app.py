import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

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

    def test_database_connection_closes_after_context_exit(self):
        with self.app_module.db.connect() as connection:
            connection.execute("SELECT 1")

        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
