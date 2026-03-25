# signals/detector.py
# The heart of the Signal Engine.
#
# HOW SIGNALS WORK:
# After each poll cycle, we compare the CURRENT inferred_positions state
# against the PREVIOUS state (from the last cycle). Any change is a signal.
#
# SIGNAL TYPES:
#   NEW_POSITION      → prev_size == 0, new_size > 0
#   POSITION_INCREASE → new_size > prev_size (both > 0)
#   POSITION_DECREASE → new_size < prev_size (both > 0)
#   POSITION_CLOSED   → new_size ≈ 0, prev_size > 0
#
# STATE SNAPSHOT PATTERN:
# We keep an in-memory cache of the persisted "previous state" keyed by
# (trader_address, market_id, outcome). On each cycle we read the current
# DB state, diff it against that snapshot, emit signals for anything that
# changed, then commit the new snapshot back to SQLite.

import logging
from datetime import datetime, timezone

from db.database import get_connection

logger = logging.getLogger(__name__)

# In-memory cache of the persisted snapshot.
# Key:   (trader_address, market_id, outcome)
# Value: {"net_size", "avg_entry_price", "last_trade_at"}
_position_snapshot: dict[tuple, dict] = {}

# Threshold below which we consider a position effectively closed.
# Prevents noise from floating-point dust (e.g., 0.000001 tokens).
DUST_THRESHOLD = 0.01


def _normalize_size(size: float | None) -> float:
    """Normalizes dust-sized positions to zero for stable diffs."""
    size = float(size or 0.0)
    return 0.0 if abs(size) < DUST_THRESHOLD else size


def load_snapshot_from_db(trader_addresses: list[str] | None = None):
    """
    Loads the persisted detector baseline into memory.

    If trader_addresses is provided, only those traders are loaded.
    Otherwise the full snapshot table is loaded.
    """
    global _position_snapshot

    conn = get_connection()
    cursor = conn.cursor()

    if trader_addresses:
        placeholders = ",".join("?" for _ in trader_addresses)
        cursor.execute(f"""
            SELECT trader_address, market_id, outcome, net_size, avg_entry_price, last_trade_at
            FROM position_snapshots
            WHERE trader_address IN ({placeholders})
        """, trader_addresses)
    else:
        cursor.execute("""
            SELECT trader_address, market_id, outcome, net_size, avg_entry_price, last_trade_at
            FROM position_snapshots
        """)

    rows = cursor.fetchall()
    conn.close()

    if trader_addresses:
        trader_set = set(trader_addresses)
        _position_snapshot = {
            key: value
            for key, value in _position_snapshot.items()
            if key[0] not in trader_set
        }
    else:
        _position_snapshot = {}

    for row in rows:
        key = (row["trader_address"], row["market_id"], row["outcome"])
        _position_snapshot[key] = {
            "net_size": _normalize_size(row["net_size"]),
            "avg_entry_price": row["avg_entry_price"] or 0.0,
            "last_trade_at": row["last_trade_at"],
        }

    logger.info("Loaded %d persisted snapshot rows", len(rows))


def seed_snapshot_from_current_positions(trader_addresses: list[str]):
    """
    Seeds the persisted baseline from current inferred positions.

    This is used on first startup when no snapshot exists yet. It establishes
    the initial comparison baseline without emitting signals.
    """
    if not trader_addresses:
        return

    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    inserted = 0

    for trader_address in trader_addresses:
        current_positions = get_current_positions_from_db(trader_address)
        for (market_id, outcome), pos in current_positions.items():
            cursor.execute("""
                INSERT OR IGNORE INTO position_snapshots
                    (trader_address, market_id, outcome, net_size, avg_entry_price,
                     last_trade_at, snapshot_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                trader_address,
                market_id,
                outcome,
                _normalize_size(pos["net_size"]),
                pos["avg_entry_price"] or 0.0,
                pos["last_trade_at"],
                now,
            ))
            inserted += cursor.rowcount

    conn.commit()
    conn.close()

    if inserted:
        logger.info("Seeded %d snapshot rows from inferred positions", inserted)

    load_snapshot_from_db(trader_addresses)


def persist_snapshot_for_trader(trader_address: str, current_positions: dict[tuple, dict]):
    """
    Commits the latest current state as the next persisted diff baseline.
    Closed positions are removed so future reopenings still register as
    NEW_POSITION.
    """
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    cursor.execute("""
        DELETE FROM position_snapshots
        WHERE trader_address = ?
    """, (trader_address,))

    for (market_id, outcome), pos in current_positions.items():
        size = _normalize_size(pos["net_size"])
        if size == 0.0:
            continue

        cursor.execute("""
            INSERT INTO position_snapshots
                (trader_address, market_id, outcome, net_size, avg_entry_price,
                 last_trade_at, snapshot_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            trader_address,
            market_id,
            outcome,
            size,
            pos["avg_entry_price"] or 0.0,
            pos["last_trade_at"],
            now,
        ))

    conn.commit()
    conn.close()


