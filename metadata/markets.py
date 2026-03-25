import logging
from datetime import datetime, timezone, timedelta

import requests

from config import GAMMA_API_BASE
from db.database import get_connection

logger = logging.getLogger(__name__)

MARKETS_URL = f"{GAMMA_API_BASE}/markets"
FETCH_BATCH_SIZE = 25
ATTEMPT_COOLDOWN = timedelta(minutes=15)
REFRESH_INTERVAL = timedelta(hours=6)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _extract_subcategory(market: dict) -> str | None:
    for key in ("subcategory", "subCategory", "sub_category"):
        if market.get(key):
            return str(market[key])

    for container_key in ("events", "tags"):
        items = market.get(container_key) or []
        if not isinstance(items, list):
            continue

        for item in items:
            if isinstance(item, dict):
                for key in ("subcategory", "subCategory", "slug", "title", "name"):
                    if item.get(key):
                        return str(item[key])

    return None


def _extract_event_title(market: dict) -> str | None:
    for key in ("eventTitle", "event_title", "groupItemTitle", "seriesTitle"):
        if market.get(key):
            return str(market[key])

    events = market.get("events") or []
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict):
                for key in ("title", "name", "slug"):
                    if event.get(key):
                        return str(event[key])

    return None


def _normalize_market_row(market: dict) -> dict:
    return {
        "market_id": market.get("conditionId") or market.get("marketId") or market.get("id"),
        "question": market.get("question") or market.get("title"),
        "category": market.get("category"),
        "subcategory": _extract_subcategory(market),
        "event_title": _extract_event_title(market),
        "end_date": market.get("endDate") or market.get("end_date") or market.get("umaEndDate"),
        "resolution_date": market.get("resolutionDate") or market.get("closedTime") or market.get("resolveDate"),
        "slug": market.get("slug"),
    }


def _upsert_market_metadata(rows: list[dict], fetch_status: str = "ok") -> None:
    if not rows:
        return

    conn = get_connection()
    cursor = conn.cursor()
    now = _utc_now()

    for row in rows:
        if not row["market_id"]:
            continue

        cursor.execute("""
            INSERT INTO market_metadata
                (market_id, question, category, subcategory, event_title,
                 end_date, resolution_date, slug, fetch_status,
                 last_refreshed_at, last_attempted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market_id) DO UPDATE SET
                question          = COALESCE(excluded.question, market_metadata.question),
                category          = COALESCE(excluded.category, market_metadata.category),
                subcategory       = COALESCE(excluded.subcategory, market_metadata.subcategory),
                event_title       = COALESCE(excluded.event_title, market_metadata.event_title),
                end_date          = COALESCE(excluded.end_date, market_metadata.end_date),
                resolution_date   = COALESCE(excluded.resolution_date, market_metadata.resolution_date),
                slug              = COALESCE(excluded.slug, market_metadata.slug),
                fetch_status      = excluded.fetch_status,
                last_refreshed_at = excluded.last_refreshed_at,
                last_attempted_at = excluded.last_attempted_at
        """, (
            row["market_id"],
            row["question"],
            row["category"],
            row["subcategory"],
            row["event_title"],
            row["end_date"],
            row["resolution_date"],
            row["slug"],
            fetch_status,
            now if fetch_status == "ok" else None,
            now,
        ))

    conn.commit()
    conn.close()


def _mark_market_ids_attempted(market_ids: list[str], status: str) -> None:
    if not market_ids:
        return

    conn = get_connection()
    cursor = conn.cursor()
    now = _utc_now()

    for market_id in market_ids:
        cursor.execute("""
            INSERT INTO market_metadata
                (market_id, fetch_status, last_attempted_at)
            VALUES (?, ?, ?)
            ON CONFLICT(market_id) DO UPDATE SET
                fetch_status      = excluded.fetch_status,
                last_attempted_at = excluded.last_attempted_at
        """, (market_id, status, now))

    conn.commit()
    conn.close()


def _fetch_market_batch(market_ids: list[str]) -> list[dict]:
    params = [("condition_ids", market_id) for market_id in market_ids]
    params.append(("limit", str(len(market_ids))))

    response = requests.get(MARKETS_URL, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()
    if isinstance(data, list):
        return data
    return data.get("data", [])


def get_market_metadata_map(market_ids: list[str]) -> dict[str, dict]:
    """Returns cached metadata rows keyed by market_id."""
    clean_ids = sorted({market_id for market_id in market_ids if market_id})
    if not clean_ids:
        return {}

    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in clean_ids)
    cursor.execute(f"""
        SELECT market_id, question, category, subcategory, event_title,
               end_date, resolution_date, slug, fetch_status,
               last_refreshed_at, last_attempted_at
        FROM market_metadata
        WHERE market_id IN ({placeholders})
    """, clean_ids)
    rows = cursor.fetchall()
    conn.close()

    return {row["market_id"]: dict(row) for row in rows}


