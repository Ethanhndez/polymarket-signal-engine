from analytics.signal_quality import get_trader_signal_quality
from db.database import get_connection


RANK_METRICS = {
    "realized_total_pnl": lambda row: (row["system_total_pnl"], row["system_win_rate"], row["closed_simulated_trades"]),
    "win_rate": lambda row: (row["system_win_rate"], row["system_total_pnl"], row["closed_simulated_trades"]),
    "average_pnl": lambda row: (row["system_avg_pnl"], row["system_total_pnl"], row["closed_simulated_trades"]),
}


def _build_quality_map() -> dict[str, dict]:
    quality_rows = get_trader_signal_quality(limit=10000, min_closed_trades=0)
    return {row["trader_address"]: row for row in quality_rows}


def build_trader_performance_rows(min_sample_size: int = 3) -> list[dict]:
    """
    Returns tracked traders joined with read-only forward-performance metrics.
    """
    quality_map = _build_quality_map()

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT
            address,
            name,
            pnl AS external_pnl,
            volume AS external_volume
        FROM traders
        ORDER BY pnl DESC, volume DESC, address ASC
    """)
    trader_rows = [dict(row) for row in cursor.fetchall()]
    conn.close()

    performance_rows = []
    for external_rank, trader in enumerate(trader_rows, start=1):
        quality = quality_map.get(trader["address"], {})
        closed_trades = int(quality.get("closed_trades", 0) or 0)
        open_trades = int(quality.get("open_trades", 0) or 0)
        total_signals = int(quality.get("signal_count", 0) or 0)
        avg_hold_seconds = float(quality.get("avg_hold_seconds", 0.0) or 0.0)

        performance_rows.append({
            "trader_address": trader["address"],
            "name": trader.get("name") or trader["address"][:12],
            "external_rank": external_rank,
            "external_pnl": float(trader.get("external_pnl") or 0.0),
            "external_volume": float(trader.get("external_volume") or 0.0),
            "total_signals": total_signals,
            "closed_simulated_trades": closed_trades,
            "open_simulated_trades": open_trades,
            "system_total_pnl": float(quality.get("total_pnl", 0.0) or 0.0),
            "system_win_rate": float(quality.get("win_rate", 0.0) or 0.0),
            "system_avg_pnl": float(quality.get("avg_pnl_per_closed_trade", 0.0) or 0.0),
            "avg_hold_seconds": avg_hold_seconds,
            "sample_flag": "LOW" if closed_trades < min_sample_size else "OK",
            "sample_size_warning": closed_trades < min_sample_size,
        })

    for row in performance_rows:
        row["external_pnl"] = round(row["external_pnl"], 2)
        row["external_volume"] = round(row["external_volume"], 2)
        row["system_total_pnl"] = round(row["system_total_pnl"], 4)
        row["system_avg_pnl"] = round(row["system_avg_pnl"], 4)

    return performance_rows


def get_ranked_trader_view(
    rank_by: str = "realized_total_pnl",
    limit: int = 10,
    min_sample_size: int = 3,
) -> list[dict]:
    """
    Returns a joined external-vs-internal ranking view for tracked traders.

    rank_by options:
    - realized_total_pnl
    - win_rate
    - average_pnl
    """
    if rank_by not in RANK_METRICS:
        raise ValueError(f"Unsupported rank_by: {rank_by}")

    ranked_rows = build_trader_performance_rows(min_sample_size=min_sample_size)

    ranked_rows.sort(
        key=lambda row: (
            0 if row["sample_size_warning"] else 1,
            *RANK_METRICS[rank_by](row),
        ),
        reverse=True,
    )

    for system_rank, row in enumerate(ranked_rows, start=1):
        row["system_rank"] = system_rank

    return ranked_rows[:limit]
