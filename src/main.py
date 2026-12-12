import hashlib
import re

import httpx
from apify import Actor

from .appstore import (
    HEADERS,
    apply_delta,
    fetch_reviews_for_country,
    filter_reviews,
    resolve_app,
    utc_now_iso,
)

DEFAULT_APPS = ["https://apps.apple.com/us/app/notion-notes-tasks-ai/id1232780281"]
EVENT = "review"


def _sanitize_store_name(raw: str | None) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9-]", "-", (raw or "").strip()).strip("-")
    return cleaned or "appstore-reviews-delta-state"


def _state_key(app_id: str, country: str) -> str:
    digest = hashlib.sha256(f"{country.lower()}:{app_id}".encode("utf-8")).hexdigest()[:24]
    return f"state-{digest}"


async def run_actor(data: dict | None) -> None:
    cfg = data if isinstance(data, dict) else {}
    raw_apps = cfg.get("apps")
    apps = [str(a).strip() for a in raw_apps if str(a).strip()] if isinstance(raw_apps, list) else []
    if not apps:
        apps = list(DEFAULT_APPS)

    raw_countries = cfg.get("countries")
    countries = [str(c).strip().lower() for c in raw_countries if str(c).strip()] if isinstance(raw_countries, list) else ["us"]
    if not countries:
        countries = ["us"]

    delta_mode = bool(cfg.get("deltaMode", False))
    max_pages = int(cfg.get("maxPagesPerCountry") or 2)
    now_iso = utc_now_iso()

    kv_store = None
    if delta_mode:
        store_name = _sanitize_store_name(cfg.get("stateStoreName"))
        try:
            kv_store = await Actor.open_key_value_store(name=store_name)
        except Exception as exc:
            Actor.log.warning("Named KV store %r unavailable (%s); falling back to default.", store_name, exc)
            kv_store = await Actor.open_key_value_store()

    manager = Actor.get_charging_manager()

    async with httpx.AsyncClient(headers=HEADERS, timeout=20.0, follow_redirects=True) as client:
        for idx, target in enumerate(apps):
            try:
                app_meta = await resolve_app(client, target, default_country=countries[0])
            except Exception as exc:
                Actor.log.warning("Resolve app %r failed: %s", target, exc)
                continue

            if not app_meta or not app_meta.get("appId"):
                Actor.log.info("App target %r not found on iTunes (free)", target)
                continue

            app_countries = [app_meta["countryHint"]] if (app_meta.get("countryHint") and "countries" not in cfg) else countries

            for country in app_countries:
                try:
                    raw_reviews = await fetch_reviews_for_country(client, app_meta, country, max_pages=max_pages)
                except Exception as exc:
                    Actor.log.warning("Fetch reviews %r (%s) failed: %s", app_meta["appName"], country, exc)
                    continue

                if not raw_reviews:
                    Actor.log.info("app=%r country=%s returned 0 reviews (free)", app_meta["appName"], country)
                    continue

                filtered = filter_reviews(raw_reviews, cfg)
                if delta_mode and kv_store is not None:
                    skey = _state_key(app_meta["appId"], country)
                    prev_state = await kv_store.get_value(skey)
                    rows, new_state = apply_delta(filtered, prev_state=prev_state, now_iso=now_iso, delta_mode=True)
                else:
                    rows = [dict(r, deltaStatus="new", firstSeenAt=now_iso, billable=True) for r in filtered]
                    new_state = None

                if not rows:
                    Actor.log.info("app=%r country=%s had 0 net-new reviews in delta mode (free)", app_meta["appName"], country)
                    continue

                remaining = manager.calculate_max_event_charge_count_within_limit(EVENT)
                if remaining is not None and remaining >= 0:
                    kept_rows = []
                    billable_kept = 0
                    for row in rows:
                        if row.get("billable"):
                            if billable_kept >= remaining:
                                continue
                            billable_kept += 1
                        kept_rows.append(row)
                    rows = kept_rows

                if not rows:
                    Actor.log.info("Budget limit reached on %r (%s)", app_meta["appName"], country)
                    return

                billable_count = sum(1 for r in rows if r.get("billable"))
                await Actor.push_data(rows)
                if billable_count > 0:
                    receipt = await Actor.charge(
                        event_name=EVENT,
                        count=billable_count,
                        idempotency_key=f"app-{idx}-{country}",
                    )
                    if manager.get_pricing_info().is_pay_per_event and receipt.charged_count != billable_count:
                        Actor.log.warning(
                            "Requested charge count=%d for %r (%s), confirmed=%d",
                            billable_count,
                            app_meta["appName"],
                            country,
                            receipt.charged_count,
                        )

                if delta_mode and kv_store is not None and new_state is not None:
                    await kv_store.set_value(_state_key(app_meta["appId"], country), new_state)

                Actor.log.info("app=%r country=%s pushed=%d billable=%d delta=%s", app_meta["appName"], country, len(rows), billable_count, delta_mode)


async def main() -> None:
    async with Actor:
        data = await Actor.get_input()
        await run_actor(data)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