def get_current_positions_from_db(trader_address: str) -> dict[tuple, dict]:
    """
    Reads all inferred positions for a trader from the DB.
    Returns a dict keyed by (market_id, outcome).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT inferred_positions.market_id, outcome, net_size, avg_entry_price,
               last_trade_at,
               COALESCE(
                   market_metadata.question,
                   (SELECT market_question FROM raw_trades
                    WHERE market_id = inferred_positions.market_id LIMIT 1)
               ) as market_question
        FROM inferred_positions
        LEFT JOIN market_metadata
          ON market_metadata.market_id = inferred_positions.market_id
        WHERE trader_address = ?
    """, (trader_address,))
    rows = cursor.fetchall()
    conn.close()

    return {
        (row["market_id"], row["outcome"]): dict(row)
        for row in rows
    }


def detect_signals_for_trader(trader_address: str) -> list[dict]:
    """
    Diffs current DB state against the persisted snapshot cache to find changes.
    Returns a list of signal dicts for any detected state changes.

    Each signal dict contains everything needed to log it and act on it.
    """
    current = get_current_positions_from_db(trader_address)
    signals = []

    all_keys = set(current.keys()) | {
        (mid, out) for (addr, mid, out) in _position_snapshot
        if addr == trader_address
    }

    for (market_id, outcome) in all_keys:
        snapshot_key = (trader_address, market_id, outcome)

        prev_snapshot = _position_snapshot.get(snapshot_key, {})
        prev_size = _normalize_size(prev_snapshot.get("net_size", 0.0))
        curr_pos  = current.get((market_id, outcome))
        curr_size = _normalize_size(curr_pos["net_size"]) if curr_pos else 0.0

        # No change → skip
        if abs(curr_size - prev_size) < DUST_THRESHOLD:
            continue

        # Determine signal type
        if prev_size == 0.0 and curr_size > 0.0:
            signal_type = "NEW_POSITION"
        elif curr_size == 0.0 and prev_size > 0.0:
            signal_type = "POSITION_CLOSED"
        elif curr_size > prev_size:
            signal_type = "POSITION_INCREASE"
        else:
            signal_type = "POSITION_DECREASE"

        signal = {
            "trader_address":  trader_address,
            "market_id":       market_id,
            "market_question": curr_pos["market_question"] if curr_pos else None,
            "signal_type":     signal_type,
            "outcome":         outcome,
            "prev_size":       prev_size,
            "new_size":        curr_size,
            "price":           curr_pos["avg_entry_price"] if curr_pos else None,
            "detected_at":     datetime.now(timezone.utc).isoformat(),
        }
        signals.append(signal)

        logger.info(
            "[SIGNAL] %s | %s | %s | %.2f → %.2f @ $%.4f",
            signal_type,
            trader_address[:10],
            (market_id or "")[:20],
            prev_size,
            curr_size,
            signal["price"] or 0,
        )

    persist_snapshot_for_trader(trader_address, current)

    for key in [key for key in _position_snapshot if key[0] == trader_address]:
        del _position_snapshot[key]

    for (market_id, outcome), pos in current.items():
        size = _normalize_size(pos["net_size"])
        if size == 0.0:
            continue

        snap_key = (trader_address, market_id, outcome)
        _position_snapshot[snap_key] = {
            "net_size": size,
            "avg_entry_price": pos["avg_entry_price"] or 0.0,
            "last_trade_at": pos["last_trade_at"],
        }

    return signals


def store_signals(signals: list[dict]) -> list[int]:
    """
    Persists detected signals to the signals table.
    Returns a list of the new signal IDs (used by the simulation engine).
    """
    if not signals:
        return []

    conn = get_connection()
    cursor = conn.cursor()
    signal_ids = []

    for sig in signals:
        cursor.execute("""
            INSERT INTO signals
                (trader_address, market_id, market_question, signal_type,
                 outcome, prev_size, new_size, price, detected_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            sig["trader_address"],
            sig["market_id"],
            sig["market_question"],
            sig["signal_type"],
            sig["outcome"],
            sig["prev_size"],
            sig["new_size"],
            sig["price"],
            sig["detected_at"],
        ))
        signal_ids.append(cursor.lastrowid)

    conn.commit()
    conn.close()
    return signal_ids


def run_detection_cycle(trader_addresses: list[str]) -> list[tuple[dict, int]]:
    """
    Runs the full detect → store pipeline for all tracked traders.
    Returns a list of (signal_dict, signal_id) tuples for downstream use
    (e.g., paper trading simulation).
    """
    results = []

    for address in trader_addresses:
        signals = detect_signals_for_trader(address)
        if signals:
            ids = store_signals(signals)
            results.extend(zip(signals, ids))

    return results
