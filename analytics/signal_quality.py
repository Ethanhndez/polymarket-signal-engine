from db.database import get_connection


def get_trader_signal_quality(limit: int = 10, min_closed_trades: int = 0) -> list[dict]:
    """
    Trader-level forward signal quality derived from signals + simulated_trades.
    Metrics are computed on read so they always reflect the latest simulation data.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        WITH signal_counts AS (
            SELECT trader_address, COUNT(*) AS signal_count
            FROM signals
            GROUP BY trader_address
        ),
        trade_stats AS (
            SELECT
                trader_address,
                SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END) AS open_trades,
                SUM(CASE WHEN status = 'CLOSED' THEN 1 ELSE 0 END) AS closed_trades,
                SUM(CASE WHEN status = 'CLOSED' AND pnl > 0 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN status = 'CLOSED' AND pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                COALESCE(SUM(CASE WHEN status = 'CLOSED' THEN pnl ELSE 0 END), 0) AS total_pnl,
                COALESCE(AVG(CASE WHEN status = 'CLOSED' THEN pnl END), 0) AS avg_pnl_per_closed_trade,
                COALESCE(
                    AVG(
                        CASE
                            WHEN status = 'CLOSED' AND closed_at IS NOT NULL
                            THEN (julianday(closed_at) - julianday(opened_at)) * 86400.0
                        END
                    ),
                    0
                ) AS avg_hold_seconds
            FROM simulated_trades
            GROUP BY trader_address
        )
        SELECT
            signal_counts.trader_address,
            signal_counts.signal_count,
            COALESCE(trade_stats.open_trades, 0) AS open_trades,
            COALESCE(trade_stats.closed_trades, 0) AS closed_trades,
            COALESCE(trade_stats.wins, 0) AS wins,
            COALESCE(trade_stats.losses, 0) AS losses,
            COALESCE(trade_stats.total_pnl, 0) AS total_pnl,
            COALESCE(trade_stats.avg_pnl_per_closed_trade, 0) AS avg_pnl_per_closed_trade,
            COALESCE(trade_stats.avg_hold_seconds, 0) AS avg_hold_seconds
        FROM signal_counts
        LEFT JOIN trade_stats
          ON trade_stats.trader_address = signal_counts.trader_address
        WHERE COALESCE(trade_stats.closed_trades, 0) >= ?
        ORDER BY total_pnl DESC, wins DESC, signal_count DESC
        LIMIT ?
    """, (min_closed_trades, limit))
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()

    for row in rows:
        closed_trades = row["closed_trades"] or 0
        wins = row["wins"] or 0
        row["win_rate"] = round((wins / closed_trades * 100) if closed_trades else 0.0, 1)
        row["avg_pnl_per_closed_trade"] = round(row["avg_pnl_per_closed_trade"] or 0.0, 4)
        row["total_pnl"] = round(row["total_pnl"] or 0.0, 4)
        row["avg_hold_seconds"] = float(row["avg_hold_seconds"] or 0.0)

    return rows


def get_signal_type_quality() -> list[dict]:
    """
    Signal-type forward quality based on the originating signal for each
    simulated trade leg. This captures how profitable entries/adds/reductions
    have been once closed.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        WITH signal_counts AS (
            SELECT signal_type, COUNT(*) AS signal_count
            FROM signals
            GROUP BY signal_type
        ),
        trade_stats AS (
            SELECT
                signals.signal_type,
                COUNT(*) AS simulated_trade_count,
                SUM(CASE WHEN simulated_trades.status = 'OPEN' THEN 1 ELSE 0 END) AS open_trades,
                SUM(CASE WHEN simulated_trades.status = 'CLOSED' THEN 1 ELSE 0 END) AS closed_trades,
                SUM(CASE WHEN simulated_trades.status = 'CLOSED' AND simulated_trades.pnl > 0 THEN 1 ELSE 0 END) AS wins,
                COALESCE(SUM(CASE WHEN simulated_trades.status = 'CLOSED' THEN simulated_trades.pnl ELSE 0 END), 0) AS total_pnl,
                COALESCE(AVG(CASE WHEN simulated_trades.status = 'CLOSED' THEN simulated_trades.pnl END), 0) AS avg_pnl,
                COALESCE(
                    AVG(
                        CASE
                            WHEN simulated_trades.status = 'CLOSED' AND simulated_trades.closed_at IS NOT NULL
                            THEN (julianday(simulated_trades.closed_at) - julianday(simulated_trades.opened_at)) * 86400.0
                        END
                    ),
                    0
                ) AS avg_hold_seconds
            FROM simulated_trades
            JOIN signals
              ON signals.id = simulated_trades.signal_id
            GROUP BY signals.signal_type
        )
        SELECT
            signal_counts.signal_type,
            signal_counts.signal_count,
            COALESCE(trade_stats.simulated_trade_count, 0) AS simulated_trade_count,
            COALESCE(trade_stats.open_trades, 0) AS open_trades,
            COALESCE(trade_stats.closed_trades, 0) AS closed_trades,
            COALESCE(trade_stats.wins, 0) AS wins,
            COALESCE(trade_stats.total_pnl, 0) AS total_pnl,
            COALESCE(trade_stats.avg_pnl, 0) AS avg_pnl,
            COALESCE(trade_stats.avg_hold_seconds, 0) AS avg_hold_seconds
        FROM signal_counts
        LEFT JOIN trade_stats
          ON trade_stats.signal_type = signal_counts.signal_type
        ORDER BY total_pnl DESC, closed_trades DESC
    """)
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()

    for row in rows:
        closed_trades = row["closed_trades"] or 0
        wins = row["wins"] or 0
        row["win_rate"] = round((wins / closed_trades * 100) if closed_trades else 0.0, 1)
        row["avg_pnl"] = round(row["avg_pnl"] or 0.0, 4)
        row["total_pnl"] = round(row["total_pnl"] or 0.0, 4)
        row["avg_hold_seconds"] = float(row["avg_hold_seconds"] or 0.0)

    return rows


def get_top_bottom_traders(limit: int = 3, min_closed_trades: int = 1) -> dict[str, list[dict]]:
    """
    Returns best and worst traders by realized forward PnL.
    """
    trader_rows = get_trader_signal_quality(limit=1000, min_closed_trades=min_closed_trades)
    ranked = sorted(trader_rows, key=lambda row: (row["total_pnl"], row["win_rate"]), reverse=True)
    return {
        "top": ranked[:limit],
        "bottom": sorted(ranked, key=lambda row: (row["total_pnl"], row["win_rate"]))[:limit],
    }
