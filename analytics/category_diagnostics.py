from __future__ import annotations

from analytics.signal_outcomes import MARKOUT_HORIZONS, get_signal_outcome_view


DEFAULT_OUTCOME_LIMIT = 10000
DEFAULT_SORT_HORIZON = "15m"


def get_category_diagnostic_view(
    limit: int = 10,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    _validate_horizon(sort_horizon)
    outcome_rows = get_signal_outcome_view(limit=DEFAULT_OUTCOME_LIMIT)

    grouped: dict[str, list[dict]] = {}
    for row in outcome_rows:
        category = row.get("category") or "UNKNOWN"
        grouped.setdefault(str(category), []).append(row)

    summary_rows = []
    for category, rows in grouped.items():
        signal_types: dict[str, int] = {}
        for row in rows:
            signal_type = row.get("signal_type") or "UNKNOWN"
            signal_types[signal_type] = signal_types.get(signal_type, 0) + 1

        summary_row = {
            "category": category,
            "signal_count": len(rows),
            "trader_count": len({row.get("trader_address") for row in rows if row.get("trader_address")}),
            "top_signal_type": max(signal_types, key=signal_types.get) if signal_types else "UNKNOWN",
            "avg_hours_to_event_end": _avg_number(rows, "hours_to_event_end"),
        }

        for horizon_label in MARKOUT_HORIZONS:
            markouts = [
                float(row[f"markout_{horizon_label}"])
                for row in rows
                if row.get(f"markout_{horizon_label}") is not None
            ]
            summary_row[f"{horizon_label}_count"] = len(markouts)
            summary_row[f"{horizon_label}_coverage_pct"] = _pct(len(markouts), len(rows))
            summary_row[f"{horizon_label}_avg_markout"] = round(sum(markouts) / len(markouts), 6) if markouts else None

        summary_row["selection_score"] = _get_selection_score(summary_row)
        summary_row["selection_status"] = _get_selection_status(summary_row["selection_score"])
        summary_rows.append(summary_row)

    return sorted(
        summary_rows,
        key=lambda row: (
            -row.get("selection_score", 0),
            -(row.get("signal_count") or 0),
            row.get("category") or "",
        ),
    )[:limit]


def _avg_number(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return round(sum(values) / len(values), 2) if values else None


def _pct(count: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round((count / total) * 100, 1)


def _get_selection_score(row: dict) -> int:
    score = 0

    signal_count = int(row.get("signal_count") or 0)
    trader_count = int(row.get("trader_count") or 0)
    coverage_15m = float(row.get("15m_coverage_pct") or 0.0)
    coverage_1h = float(row.get("1h_coverage_pct") or 0.0)
    avg_hours = row.get("avg_hours_to_event_end")

    if signal_count >= 200:
        score += 4
    elif signal_count >= 75:
        score += 3
    elif signal_count >= 25:
        score += 2
    elif signal_count >= 5:
        score += 1

    if trader_count >= 5:
        score += 4
    elif trader_count >= 3:
        score += 3
    elif trader_count >= 2:
        score += 2
    elif trader_count >= 1:
        score += 1

    if coverage_15m >= 40:
        score += 4
    elif coverage_15m >= 20:
        score += 3
    elif coverage_15m >= 10:
        score += 2
    elif coverage_15m > 0:
        score += 1

    if coverage_1h >= 20:
        score += 4
    elif coverage_1h >= 10:
        score += 3
    elif coverage_1h >= 5:
        score += 2
    elif coverage_1h > 0:
        score += 1

    if avg_hours is not None:
        avg_hours = float(avg_hours)
        if 0 < avg_hours <= 24:
            score += 3
        elif avg_hours <= 72:
            score += 2
        elif avg_hours <= 336:
            score += 1

    return score


def _get_selection_status(score: int) -> str:
    if score >= 15:
        return "STRONG"
    if score >= 10:
        return "PROMISING"
    if score >= 6:
        return "EARLY"
    return "THIN"


def _validate_horizon(horizon: str) -> None:
    if horizon not in MARKOUT_HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
