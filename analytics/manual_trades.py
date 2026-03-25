from __future__ import annotations
from datetime import datetime, timezone
from db.database import get_connection

def ensure_manual_trades_table() -> None:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS manual_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT,
            market_id TEXT,
            side TEXT,
            stake REAL,
            entry_timestamp TEXT,
            decision_type TEXT,
            reasoning TEXT,
            top_signal_score REAL,
            score_band TEXT,
            recent_signal_count INTEGER,
            top_trader TEXT,
            outcome TEXT,
            pnl REAL,
            resolved_timestamp TEXT,
            postmortem_note TEXT
        )
    """)
    conn.commit()
    conn.close()

def log_manual_trade(event_id: str, side: str, stake: float, decision_type: str, reasoning: str, *,
                     market_id: str | None = None, top_signal_score: float | None = None,
                     score_band: str | None = None, recent_signal_count: int | None = None,
                     top_trader: str | None = None, entry_timestamp: str | None = None) -> int:
    ensure_manual_trades_table()
    entry_timestamp = entry_timestamp or datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO manual_trades (
            event_id, market_id, side, stake, entry_timestamp, decision_type, reasoning,
            top_signal_score, score_band, recent_signal_count, top_trader
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        event_id,
        market_id,
        side,
        stake,
        entry_timestamp,
        decision_type,
        reasoning,
        top_signal_score,
        score_band,
        recent_signal_count,
        top_trader,
    ))
    trade_id = int(cursor.lastrowid)
    conn.commit()
    conn.close()
    return trade_id

def resolve_manual_trade(
    trade_id: int, outcome: str, pnl: float, postmortem_note: str | None = None,
    resolved_timestamp: str | None = None,
) -> dict:
    ensure_manual_trades_table()
    resolved_timestamp = resolved_timestamp or datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM manual_trades WHERE id = ?", (trade_id,))
    existing_row = cursor.fetchone()
    if existing_row is None:
        conn.close()
        raise ValueError(f"Manual trade id {trade_id} does not exist.")

    cursor.execute("""
        UPDATE manual_trades
        SET outcome = ?, pnl = ?, resolved_timestamp = ?, postmortem_note = ?
        WHERE id = ?
    """, (outcome, pnl, resolved_timestamp, postmortem_note, trade_id))
    conn.commit()
    cursor.execute("SELECT * FROM manual_trades WHERE id = ?", (trade_id,))
    updated_row = dict(cursor.fetchone())
    conn.close()
    return updated_row

def get_manual_trades(limit: int = 50, resolved_only: bool = False, unresolved_only: bool = False) -> list[dict]:
    if resolved_only and unresolved_only:
        raise ValueError("resolved_only and unresolved_only are mutually exclusive.")
    ensure_manual_trades_table()
    where_clause = ""
    if resolved_only:
        where_clause = "WHERE outcome IS NOT NULL"
    elif unresolved_only:
        where_clause = "WHERE outcome IS NULL"
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"""
        SELECT * FROM manual_trades
        {where_clause}
        ORDER BY entry_timestamp DESC
        LIMIT ?
    """, (limit,))
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows

def get_manual_trade_summary() -> dict:
    ensure_manual_trades_table()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT
            COUNT(*) AS total_trades,
            SUM(CASE WHEN outcome IS NOT NULL THEN 1 ELSE 0 END) AS resolved_trades,
            SUM(CASE WHEN outcome IS NULL THEN 1 ELSE 0 END) AS unresolved_trades,
            SUM(CASE WHEN outcome = 'win' THEN 1 ELSE 0 END) AS wins,
            SUM(CASE WHEN outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
            COALESCE(SUM(pnl), 0.0) AS total_pnl,
            COALESCE(SUM(stake), 0.0) AS total_stake
        FROM manual_trades
    """)
    row = dict(cursor.fetchone())
    conn.close()
    resolved_trades = int(row["resolved_trades"] or 0)
    total_pnl = float(row["total_pnl"] or 0.0)
    wins = int(row["wins"] or 0)
    return {
        "total_trades": int(row["total_trades"] or 0),
        "resolved_trades": resolved_trades,
        "unresolved_trades": int(row["unresolved_trades"] or 0),
        "wins": wins,
        "losses": int(row["losses"] or 0),
        "win_rate": (wins / resolved_trades * 100.0) if resolved_trades else 0.0,
        "total_pnl": total_pnl,
        "avg_pnl": (total_pnl / resolved_trades) if resolved_trades else 0.0,
        "total_stake": float(row["total_stake"] or 0.0),
    }
