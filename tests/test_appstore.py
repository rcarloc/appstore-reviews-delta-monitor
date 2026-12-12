import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx

from src.appstore import (
    apply_delta,
    detect_pain_tags,
    fetch_reviews_for_country,
    filter_reviews,
    normalize_rss_entries,
    parse_app_target,
    resolve_app,
)
from src.main import _sanitize_store_name, _state_key, run_actor


class TestAppStoreParser(unittest.TestCase):
    def test_parse_app_target(self):
        self.assertEqual(
            parse_app_target("https://apps.apple.com/us/app/notion-notes-tasks-ai/id1232780281"),
            ("1232780281", "us", None),
        )
        self.assertEqual(parse_app_target("https://apps.apple.com/gb/app/id389801252"), ("389801252", "gb", None))
        self.assertEqual(parse_app_target("1232780281"), ("1232780281", None, None))
        self.assertEqual(parse_app_target("id1232780281"), ("1232780281", None, None))
        self.assertEqual(parse_app_target("Notion"), (None, None, "Notion"))

    def test_detect_pain_tags(self):
        tags = detect_pain_tags(
            "App keeps crashing after update",
            "Very slow loading, login locked out, and overpriced subscription lost my sync data. Useless support.",
        )
        self.assertEqual(
            tags,
            ["crash_bug", "login_auth", "pricing_billing", "slow_performance", "support_ux", "sync_data_loss"],
        )

    def test_normalize_rss_list_single_empty(self):
        app_meta = {"appId": "123", "appName": "TestApp", "bundleId": "com.test", "sellerName": "Test", "storeUrl": "https://apps.apple.com/app/id123"}
        # Single dict quirk
        single_payload = {
            "feed": {
                "entry": {
                    "id": {"label": "9001"},
                    "im:rating": {"label": "2"},
                    "im:version": {"label": "1.2.3"},
                    "title": {"label": "Crashing bug"},
                    "content": {"label": "App crashes on launch"},
                    "author": {"name": {"label": "Alice"}},
                    "im:voteSum": {"label": "1"},
                    "im:voteCount": {"label": "3"},
                    "updated": {"label": "2026-12-10T10:00:00Z"},
                }
            }
        }
        rows = normalize_rss_entries(single_payload, app_meta, "us")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reviewKey"], "us:123:9001")
        self.assertEqual(rows[0]["rating"], 2)
        self.assertIn("crash_bug", rows[0]["painTags"])

        # Empty feed
        self.assertEqual(normalize_rss_entries({"feed": {}}, app_meta, "us"), [])


class TestFiltersDeltaAndMain(unittest.TestCase):
    def test_filter_reviews(self):
        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        revs = [
            {"reviewKey": "1", "rating": 1, "appVersion": "2.0", "title": "Crash", "content": "crashes daily", "updatedAt": (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")},
            {"reviewKey": "2", "rating": 5, "appVersion": "2.0", "title": "Great", "content": "love it", "updatedAt": (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")},
            {"reviewKey": "3", "rating": 2, "appVersion": "1.9", "title": "Crash", "content": "spam ignore", "updatedAt": (now - timedelta(days=15)).isoformat().replace("+00:00", "Z")},
        ]
        kept = filter_reviews(
            revs,
            {"minRating": 1, "maxRating": 2, "keywords": ["crash"], "excludeKeywords": ["spam"], "appVersions": ["2.0"], "postedWithinDays": 7},
            now_dt=now,
        )
        self.assertEqual([r["reviewKey"] for r in kept], ["1"])

    def test_delta_mode_lifecycle(self):
        r1 = {"reviewKey": "us:123:1"}
        r2 = {"reviewKey": "us:123:2"}
        r3 = {"reviewKey": "us:123:3"}
        out1, st1 = apply_delta([r1, r2], None, "2026-12-11T00:00:00Z", delta_mode=True)
        self.assertEqual(len(out1), 2)
        out2, st2 = apply_delta([r1, r3], st1, "2026-12-12T00:00:00Z", delta_mode=True)
        self.assertEqual([r["reviewKey"] for r in out2], ["us:123:3"])
        self.assertEqual(st2["us:123:1"]["firstSeenAt"], "2026-12-11T00:00:00Z")

    def test_main_budget_cap(self):
        self.assertEqual(_sanitize_store_name("my_store/1!"), "my-store-1")
        self.assertEqual(len(_state_key("123", "us")), 30)
        fake_kv = type("KV", (), {"d": {}, "get_value": AsyncMock(return_value=None), "set_value": AsyncMock()})()
        fake_mgr = type("Mgr", (), {
            "calculate_max_event_charge_count_within_limit": lambda self, ev: 1,
            "get_pricing_info": lambda self: type("P", (), {"is_pay_per_event": True})(),
        })()
        pushed, charged = [], []

        async def _push(rows):
            pushed.extend(rows)

        async def _charge(event_name, count, idempotency_key):
            charged.append((event_name, count))
            return type("R", (), {"charged_count": count})()

        sample_revs = [
            {"reviewKey": "us:123:1", "rating": 2, "title": "A", "content": "B"},
            {"reviewKey": "us:123:2", "rating": 1, "title": "C", "content": "D"},
        ]
        with patch("src.main.Actor.get_charging_manager", return_value=fake_mgr), \
             patch("src.main.Actor.open_key_value_store", new=AsyncMock(return_value=fake_kv)), \
             patch("src.main.Actor.push_data", new=_push), \
             patch("src.main.Actor.charge", new=_charge), \
             patch("src.main.resolve_app", new=AsyncMock(return_value={"appId": "123", "appName": "Test", "countryHint": "us"})), \
             patch("src.main.fetch_reviews_for_country", new=AsyncMock(return_value=sample_revs)):
            asyncio.run(run_actor({"apps": ["123"], "deltaMode": True}))
        self.assertEqual(len(pushed), 1)
        self.assertEqual(charged, [("review", 1)])


class TestLiveITunes(unittest.TestCase):
    def test_live_notion_reviews(self):
        async def _run():
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                meta = await resolve_app(client, "https://apps.apple.com/us/app/notion-notes-tasks-ai/id1232780281")
                self.assertIsNotNone(meta)
                revs = await fetch_reviews_for_country(client, meta, "us", max_pages=1)
                return meta, revs

        meta, revs = asyncio.run(_run())
        self.assertEqual(meta["appId"], "1232780281")
        self.assertGreater(len(revs), 0)
        self.assertTrue(1 <= revs[0]["rating"] <= 5)
        self.assertTrue(revs[0]["reviewId"] and revs[0]["updatedAt"])


if __name__ == "__main__":
    unittest.main()
