import os
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from examples.demo_server import lookup_customer, parse_config


class ParseConfigTests(unittest.TestCase):
    def test_parses_and_strips_keys_and_values_splitting_only_once(self):
        self.assertEqual(parse_config("  HOST = example.com  \nTOKEN=a=b"), {
            "HOST": "example.com",
            "TOKEN": "a=b",
        })

    def test_ignores_blank_lines(self):
        self.assertEqual(parse_config("\n  \t\nKEY=value\n"), {"KEY": "value"})

    def test_rejects_line_without_equals_with_line_number(self):
        with self.assertRaisesRegex(ValueError, r"line 2: expected KEY=VALUE"):
            parse_config("KEY=value\ninvalid")

    def test_rejects_empty_key_with_line_number(self):
        with self.assertRaisesRegex(ValueError, r"line 1: key cannot be empty"):
            parse_config("  =value")


class DemoServerCredentialTests(unittest.TestCase):
    def test_lookup_customer_works_with_demo_default_when_env_is_unset(self):
        with patch.dict(os.environ, {}, clear=True):
            result = lookup_customer("customer-1")

        self.assertEqual(result["customer_id"], "customer-1")
        self.assertEqual(result["name"], "Ada Lovelace")

    def test_explicitly_empty_demo_key_returns_configuration_error(self):
        with patch.dict(os.environ, {"DEMO_API_KEY": ""}, clear=True):
            with self.assertRaisesRegex(ToolError, "DEMO_API_KEY environment variable is not set"):
                lookup_customer("customer-1")


if __name__ == "__main__":
    unittest.main()
