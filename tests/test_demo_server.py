import unittest

from examples.demo_server import parse_config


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


if __name__ == "__main__":
    unittest.main()
