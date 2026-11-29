import asyncio
import unittest
from types import SimpleNamespace

from toolmesh.engine import _all_pages


class PaginationTests(unittest.TestCase):
    def test_fetches_all_pages_for_any_supported_list(self):
        async def list_pages(params=None):
            cursor = params.cursor if params else None
            if cursor is None:
                return SimpleNamespace(resources=[{"uri": "demo://one"}], next_cursor="next")
            return SimpleNamespace(resources=[{"uri": "demo://two"}], next_cursor=None)

        items, pages, truncated = asyncio.run(_all_pages(list_pages, "resources"))

        self.assertEqual(items, [{"uri": "demo://one"}, {"uri": "demo://two"}])
        self.assertEqual(pages, 2)
        self.assertFalse(truncated)

    def test_reports_when_page_limit_leaves_more_results(self):
        async def list_pages(params=None):
            cursor = params.cursor if params else None
            return SimpleNamespace(items=[cursor or "first"], next_cursor=str((int(cursor) if cursor else 0) + 1))

        items, pages, truncated = asyncio.run(_all_pages(list_pages, "items", max_pages=2))

        self.assertEqual(items, ["first", "1"])
        self.assertEqual(pages, 2)
        self.assertTrue(truncated)


if __name__ == "__main__":
    unittest.main()