def _select_market_ids_for_refresh(limit: int = 100) -> list[str]:
    """
    Picks recently relevant market_ids from inferred_positions and recent signals.
    This keeps enrichment focused on what the operator is likely to view.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT market_id
        FROM (
            SELECT market_id, MAX(last_updated) AS activity_at
            FROM inferred_positions
            GROUP BY market_id
            UNION ALL
            SELECT market_id, MAX(detected_at) AS activity_at
            FROM signals
            GROUP BY market_id
        )
        WHERE market_id IS NOT NULL
        GROUP BY market_id
        ORDER BY MAX(activity_at) DESC
        LIMIT ?
    """, (limit,))
    market_ids = [row["market_id"] for row in cursor.fetchall()]
    conn.close()
    return market_ids


def _filter_fetch_candidates(metadata_map: dict[str, dict], market_ids: list[str], force_refresh: bool) -> list[str]:
    now = datetime.now(timezone.utc)
    candidates = []

    for market_id in market_ids:
        metadata = metadata_map.get(market_id)
        if metadata is None:
            candidates.append(market_id)
            continue

        if force_refresh:
            candidates.append(market_id)
            continue

        attempted_at = _parse_datetime(metadata.get("last_attempted_at"))
        refreshed_at = _parse_datetime(metadata.get("last_refreshed_at"))
        fetch_status = metadata.get("fetch_status")

        if fetch_status != "ok":
            if attempted_at is None or now - attempted_at >= ATTEMPT_COOLDOWN:
                candidates.append(market_id)
            continue

        if refreshed_at is None or now - refreshed_at >= REFRESH_INTERVAL:
            candidates.append(market_id)

    return candidates


def ensure_market_metadata(market_ids: list[str], force_refresh: bool = False) -> int:
    """
    Fetches missing or stale metadata in batches and stores it locally.
    Returns the number of market ids attempted.
    """
    clean_ids = sorted({market_id for market_id in market_ids if market_id})
    if not clean_ids:
        return 0

    metadata_map = get_market_metadata_map(clean_ids)
    candidates = _filter_fetch_candidates(metadata_map, clean_ids, force_refresh)
    if not candidates:
        return 0

    attempted = 0
    for index in range(0, len(candidates), FETCH_BATCH_SIZE):
        batch = candidates[index:index + FETCH_BATCH_SIZE]
        attempted += len(batch)
        try:
            markets = _fetch_market_batch(batch)
        except requests.RequestException as exc:
            logger.warning("Gamma market metadata fetch failed for batch of %d: %s", len(batch), exc)
            _mark_market_ids_attempted(batch, "error")
            continue

        normalized = [_normalize_market_row(market) for market in markets]
        found_ids = {row["market_id"] for row in normalized if row["market_id"]}
        missing_ids = [market_id for market_id in batch if market_id not in found_ids]

        _upsert_market_metadata(normalized, fetch_status="ok")
        _mark_market_ids_attempted(missing_ids, "missing")

    return attempted


def sync_recent_market_metadata(limit: int = 100, force_refresh: bool = False) -> int:
    """
    Refreshes cached metadata for market_ids that are currently relevant to
    signals or tracked positions. Safe to call around dashboard rendering.
    """
    recent_market_ids = _select_market_ids_for_refresh(limit=limit)
    attempted = ensure_market_metadata(recent_market_ids, force_refresh=force_refresh)
    if attempted:
        logger.info("Market metadata sync attempted for %d market(s)", attempted)
    return attempted


def format_market_label(row: dict) -> str:
    """Builds a readable label for dashboard rows."""
    row = dict(row)
    question = row.get("question") or row.get("market_question")
    event_title = row.get("event_title")
    category = row.get("category")

    if question and event_title and question != event_title:
        label = f"{event_title}: {question}"
    else:
        label = question or event_title or row.get("market_id") or "—"

    meta_parts = []
    if category:
        meta_parts.append(str(category))
    if row.get("end_date"):
        meta_parts.append(str(row["end_date"])[:10])

    if meta_parts:
        return f"{label}\n({' | '.join(meta_parts)})"

    return label
