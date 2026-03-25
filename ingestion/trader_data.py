# ingestion/trader_data.py
# Fetches individual trader activity (trades) and current positions.
#
# TWO ENDPOINTS USED:
#
# 1. PRIMARY — Trade Activity:
#    GET https://data-api.polymarket.com/activity
#    ?user={address}&type=TRADE&sortBy=TIMESTAMP&sortDirection=DESC&limit=50
#
#    This is our main data source. We pull recent trades and use them
#    to reconstruct inferred position state.
#
# 2. RECONCILIATION — Current Positions:
#    GET https://data-api.polymarket.com/positions
#    ?user={address}
#
#    We use this periodically to sanity-check our inferred state.
#    If our reconstruction drifts (e.g., missed trades), this corrects it.

import json
import logging
import requests
from datetime import datetime, timezone

from config import DATA_API_BASE, TRADES_FETCH_LIMIT
from db.database import get_connection

logger = logging.getLogger(__name__)

ACTIVITY_URL = f"{DATA_API_BASE}/activity"
POSITIONS_URL = f"{DATA_API_BASE}/positions"
DUST_THRESHOLD = 0.01


# ─────────────────────────────────────────────────────────────────────────────
# TRADE FETCHING
# ─────────────────────────────────────────────────────────────────────────────

