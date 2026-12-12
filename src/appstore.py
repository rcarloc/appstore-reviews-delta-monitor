import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; AppStoreReviewsDeltaMonitor/0.1; +https://apify.com/accommodating_fuel/appstore-reviews-delta-monitor)",
    "Accept": "application/json",
}

_APP_ID_RE = re.compile(r"\bid(\d{4,})\b", re.I)
_PURE_ID_RE = re.compile(r"^(?:id)?(\d{4,})$", re.I)
_CC_PATH_RE = re.compile(r"^/([a-z]{2})/app/", re.I)

_PAIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("crash_bug", re.compile(r"\b(crash\w*|freez\w*|froze|bug\w*|glitch\w*|broken|won'?t open|unresponsive)\b", re.I | re.ASCII)),
    ("pricing_billing", re.compile(r"\b(pric\w*|expensive|overpriced|subscription\w*|charg\w*|refund\w*|paywall\w*|cancel\w*|scam|money)\b", re.I | re.ASCII)),
    ("login_auth", re.compile(r"\b(log ?in|sign ?in|password\w*|verif\w*|locked out|2fa|otp|auth\w*)\b", re.I | re.ASCII)),
    ("slow_performance", re.compile(r"\b(slow\w*|lag\w*|loading|battery|drain\w*|memory|sluggish)\b", re.I | re.ASCII)),
    ("sync_data_loss", re.compile(r"\b(sync\w*|lost|disappear\w*|delet\w*|missing data|backup|corrupt\w*)\b", re.I | re.ASCII)),
    ("support_ux", re.compile(r"\b(support|customer service|confus\w*|unusable|update ruined|useless|terrible ui)\b", re.I | re.ASCII)),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_app_target(raw: str) -> tuple[str | None, str | None, str | None]:
    """Return (app_id, country_hint, search_term) from App Store URL, numeric ID, or name."""
    val = (raw or "").strip()
    if not val:
        return None, None, None

    pure = _PURE_ID_RE.match(val)
    if pure:
        return pure.group(1), None, None

    if "://" in val or "apps.apple.com" in val or "itunes.apple.com" in val:
        cand = val if "://" in val else f"https://{val}"
        parsed = urlparse(cand)
        cc_match = _CC_PATH_RE.match(parsed.path or "")
        cc = cc_match.group(1).lower() if cc_match else None
        id_match = _APP_ID_RE.search(parsed.path or "") or _APP_ID_RE.search(parsed.query or "")
        if id_match:
            return id_match.group(1), cc, None

    return None, None, val


def detect_pain_tags(title: str | None, content: str | None) -> list[str]:
    blob = f"{title or ''} {content or ''}"
    tags = [name for name, pat in _PAIN_PATTERNS if pat.search(blob)]
    return sorted(tags)


def _normalize_app_meta(raw: dict, country_hint: str | None) -> dict:
    return {
        "appId": str(raw.get("trackId", "")),
        "appName": raw.get("trackName") or "",
        "bundleId": raw.get("bundleId"),
        "sellerName": raw.get("sellerName") or raw.get("artistName"),
        "primaryGenre": raw.get("primaryGenreName"),
        "averageRating": raw.get("averageUserRating"),
        "ratingCount": raw.get("userRatingCount"),
        "currentVersion": raw.get("version"),
        "storeUrl": raw.get("trackViewUrl"),
        "countryHint": country_hint,
    }


async def resolve_app(client: httpx.AsyncClient, raw_target: str, default_country: str = "us") -> dict | None:
    app_id, cc_hint, search_term = parse_app_target(raw_target)
    country = (cc_hint or default_country or "us").lower()

    if app_id:
        for cc in ([country] if country == "us" else [country, "us"]):
            r = await client.get("https://itunes.apple.com/lookup", params={"id": app_id, "country": cc})
            if r.status_code == 200:
                results = (r.json() or {}).get("results") or []
                if results:
                    return _normalize_app_meta(results[0], cc_hint)
        return None

    if search_term:
        r = await client.get(
            "https://itunes.apple.com/search",
            params={"term": search_term, "entity": "software", "country": country, "limit": 1},
        )
        if r.status_code == 200:
            results = (r.json() or {}).get("results") or []
            if results:
                return _normalize_app_meta(results[0], cc_hint)
    return None


