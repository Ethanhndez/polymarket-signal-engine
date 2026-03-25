from __future__ import annotations

from datetime import datetime, timedelta, timezone

from db.database import get_connection


MARKOUT_HORIZONS = {
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
}

POSITIVE_SIGNAL_TYPES = {"NEW_POSITION", "POSITION_INCREASE"}
NEGATIVE_SIGNAL_TYPES = {"POSITION_DECREASE", "POSITION_CLOSED"}


def get_signal_outcome_view(
    limit: int = 20,
    signal_type: str | None = None,
    trader_address: str | None = None,
    category: str | None = None,
) -> list[dict]:
    """
    Returns recent signals with fixed-horizon forward markouts.

    Price sourcing rules:
    - entry_price uses signals.price when present
    - otherwise it falls back to the latest raw_trades price at or before the
      signal timestamp for the same (market_id, outcome)
    - future prices use the first raw_trades price at or after each horizon
      target timestamp for the same (market_id, outcome)

    Directionality assumption:
    - NEW_POSITION / POSITION_INCREASE are treated as long exposure
    - POSITION_DECREASE / POSITION_CLOSED are treated as reducing long exposure
    """
    conn = get_connection()
    cursor = conn.cursor()

    filters: list[str] = []
    params: list[object] = []

    if signal_type:
        filters.append("signals.signal_type = ?")
        params.append(signal_type)
    if trader_address:
        filters.append("signals.trader_address = ?")
        params.append(trader_address)

    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

    cursor.execute(f"""
        SELECT
            signals.id AS signal_id,
            signals.trader_address,
            traders.name AS trader_name,
            signals.market_id,
            COALESCE(market_metadata.question, signals.market_question) AS market_question,
            signals.outcome,
            signals.signal_type,
            signals.price,
            signals.detected_at,
            market_metadata.category,
            market_metadata.subcategory,
            market_metadata.event_title,
            market_metadata.end_date,
            market_metadata.resolution_date,
            market_metadata.slug
        FROM signals
        LEFT JOIN traders
          ON traders.address = signals.trader_address
        LEFT JOIN market_metadata
          ON market_metadata.market_id = signals.market_id
        {where_clause}
        ORDER BY signals.detected_at DESC, signals.id DESC
        LIMIT ?
    """, (*params, limit))
    signal_rows = [dict(row) for row in cursor.fetchall()]

    outcome_rows = [
        _build_signal_outcome_row(conn, row)
        for row in signal_rows
    ]
    conn.close()
    if category:
        normalized_category = category.strip().lower()
        return [
            row for row in outcome_rows
            if str(row.get("category") or "").strip().lower() == normalized_category
        ]
    return outcome_rows


def _build_signal_outcome_row(conn, signal_row: dict) -> dict:
    signal_timestamp = _parse_timestamp(signal_row["detected_at"])
    direction = _get_signal_direction(signal_row["signal_type"])
    end_datetime = _parse_optional_timestamp(signal_row.get("end_date"))
    resolution_datetime = _parse_optional_timestamp(signal_row.get("resolution_date"))

    entry_match = _lookup_trade_price(
        conn,
        market_id=signal_row["market_id"],
        outcome=signal_row["outcome"],
        target_timestamp=signal_timestamp,
        mode="at_or_before",
    )

    entry_price = _coerce_float(signal_row["price"])
    entry_price_source = "signal_price" if entry_price is not None else None

    if entry_price is None and entry_match:
        entry_price = entry_match["price"]
        entry_price_source = "raw_trade_at_or_before_signal"

    outcome_row = {
        "signal_id": signal_row["signal_id"],
        "trader_address": signal_row["trader_address"],
        "trader_name": signal_row.get("trader_name"),
        "market_id": signal_row["market_id"],
        "market_question": signal_row.get("market_question"),
        "category": _derive_market_category(signal_row),
        "subcategory": signal_row.get("subcategory"),
        "event_title": signal_row.get("event_title"),
        "market_slug": signal_row.get("slug"),
        "outcome": signal_row.get("outcome"),
        "signal_type": signal_row["signal_type"],
        "signal_timestamp": signal_row["detected_at"],
        "end_date": signal_row.get("end_date"),
        "resolution_date": signal_row.get("resolution_date"),
        "hours_to_event_end": _hours_until(signal_timestamp, end_datetime),
        "hours_to_resolution": _hours_until(signal_timestamp, resolution_datetime),
        "event_timing_bucket": _get_event_timing_bucket(signal_timestamp, end_datetime),
        "entry_price": entry_price,
        "entry_price_source": entry_price_source,
        "direction": direction,
    }

    for horizon_label, horizon_delta in MARKOUT_HORIZONS.items():
        lookup_timestamp = signal_timestamp + horizon_delta
        future_match = _lookup_trade_price(
            conn,
            market_id=signal_row["market_id"],
            outcome=signal_row["outcome"],
            target_timestamp=lookup_timestamp,
            mode="at_or_after",
        )

        price_key = f"price_at_{horizon_label}"
        timestamp_key = f"price_timestamp_{horizon_label}"
        markout_key = f"markout_{horizon_label}"

        future_price = future_match["price"] if future_match else None
        outcome_row[price_key] = future_price
        outcome_row[timestamp_key] = future_match["timestamp"] if future_match else None
        outcome_row[markout_key] = _compute_markout(entry_price, future_price, direction)

    return outcome_row


