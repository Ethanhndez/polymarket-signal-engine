from analytics.trader_ranking import build_trader_performance_rows


MISMATCH_THRESHOLD = 3


def get_trader_diagnostic_view(
    limit: int = 10,
    min_sample_size: int = 3,
) -> list[dict]:
    """
    Returns a compact external-vs-internal mismatch view for tracked traders.

    rank_delta is defined as:
    - external_rank - internal_rank_by_realized_pnl

    Positive values indicate a trader ranks better internally than externally.
    Negative values indicate a trader ranks better externally than internally.
    """
    diagnostic_rows = build_trader_performance_rows(min_sample_size=min_sample_size)
    internal_ranked_rows = sorted(
        diagnostic_rows,
        key=lambda row: (row["system_total_pnl"], row["system_win_rate"], row["closed_simulated_trades"]),
        reverse=True,
    )

    for internal_rank, row in enumerate(internal_ranked_rows, start=1):
        row["internal_rank_by_realized_pnl"] = internal_rank
        row["rank_delta"] = row["external_rank"] - internal_rank
        row["average_hold_time"] = round(row["avg_hold_seconds"], 1)
        row["system_realized_total_pnl"] = row["system_total_pnl"]
        row["system_average_pnl"] = row["system_avg_pnl"]
        row["diagnostic_label"] = _get_diagnostic_label(
            rank_delta=row["rank_delta"],
            closed_simulated_trades=row["closed_simulated_trades"],
            min_sample_size=min_sample_size,
        )

    internal_ranked_rows.sort(
        key=lambda row: (
            0 if row["sample_size_warning"] else 1,
            abs(row["rank_delta"]),
            row["system_total_pnl"],
            row["external_pnl"],
        ),
        reverse=True,
    )

    trimmed_rows = []
    for row in internal_ranked_rows[:limit]:
        trimmed_rows.append({
            "address": row["trader_address"],
            "name": row["name"],
            "external_rank": row["external_rank"],
            "internal_rank_by_realized_pnl": row["internal_rank_by_realized_pnl"],
            "rank_delta": row["rank_delta"],
            "external_pnl": row["external_pnl"],
            "external_volume": row["external_volume"],
            "total_signals": row["total_signals"],
            "closed_simulated_trades": row["closed_simulated_trades"],
            "open_simulated_trades": row["open_simulated_trades"],
            "system_realized_total_pnl": row["system_realized_total_pnl"],
            "system_win_rate": row["system_win_rate"],
            "system_average_pnl": row["system_average_pnl"],
            "average_hold_time": row["average_hold_time"],
            "sample_flag": row["sample_flag"],
            "diagnostic_label": row["diagnostic_label"],
        })

    return trimmed_rows


def _get_diagnostic_label(
    rank_delta: int,
    closed_simulated_trades: int,
    min_sample_size: int,
) -> str:
    if closed_simulated_trades < min_sample_size:
        return "INSUFFICIENT_SAMPLE"
    if rank_delta >= MISMATCH_THRESHOLD:
        return "OUTPERFORMING_EXTERNAL"
    if rank_delta <= -MISMATCH_THRESHOLD:
        return "UNDERPERFORMING_EXTERNAL"
    return "NEUTRAL"
