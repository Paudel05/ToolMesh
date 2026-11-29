import unittest

from toolmesh.diagnostics import (
    MASK,
    classify,
    collect_secrets,
    mask_command_args,
    mask_mapping,
    mask_url,
    redact,
    redact_sensitive_fields,
)
from toolmesh.engine import Recorder, root_cause_line, run_suite
import anyio


class SecretHandlingTests(unittest.TestCase):
    def test_failures_receive_specific_diagnostic_categories(self):
        cases = [
            (FileNotFoundError("missing executable"), "command_not_found"),
            (TimeoutError("timed out"), "timeout"),
            (ConnectionRefusedError("connection refused"), "connection_refused"),
            (RuntimeError("401 Unauthorized"), "auth_error"),
            (RuntimeError("Invalid JSON-RPC response"), "invalid_json_rpc"),
            (RuntimeError("Traceback: server startup failed"), "process_crashed"),
        ]

        for error, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(classify(error)["diagnostic_category"], expected)

    def test_missing_environment_credentials_are_configuration_not_auth_errors(self):
        missing_env = classify(
            None,
            text="Error executing tool lookup_customer: 401 Unauthorized: "
            "DEMO_API_KEY environment variable is not set",
        )
        generic_missing_key = classify(RuntimeError("401 Unauthorized: missing API key"))
        invalid_key = classify(RuntimeError("401 Unauthorized: invalid API key"))

        self.assertEqual(missing_env["category"], "CONFIG")
        self.assertEqual(missing_env["diagnostic_category"], "configuration_error")
        self.assertIn("DEMO_API_KEY", missing_env["hint"])
        self.assertEqual(generic_missing_key["category"], "CONFIG")
        self.assertEqual(invalid_key["category"], "AUTH")

    def test_root_cause_line_reassembles_wrapped_server_log(self):
        server_log = (
            "INFO Tool 'lookup_customer' failed: server.py:453\n"
            " 'Error executing tool\n"
            " lookup_customer: 401 Unauthorized:\n"
            " DEMO_API_KEY environment variable is\n"
            " not set'"
        )

        self.assertEqual(
            root_cause_line(server_log),
            "Error executing tool lookup_customer: 401 Unauthorized: "
            "DEMO_API_KEY environment variable is not set",
        )

    def test_handshake_failure_includes_stderr_excerpt(self):
        recorder = Recorder(None)

        check = recorder.fail_exc(
            "INIT-001",
            "Handshake",
            "Initialize handshake",
            RuntimeError("unsupported initialize response"),
            "server stderr: startup diagnostic",
        )

        self.assertEqual(check["diagnostic_category"], "handshake_failed")
        self.assertEqual(check["stderr_excerpt"], "server stderr: startup diagnostic")
        self.assertTrue(check["hint"])

    def test_custom_tool_credentials_are_redacted_from_echoed_output(self):
        secret = "custom-token-value-123"
        secrets = collect_secrets({}, {"tool_args": {"lookup": {"api_key": secret}}})

        self.assertEqual(redact({"message": f"received {secret}"}, secrets)["message"], "received [REDACTED]")

    def test_sensitive_argument_fields_are_redacted_without_touching_other_values(self):
        result = redact_sensitive_fields({
            "api_key": "short",
            "nested": [{"password": "also-sensitive", "label": "visible"}],
        })

        self.assertEqual(result, {
            "api_key": "[REDACTED]",
            "nested": [{"password": "[REDACTED]", "label": "visible"}],
        })

    def test_long_environment_values_are_masked_for_api_responses(self):
        self.assertEqual(mask_mapping({"CUSTOM_SETTING": "long-custom-value-123"})["CUSTOM_SETTING"], MASK)
        self.assertEqual(mask_mapping({"MODE": "dev"})["MODE"], "dev")

    def test_command_line_credentials_are_masked_and_collected_for_redaction(self):
        secret = "command-line-token-123"
        args = ["--api-key", secret, "--mode=check", "PASSWORD=other-secret"]

        self.assertEqual(mask_command_args(args), ["--api-key", MASK, "--mode=check", f"PASSWORD={MASK}"])
        secrets = collect_secrets({"args": args})
        self.assertIn(secret, secrets)
        self.assertNotIn(secret, str(redact({"args": args}, secrets)))

    def test_url_credentials_and_sensitive_query_values_are_masked(self):
        url = "https://user:password@example.com/mcp?access_token=query-secret&region=west"

        masked = mask_url(url)

        self.assertEqual(masked, "https://example.com/mcp?access_token=********&region=west")
        self.assertNotIn("password", masked)
        self.assertNotIn("query-secret", masked)

    def test_run_result_redacts_custom_credentials(self):
        secret = "custom-token-value-456"
        result = anyio.run(
            run_suite,
            {"transport": "stdio", "command": "toolmesh-no-such-command"},
            {"tool_args": {"lookup_customer": {"api_key": secret}}, "version_matrix": False},
            None,
        )

        failure = next(check for check in result["checks"] if check["id"] == "CFG-002")
        self.assertEqual(failure["diagnostic_category"], "command_not_found")
        self.assertTrue(failure["hint"])
        self.assertEqual(failure["stderr_excerpt"], "")
        self.assertEqual(
            result["options"]["tool_args"]["lookup_customer"]["api_key"],
            "[REDACTED]",
        )
        self.assertNotIn(secret, str(result))


if __name__ == "__main__":
    unittest.main()