def _lookup_trade_price(
    conn,
    market_id: str,
    outcome: str | None,
    target_timestamp: datetime,
    mode: str,
) -> dict | None:
    comparator = ">=" if mode == "at_or_after" else "<="
    ordering = "ASC" if mode == "at_or_after" else "DESC"

    cursor = conn.cursor()
    cursor.execute(f"""
        SELECT price, timestamp
        FROM raw_trades
        WHERE market_id = ?
          AND COALESCE(outcome, '') = COALESCE(?, '')
          AND timestamp {comparator} ?
        ORDER BY timestamp {ordering}, id {ordering}
        LIMIT 1
    """, (market_id, outcome, target_timestamp.isoformat()))
    row = cursor.fetchone()
    if not row:
        return None

    return {
        "price": _coerce_float(row["price"]),
        "timestamp": row["timestamp"],
    }


def _compute_markout(
    entry_price: float | None,
    future_price: float | None,
    direction: int,
) -> float | None:
    if entry_price is None or future_price is None:
        return None
    return round((future_price - entry_price) * direction, 6)


def _get_signal_direction(signal_type: str) -> int:
    if signal_type in POSITIVE_SIGNAL_TYPES:
        return 1
    if signal_type in NEGATIVE_SIGNAL_TYPES:
        return -1
    return 1


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_optional_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    return _parse_timestamp(value)


def _hours_until(start: datetime, target: datetime | None) -> float | None:
    if target is None:
        return None
    return round((target - start).total_seconds() / 3600, 2)


def _get_event_timing_bucket(signal_timestamp: datetime, end_datetime: datetime | None) -> str:
    hours_to_event_end = _hours_until(signal_timestamp, end_datetime)
    if hours_to_event_end is None:
        return "UNKNOWN"
    if hours_to_event_end <= 0:
        return "LIVE_OR_CLOSED"
    if hours_to_event_end <= 1:
        return "UNDER_1H"
    if hours_to_event_end <= 6:
        return "UNDER_6H"
    if hours_to_event_end <= 24:
        return "UNDER_24H"
    return "OVER_24H"


def _derive_market_category(signal_row: dict) -> str | None:
    raw_category = signal_row.get("category")
    if raw_category:
        return str(raw_category)

    category_text = " ".join(
        str(signal_row.get(key) or "")
        for key in ("subcategory", "event_title", "market_question", "slug")
    ).lower()
    if any(token in category_text for token in ("nba", "ncaa", "nfl", "nhl", "mlb", "soccer", "ufc", "fight")):
        return "Sports"
    if any(token in category_text for token in ("bitcoin", "ethereum", "crypto", "solana")):
        return "Crypto"
    if any(token in category_text for token in ("election", "senate", "president", "governor", "politic")):
        return "Politics"
    if any(token in category_text for token in ("weather", "rain", "snow", "hurricane", "temperature")):
        return "Weather"
    if any(token in category_text for token in ("fed", "inflation", "gdp", "economy", "tariff", "stock")):
        return "Finance"
    return None


def _coerce_float(value: float | None) -> float | None:
    if value is None:
        return None
    return float(value)