def fetch_trades_for_trader(address: str, limit: int = TRADES_FETCH_LIMIT) -> list[dict]:
    """
    Fetches recent trades for a single trader wallet.

    We filter type=TRADE to exclude splits, merges, and redemptions —
    those are internal operations, not directional bets.
    """
    params = {
        "user": address,
        "type": "TRADE",
        "limit": limit,
        "sortBy": "TIMESTAMP",
        "sortDirection": "DESC",
    }

    try:
        response = requests.get(ACTIVITY_URL, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        logger.debug("Fetched %d trades for %s", len(data), address[:10])
        return data if isinstance(data, list) else data.get("data", [])
    except requests.RequestException as e:
        logger.error("Failed to fetch trades for %s: %s", address[:10], e)
        return []


def store_raw_trades(address: str, trades: list[dict]) -> int:
    """
    Persists raw trade data into the raw_trades table.

    Returns the count of NEW trades inserted (ignores duplicates via
    INSERT OR IGNORE on the UNIQUE trade_id column).
    This is why trade_id uniqueness is critical — it's our deduplication key.
    """
    conn = get_connection()
    cursor = conn.cursor()
    inserted = 0

    for trade in trades:
        # The API may return different field names — we handle both
        trade_id = (
            trade.get("id") or
            trade.get("tradeId") or
            trade.get("transactionHash")
        )
        market_id = trade.get("conditionId") or trade.get("marketId") or trade.get("market")
        outcome   = trade.get("outcome") or trade.get("tokenId")
        side      = trade.get("side", "").upper()        # "BUY" or "SELL"
        size      = float(trade.get("size") or trade.get("shares") or 0)
        price     = float(trade.get("price") or trade.get("avgPrice") or 0)
        usd_amount = size * price

        # Timestamp may come as ISO string or Unix seconds
        ts = _normalize_timestamp(trade.get("timestamp") or trade.get("createdAt"))

        try:
            cursor.execute("""
                INSERT OR IGNORE INTO raw_trades
                    (trader_address, trade_id, market_id, market_question,
                     outcome, side, size, price, usd_amount, timestamp, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                address,
                trade_id,
                market_id,
                trade.get("question") or trade.get("title"),
                outcome,
                side,
                size,
                price,
                usd_amount,
                ts,
                json.dumps(trade),
            ))
            if cursor.rowcount > 0:
                inserted += 1
        except Exception as e:
            logger.warning("Failed to insert trade %s: %s", trade_id, e)

    conn.commit()
    conn.close()

    if inserted > 0:
        logger.info("Stored %d new trades for %s", inserted, address[:10])

    return inserted


# ─────────────────────────────────────────────────────────────────────────────
# POSITION INFERENCE
# ─────────────────────────────────────────────────────────────────────────────

def _normalize_size(size: float | None) -> float:
    """Normalizes tiny floating-point dust to zero."""
    size = float(size or 0.0)
    return 0.0 if abs(size) < DUST_THRESHOLD else size


def _normalize_timestamp(raw_ts) -> str:
    """Normalizes trade timestamps into comparable ISO-8601 strings."""
    if isinstance(raw_ts, (int, float)):
        return datetime.fromtimestamp(raw_ts, tz=timezone.utc).isoformat()

    if isinstance(raw_ts, str) and raw_ts:
        try:
            parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.isoformat()
        except ValueError:
            return raw_ts

    return datetime.now(timezone.utc).isoformat()


def _parse_timestamp(raw_ts: str | None) -> datetime | None:
    """Parses persisted ISO timestamps for deterministic comparisons."""
    if not raw_ts:
        return None

    try:
        parsed = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _get_raw_trade_bounds(cursor, address: str) -> tuple[int, str | None]:
    """Returns the current max raw trade row id and latest trade timestamp."""
    cursor.execute("""
        SELECT COALESCE(MAX(id), 0) AS max_id, MAX(timestamp) AS max_timestamp
        FROM raw_trades
        WHERE trader_address = ?
    """, (address,))
    row = cursor.fetchone()
    return int(row["max_id"] or 0), row["max_timestamp"]


def _get_sync_state(cursor, address: str):
    """Loads the persisted high-water mark for one trader."""
    cursor.execute("""
        SELECT last_processed_raw_trade_id, last_processed_trade_at
        FROM trader_sync_state
        WHERE trader_address = ?
    """, (address,))
    return cursor.fetchone()


def _upsert_sync_state(cursor, address: str, last_processed_id: int, last_processed_trade_at: str | None):
    """Persists the current high-water mark for one trader."""
    now = datetime.now(timezone.utc).isoformat()
    cursor.execute("""
        INSERT INTO trader_sync_state
            (trader_address, last_processed_raw_trade_id, last_processed_trade_at, last_synced_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(trader_address) DO UPDATE SET
            last_processed_raw_trade_id = excluded.last_processed_raw_trade_id,
            last_processed_trade_at     = excluded.last_processed_trade_at,
            last_synced_at              = excluded.last_synced_at
    """, (address, last_processed_id, last_processed_trade_at, now))


def _load_current_positions(cursor, address: str) -> dict[tuple, dict]:
    """Loads current inferred positions for one trader into a mutable state map."""
    cursor.execute("""
        SELECT market_id, outcome, net_size, avg_entry_price, total_cost_basis, last_trade_at
        FROM inferred_positions
        WHERE trader_address = ?
    """, (address,))
    positions = {}
    for row in cursor.fetchall():
        positions[(row["market_id"], row["outcome"])] = {
            "net_size": float(row["net_size"] or 0.0),
            "cost_basis": float(row["total_cost_basis"] or 0.0),
            "last_trade_at": row["last_trade_at"],
        }
    return positions


def _apply_trade_to_position(position: dict, trade) -> None:
    """Applies one trade onto a mutable position state."""
    size = float(trade["size"] or 0.0)
    price = float(trade["price"] or 0.0)
    side = (trade["side"] or "").upper()

    if side == "BUY":
        position["cost_basis"] += size * price
        position["net_size"] += size
    elif side == "SELL":
        current_size = float(position["net_size"] or 0.0)
        if current_size > 0:
            sell_ratio = min(size / current_size, 1.0)
            position["cost_basis"] *= max(0.0, 1 - sell_ratio)
        position["net_size"] = max(0.0, current_size - size)

    position["net_size"] = _normalize_size(position["net_size"])
    if position["net_size"] == 0.0:
        position["cost_basis"] = 0.0

    position["last_trade_at"] = trade["timestamp"]


def _persist_positions(cursor, address: str, positions: dict[tuple, dict], keys_to_persist: set[tuple]):
    """Upserts touched inferred positions back into SQLite."""
    now = datetime.now(timezone.utc).isoformat()

    for market_id, outcome in sorted(keys_to_persist):
        pos = positions[(market_id, outcome)]
        net_size = round(_normalize_size(pos["net_size"]), 6)
        total_cost_basis = round(float(pos["cost_basis"] or 0.0), 6)
        avg_price = round(total_cost_basis / net_size, 6) if net_size > 0 else 0.0

        cursor.execute("""
            INSERT INTO inferred_positions
                (trader_address, market_id, outcome, net_size, avg_entry_price,
                 total_cost_basis, last_trade_at, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trader_address, market_id, outcome) DO UPDATE SET
                net_size         = excluded.net_size,
                avg_entry_price  = excluded.avg_entry_price,
                total_cost_basis = excluded.total_cost_basis,
                last_trade_at    = excluded.last_trade_at,
                last_updated     = excluded.last_updated
        """, (
            address,
            market_id,
            outcome,
            net_size,
            avg_price,
            total_cost_basis,
            pos["last_trade_at"],
            now,
        ))


def rebuild_inferred_positions(address: str):
    """
    Fully reconstructs position state from raw_trades for one trader.
    This remains the deterministic recovery path when sync state is absent
    or a late out-of-order trade makes incremental processing unsafe.

    HOW IT WORKS:
    - BUY  → adds to net_size
    - SELL → subtracts from net_size
    - Net size ≈ 0 means position is closed

    We also track a weighted average entry price (cost basis / size).
    This gives us a rough sense of "is this a profitable position so far?"

    NOTE: We only process trades already in our DB (raw_trades table).
    This means we must call store_raw_trades() first.
    """
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, trade_id, market_id, outcome, side, size, price, timestamp
        FROM raw_trades
        WHERE trader_address = ?
        ORDER BY timestamp ASC, trade_id ASC, id ASC
    """, (address,))
    trades = cursor.fetchall()

    positions: dict[tuple, dict] = {}
    touched_keys: set[tuple] = set()
    last_processed_raw_trade_id = 0
    last_processed_trade_at = None

    for trade in trades:
        key = (trade["market_id"], trade["outcome"])
        if key not in positions:
            positions[key] = {
                "net_size": 0.0,
                "cost_basis": 0.0,
                "last_trade_at": trade["timestamp"],
            }

        _apply_trade_to_position(positions[key], trade)
        touched_keys.add(key)
        last_processed_raw_trade_id = max(last_processed_raw_trade_id, int(trade["id"]))
        last_processed_trade_at = trade["timestamp"]

    if touched_keys:
        _persist_positions(cursor, address, positions, touched_keys)

    _upsert_sync_state(cursor, address, last_processed_raw_trade_id, last_processed_trade_at)
    conn.commit()
    conn.close()
    logger.info("Full rebuild processed %d trades for %s", len(trades), address[:10])


def _bootstrap_sync_state(address: str) -> None:
    """
    Initializes sync state without replaying old history when inferred_positions
    already exists and should be treated as authoritative.
    """
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT COUNT(*) AS count
        FROM inferred_positions
        WHERE trader_address = ?
    """, (address,))
    inferred_count = int(cursor.fetchone()["count"] or 0)

    max_raw_trade_id, max_trade_timestamp = _get_raw_trade_bounds(cursor, address)

    if inferred_count > 0:
        _upsert_sync_state(cursor, address, max_raw_trade_id, max_trade_timestamp)
        conn.commit()
        conn.close()
        logger.info("Bootstrapped sync state for %s at raw_trade_id=%d", address[:10], max_raw_trade_id)
        return

    conn.close()
    rebuild_inferred_positions(address)


def process_incremental_trades(address: str) -> int:
    """
    Applies only NEW raw_trades rows for a trader using the persisted
    high-water mark. Returns the number of raw trades processed.
    """
    conn = get_connection()
    cursor = conn.cursor()
    sync_state = _get_sync_state(cursor, address)
    max_raw_trade_id, _ = _get_raw_trade_bounds(cursor, address)
    conn.close()

    if sync_state is None:
        _bootstrap_sync_state(address)
        conn = get_connection()
        cursor = conn.cursor()
        sync_state = _get_sync_state(cursor, address)
        max_raw_trade_id, _ = _get_raw_trade_bounds(cursor, address)
        conn.close()

    last_processed_raw_trade_id = int(sync_state["last_processed_raw_trade_id"] or 0)
    last_processed_trade_at = sync_state["last_processed_trade_at"]

    if last_processed_raw_trade_id > max_raw_trade_id:
        logger.warning(
            "Sync state ahead of raw_trades for %s; re-bootstrapping from current inferred state",
            address[:10],
        )
        _bootstrap_sync_state(address)
        return 0

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, trade_id, market_id, outcome, side, size, price, timestamp
        FROM raw_trades
        WHERE trader_address = ? AND id > ?
        ORDER BY timestamp ASC, trade_id ASC, id ASC
    """, (address, last_processed_raw_trade_id))
    new_trades = cursor.fetchall()

    if not new_trades:
        _upsert_sync_state(cursor, address, last_processed_raw_trade_id, last_processed_trade_at)
        conn.commit()
        conn.close()
        return 0

    last_processed_trade_dt = _parse_timestamp(last_processed_trade_at)
    if last_processed_trade_dt and any(
        (_parse_timestamp(trade["timestamp"]) or datetime.min.replace(tzinfo=timezone.utc)) < last_processed_trade_dt
        for trade in new_trades
    ):
        conn.close()
        logger.warning(
            "Late out-of-order trade detected for %s; reconciling and advancing sync state",
            address[:10],
        )
        reconciliation_result = reconcile_positions(address)
        if reconciliation_result is None:
            logger.warning(
                "Reconciliation failed for %s; leaving sync state unchanged for retry",
                address[:10],
            )
            return 0

        conn = get_connection()
        cursor = conn.cursor()
        max_raw_trade_id, max_trade_timestamp = _get_raw_trade_bounds(cursor, address)
        _upsert_sync_state(cursor, address, max_raw_trade_id, max_trade_timestamp)
        conn.commit()
        conn.close()
        return len(new_trades)

    positions = _load_current_positions(cursor, address)
    touched_keys: set[tuple] = set()

    for trade in new_trades:
        key = (trade["market_id"], trade["outcome"])
        if key not in positions:
            positions[key] = {
                "net_size": 0.0,
                "cost_basis": 0.0,
                "last_trade_at": trade["timestamp"],
            }

        _apply_trade_to_position(positions[key], trade)
        touched_keys.add(key)
        last_processed_raw_trade_id = int(trade["id"])
        last_processed_trade_at = trade["timestamp"]

    _persist_positions(cursor, address, positions, touched_keys)
    _upsert_sync_state(cursor, address, last_processed_raw_trade_id, last_processed_trade_at)
    conn.commit()
    conn.close()

    logger.debug("Incrementally processed %d trades for %s", len(new_trades), address[:10])
    return len(new_trades)


# ─────────────────────────────────────────────────────────────────────────────
# RECONCILIATION (from live /positions endpoint)
# ─────────────────────────────────────────────────────────────────────────────

def fetch_current_positions(address: str) -> list[dict] | None:
    """
    Fetches current open positions directly from the API.
    Used for reconciliation — not the primary data source.

    WHEN TO CALL THIS:
    - On startup, to seed initial state
    - Periodically (e.g., every 10 minutes) to correct drift
    """
    params = {"user": address}

    try:
        response = requests.get(POSITIONS_URL, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, list) else data.get("data", [])
    except requests.RequestException as e:
        logger.error("Failed to fetch positions for %s: %s", address[:10], e)
        return None


def reconcile_positions(address: str) -> int | None:
    """
    Compares API positions against our inferred positions and patches drift.

    This is a safety net, not the primary path. If the API says a position
    is 0 but we think it's 50 tokens, we trust the API and reset our record.
    """
    api_positions = fetch_current_positions(address)
    if api_positions is None:
        return None

    if not api_positions:
        return 0

    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    corrections = 0

    for pos in api_positions:
        market_id = pos.get("conditionId") or pos.get("marketId")
        outcome   = pos.get("outcome") or pos.get("tokenId")
        api_size  = float(pos.get("size") or pos.get("currentTokens") or 0)

        if not market_id or outcome is None:
            continue

        # Check what we have
        cursor.execute("""
            SELECT net_size FROM inferred_positions
            WHERE trader_address = ? AND market_id = ? AND outcome = ?
        """, (address, market_id, outcome))
        row = cursor.fetchone()
        inferred_size = row["net_size"] if row else None

        # If there's a meaningful difference, patch it
        if inferred_size is None or abs(inferred_size - api_size) > 0.01:
            avg_price = float(pos.get("avgPrice") or pos.get("price") or 0)
            cursor.execute("""
                INSERT INTO inferred_positions
                    (trader_address, market_id, outcome, net_size, avg_entry_price,
                     total_cost_basis, last_updated)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trader_address, market_id, outcome) DO UPDATE SET
                    net_size         = excluded.net_size,
                    avg_entry_price  = excluded.avg_entry_price,
                    total_cost_basis = excluded.total_cost_basis,
                    last_updated     = excluded.last_updated
            """, (address, market_id, outcome, api_size, avg_price, api_size * avg_price, now))
            corrections += 1

    conn.commit()
    conn.close()

    if corrections:
        logger.info("Reconciled %d position corrections for %s", corrections, address[:10])

    return corrections


# ─────────────────────────────────────────────────────────────────────────────
# FULL INGESTION PIPELINE (called each poll cycle)
# ─────────────────────────────────────────────────────────────────────────────

def ingest_trader(address: str) -> int:
    """
    Full pipeline for one trader per poll cycle:
      1. Fetch recent trades from the API
      2. Store any new ones to raw_trades
      3. Apply only unprocessed raw_trades to inferred_positions

    Returns the number of NEW trades inserted this cycle.
    """
    trades = fetch_trades_for_trader(address)
    new_count = store_raw_trades(address, trades)
    process_incremental_trades(address)

    return new_count
