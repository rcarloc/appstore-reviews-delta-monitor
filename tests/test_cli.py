import json
import unittest
from unittest.mock import AsyncMock, patch

import cli


class TestAppStoreCli(unittest.TestCase):
    def test_format_csv_and_json(self):
        rows = [
            {
                "reviewKey": "us:1234:1",
                "reviewId": "1",
                "appId": "1234",
                "appName": "Demo",
                "country": "us",
                "rating": 1,
                "appVersion": "2.0",
                "painTags": ["crash_bug", "pricing_billing"],
                "title": "Crash",
                "content": "App crashed",
                "author": "alice",
                "updatedAt": "2026-12-22T00:00:00Z",
                "reviewUrl": "https://apps.apple.com/us/review?id=1",
            }
        ]
        csv_text = cli.format_rows(rows, "csv")
        self.assertIn("crash_bug,pricing_billing", csv_text)
        self.assertIn("us:1234:1", csv_text)
        parsed = json.loads(cli.format_rows(rows, "json"))
        self.assertEqual(parsed[0]["rating"], 1)

    def test_fetch_reviews_cli_mocked(self):
        sample_meta = {"appId": "1234", "appName": "Demo", "storeUrl": "https://apps.apple.com/us/app/id1234"}
        sample_reviews = [
            {"reviewKey": "us:1234:1", "rating": 2, "title": "Bug", "content": "Freezes", "appVersion": "1.0"},
            {"reviewKey": "us:1234:2", "rating": 5, "title": "Great", "content": "Works", "appVersion": "1.0"},
        ]
        with patch("cli.resolve_app", new=AsyncMock(return_value=sample_meta)), patch(
            "cli.fetch_reviews_for_country", new=AsyncMock(return_value=sample_reviews)
        ):
            import asyncio

            out = asyncio.run(
                cli.fetch_reviews_cli(
                    apps=["1234"], countries=["us"], pages=1, min_rating=1, max_rating=2, max_reviews=10
                )
            )
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["reviewKey"], "us:1234:1")


if __name__ == "__main__":
    unittest.main()