def _label(node, default=""):
    if isinstance(node, dict):
        val = node.get("label")
        return default if val is None else val
    return default if node is None else str(node)


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def normalize_rss_entries(
    payload: dict, app_meta: dict, country: str, scraped_at: str | None = None
) -> list[dict]:
    feed = payload.get("feed") if isinstance(payload, dict) else None
    if not isinstance(feed, dict):
        return []
    raw_entries = feed.get("entry")
    if not raw_entries:
        return []
    entries = [raw_entries] if isinstance(raw_entries, dict) else raw_entries
    if not isinstance(entries, list):
        return []

    now_iso = scraped_at or utc_now_iso()
    app_id = app_meta["appId"]
    cc = country.lower()
    out: list[dict] = []

    for e in entries:
        if not isinstance(e, dict) or "im:rating" not in e:
            continue
        rid = str(_label(e.get("id"))).strip()
        if not rid:
            continue
        rating = _safe_int(_label(e.get("im:rating")), 0)
        title = str(_label(e.get("title"))).strip()
        content = str(_label(e.get("content"))).strip()
        author = str(_label((e.get("author") or {}).get("name"))).strip()
        version = str(_label(e.get("im:version"))).strip() or None
        updated_at = str(_label(e.get("updated"))).strip() or None
        vote_sum = _safe_int(_label(e.get("im:voteSum")), 0)
        vote_count = _safe_int(_label(e.get("im:voteCount")), 0)

        link_node = e.get("link")
        review_url = None
        if isinstance(link_node, dict):
            review_url = (link_node.get("attributes") or {}).get("href")
        elif isinstance(link_node, list) and link_node and isinstance(link_node[0], dict):
            review_url = (link_node[0].get("attributes") or {}).get("href")

        out.append({
            "reviewKey": f"{cc}:{app_id}:{rid}",
            "reviewId": rid,
            "appId": app_id,
            "appName": app_meta.get("appName") or "",
            "bundleId": app_meta.get("bundleId"),
            "sellerName": app_meta.get("sellerName"),
            "country": cc,
            "rating": rating,
            "appVersion": version,
            "title": title,
            "content": content,
            "painTags": detect_pain_tags(title, content),
            "author": author,
            "voteSum": vote_sum,
            "voteCount": vote_count,
            "updatedAt": updated_at,
            "reviewUrl": review_url or app_meta.get("storeUrl"),
            "deltaStatus": "new",
            "firstSeenAt": now_iso,
            "scrapedAt": now_iso,
            "billable": True,
        })
    return out


async def fetch_reviews_for_country(
    client: httpx.AsyncClient, app_meta: dict, country: str, max_pages: int = 2
) -> list[dict]:
    cc = country.lower()
    app_id = app_meta["appId"]
    pages = max(1, min(10, int(max_pages or 2)))
    seen_ids: set[str] = set()
    all_reviews: list[dict] = []

    for page in range(1, pages + 1):
        url = f"https://itunes.apple.com/{cc}/rss/customerreviews/page={page}/id={app_id}/sortBy=mostRecent/json"
        r = await client.get(url)
        if r.status_code != 200:
            break
        try:
            payload = r.json()
        except Exception:
            break
        rows = normalize_rss_entries(payload, app_meta, cc)
        if not rows:
            break
        added = 0
        for row in rows:
            rid = row["reviewId"]
            if rid not in seen_ids:
                seen_ids.add(rid)
                all_reviews.append(row)
                added += 1
        if added == 0:
            break
    return all_reviews


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        v = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def filter_reviews(reviews: list[dict], cfg: dict, now_dt: datetime | None = None) -> list[dict]:
    min_r = int(cfg.get("minRating") or 1)
    max_r = int(cfg.get("maxRating") or 5)
    inc_kw = [str(k).strip().lower() for k in (cfg.get("keywords") or []) if str(k).strip()]
    exc_kw = [str(k).strip().lower() for k in (cfg.get("excludeKeywords") or []) if str(k).strip()]
    vers = {str(v).strip().lower() for v in (cfg.get("appVersions") or []) if str(v).strip()}
    days = int(cfg.get("postedWithinDays") or 0)
    limit = int(cfg.get("maxReviewsPerApp") or 50)
    cutoff = (now_dt or datetime.now(timezone.utc)) - timedelta(days=days) if days > 0 else None

    kept = []
    for rev in reviews:
        rating = int(rev.get("rating") or 0)
        if rating < min_r or rating > max_r:
            continue
        blob = f"{rev.get('title') or ''} {rev.get('content') or ''}".lower()
        if inc_kw and not any(k in blob for k in inc_kw):
            continue
        if exc_kw and any(k in blob for k in exc_kw):
            continue
        if vers:
            av = (rev.get("appVersion") or "").strip().lower()
            if av not in vers:
                continue
        if cutoff is not None:
            dt = _parse_iso_dt(rev.get("updatedAt"))
            if dt is None or dt < cutoff:
                continue
        kept.append(rev)
        if len(kept) >= limit:
            break
    return kept


def apply_delta(
    reviews: list[dict], prev_state: dict | None, now_iso: str, delta_mode: bool = False
) -> tuple[list[dict], dict]:
    prev = prev_state if isinstance(prev_state, dict) else {}
    new_state = dict(prev)
    out: list[dict] = []

    for rev in reviews:
        rk = rev["reviewKey"]
        old = prev.get(rk)
        if old:
            first_seen = old.get("firstSeenAt") or now_iso
            new_state[rk] = {"firstSeenAt": first_seen}
            if not delta_mode:
                row = dict(rev)
                row["deltaStatus"] = "existing"
                row["firstSeenAt"] = first_seen
                row["billable"] = True
                out.append(row)
        else:
            row = dict(rev)
            row["deltaStatus"] = "new"
            row["firstSeenAt"] = now_iso
            row["billable"] = True
            new_state[rk] = {"firstSeenAt": now_iso}
            out.append(row)

    # Cap stored state size cleanly at 2500 most recent keys per app/country
    if len(new_state) > 2500:
        keys = list(new_state.keys())[-2500:]
        new_state = {k: new_state[k] for k in keys}

    return out, new_state
