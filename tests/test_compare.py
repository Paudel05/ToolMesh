import unittest

from toolmesh.compare import compare


def _result(checks=None, tools=None, executions=None, score=75):
    return {
        "checks": checks or [],
        "tools": tools or [],
        "tool_executions": executions or [],
        "summary": {"score": score},
    }


class CompareTests(unittest.TestCase):
    def test_new_failure_is_reported_as_a_regression(self):
        baseline = _result(checks=[{
            "id": "INIT-001", "name": "Handshake", "status": "pass",
        }])
        current = _result(checks=[
            {"id": "INIT-001", "name": "Handshake", "status": "pass"},
            {"id": "EXEC-001", "name": "Tool call", "target": "lookup", "status": "fail",
             "message": "Invalid output"},
        ])

        diff = compare(baseline, current)

        self.assertTrue(diff["has_regressions"])
        self.assertEqual(len(diff["regressions"]), 1)
        self.assertEqual(diff["regressions"][0]["before"], "not present")
        self.assertEqual(diff["regressions"][0]["target"], "lookup")

    def test_schema_metadata_and_property_changes_are_reported(self):
        baseline = _result(tools=[{
            "name": "lookup",
            "description": "Find a customer",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
            "outputSchema": {"type": "object", "properties": {"name": {"type": "string"}}},
        }])
        current = _result(tools=[{
            "name": "lookup",
            "description": "Find a customer by identifier",
            "annotations": {"readOnlyHint": False},
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
            "outputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "id": {"type": "string"}}},
        }])

        diff = compare(baseline, current)

        self.assertTrue(diff["has_regressions"])
        schema = diff["schema_changed"][0]
        self.assertEqual(schema["changed_parameters"], ["id"])
        self.assertTrue(schema["input_schema_changed"])
        self.assertTrue(schema["output_schema_changed"])
        self.assertTrue(schema["breaking"])
        self.assertEqual(diff["tools_changed"][0]["tool"], "lookup")
        self.assertTrue(diff["tools_changed"][0]["description_changed"])
        self.assertTrue(diff["tools_changed"][0]["annotations_changed"])

    def test_tool_surface_and_significant_latency_changes_are_reported(self):
        baseline = _result(
            tools=[{"name": "old_tool"}, {"name": "lookup"}],
            executions=[{"tool": "lookup", "latency_ms": 100}],
        )
        current = _result(
            tools=[{"name": "new_tool"}, {"name": "lookup"}],
            executions=[{"tool": "lookup", "latency_ms": 250}],
        )

        diff = compare(baseline, current)

        self.assertEqual(diff["tools_added"], ["new_tool"])
        self.assertEqual(diff["tools_removed"], ["old_tool"])
        self.assertEqual(diff["latency_changes"], [{
            "tool": "lookup", "before_ms": 100, "after_ms": 250, "slower": True,
        }])
        self.assertTrue(diff["has_regressions"])

    def test_description_only_property_change_is_not_marked_breaking(self):
        baseline = _result(tools=[{
            "name": "lookup",
            "inputSchema": {"type": "object", "properties": {"id": {
                "type": "string", "description": "Customer key",
            }}},
        }])
        current = _result(tools=[{
            "name": "lookup",
            "inputSchema": {"type": "object", "properties": {"id": {
                "type": "string", "description": "Unique customer key",
            }}},
        }])

        diff = compare(baseline, current)

        self.assertEqual(diff["schema_changed"][0]["changed_parameters"], ["id"])
        self.assertEqual(diff["schema_changed"][0]["breaking_parameters"], [])
        self.assertFalse(diff["schema_changed"][0]["breaking"])
        self.assertFalse(diff["has_regressions"])


if __name__ == "__main__":
    unittest.main()
