"""Standalone zero-login CLI for Apple App Store reviews via public iTunes JSON feeds."""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import pathlib
import sys
from typing import Sequence

import httpx

from src.appstore import HEADERS, fetch_reviews_for_country, filter_reviews, resolve_app

CSV_FIELDS = (
    "reviewKey",
    "reviewId",
    "appId",
    "appName",
    "country",
    "rating",
    "appVersion",
    "painTags",
    "title",
    "content",
    "author",
    "updatedAt",
    "reviewUrl",
)


async def fetch_reviews_cli(
    apps: Sequence[str],
    countries: Sequence[str],
    pages: int = 1,
    min_rating: int = 1,
    max_rating: int = 5,
    max_reviews: int = 50,
    client: httpx.AsyncClient | None = None,
) -> list[dict]:
    cfg = {
        "minRating": min_rating,
        "maxRating": max_rating,
        "maxReviewsPerApp": max_reviews,
    }
    own_client = client is None
    cli = client or httpx.AsyncClient(headers=HEADERS, timeout=20.0, follow_redirects=True)
    rows: list[dict] = []
    try:
        for raw_app in apps:
            meta = await resolve_app(cli, raw_app, default_country=countries[0])
            if not meta:
                continue
            for cc in countries:
                fetched = await fetch_reviews_for_country(cli, meta, cc, max_pages=pages)
                rows.extend(filter_reviews(fetched, cfg))
    finally:
        if own_client:
            await cli.aclose()
    return rows


def format_rows(rows: list[dict], fmt: str) -> str:
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        item = dict(r)
        if isinstance(item.get("painTags"), list):
            item["painTags"] = ",".join(item["painTags"])
        writer.writerow(item)
    return buf.getvalue()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Fetch Apple App Store iOS reviews (no login) and export JSON or CSV."
    )
    p.add_argument("--app", action="append", required=True, help="App Store URL, numeric ID, or name (repeatable).")
    p.add_argument("--countries", default="us", help="Comma-separated ISO-2 storefront codes (default: us).")
    p.add_argument("--pages", type=int, default=1, help="RSS pages per country, 1-10 (default: 1).")
    p.add_argument("--min-rating", type=int, default=1, help="Minimum star rating (default: 1).")
    p.add_argument("--max-rating", type=int, default=5, help="Maximum star rating (default: 5).")
    p.add_argument("--max-reviews", type=int, default=50, help="Max reviews per app/country (default: 50).")
    p.add_argument("--format", choices=("json", "csv"), default="json", help="Output format (default: json).")
    p.add_argument("--out", help="Write UTF-8 output to file instead of stdout.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    countries = [c.strip().lower() for c in args.countries.split(",") if c.strip()] or ["us"]
    rows = asyncio.run(
        fetch_reviews_cli(
            apps=args.app,
            countries=countries,
            pages=max(1, min(10, args.pages)),
            min_rating=args.min_rating,
            max_rating=args.max_rating,
            max_reviews=args.max_reviews,
        )
    )
    text = format_rows(rows, args.format)
    if args.out:
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
    print(
        f"Fetched {len(rows)} review(s). For scheduled net-new delta alerts ($0.50/1K): "
        "https://apify.com/accommodating_fuel/appstore-reviews-delta-monitor",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
