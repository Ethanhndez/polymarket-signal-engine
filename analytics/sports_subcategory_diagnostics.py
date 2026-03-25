from __future__ import annotations

from analytics.signal_outcomes import MARKOUT_HORIZONS
from analytics.sports_signal_summary import get_pre_event_sports_signal_outcomes


DEFAULT_OUTCOME_LIMIT = 10000
DEFAULT_SORT_HORIZON = "15m"


def get_sports_subcategory_diagnostic_view(
    limit: int = 10,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    _validate_horizon(sort_horizon)
    rows = get_pre_event_sports_signal_outcomes(limit=DEFAULT_OUTCOME_LIMIT)

    grouped: dict[str, list[dict]] = {}
    for row in rows:
        label = _derive_sports_bucket(row)
        grouped.setdefault(label, []).append(row)

    summary_rows = []
    for label, group_rows in grouped.items():
        summary_row = {
            "sports_bucket": label,
            "signal_count": len(group_rows),
            "trader_count": len({row.get("trader_address") for row in group_rows if row.get("trader_address")}),
            "avg_hours_to_event_end": _avg_number(group_rows, "hours_to_event_end"),
        }

        for horizon_label in MARKOUT_HORIZONS:
            markouts = [
                float(row[f"markout_{horizon_label}"])
                for row in group_rows
                if row.get(f"markout_{horizon_label}") is not None
            ]
            summary_row[f"{horizon_label}_count"] = len(markouts)
            summary_row[f"{horizon_label}_coverage_pct"] = _pct(len(markouts), len(group_rows))
            summary_row[f"{horizon_label}_avg_markout"] = round(sum(markouts) / len(markouts), 6) if markouts else None

        summary_row["selection_score"] = _get_selection_score(summary_row)
        summary_rows.append(summary_row)

    return sorted(
        summary_rows,
        key=lambda row: (
            -row["selection_score"],
            -(row.get(f"{sort_horizon}_coverage_pct") or 0.0),
            -(row.get("signal_count") or 0),
            row.get("sports_bucket") or "",
        ),
    )[:limit]


def _derive_sports_bucket(row: dict) -> str:
    text = " ".join(
        str(row.get(key) or "")
        for key in ("subcategory", "event_title", "market_question", "market_slug")
    ).lower()

    if "nba" in text:
        return "NBA"
    if "ncaa" in text or "tournament" in text:
        return "NCAA / Tournament"
    if "nhl" in text or any(team in text for team in ("bruins", "penguins", "panthers", "blackhawks", "oilers", "utah")):
        return "NHL"
    if "ufc" in text or "fight" in text:
        return "UFC / Combat"
    if "spread" in text:
        return "Spread Markets"
    if "o/u" in text:
        return "Totals Markets"
    if "playoff" in text or "finals" in text or "rookie of the year" in text:
        return "Long-Dated Futures"
    return "Other Sports"


def _get_selection_score(row: dict) -> int:
    score = 0
    signal_count = int(row.get("signal_count") or 0)
    trader_count = int(row.get("trader_count") or 0)
    coverage_15m = float(row.get("15m_coverage_pct") or 0.0)
    coverage_1h = float(row.get("1h_coverage_pct") or 0.0)

    if signal_count >= 100:
        score += 4
    elif signal_count >= 40:
        score += 3
    elif signal_count >= 15:
        score += 2
    elif signal_count >= 5:
        score += 1

    if trader_count >= 4:
        score += 4
    elif trader_count >= 3:
        score += 3
    elif trader_count >= 2:
        score += 2
    elif trader_count >= 1:
        score += 1

    if coverage_15m >= 35:
        score += 4
    elif coverage_15m >= 20:
        score += 3
    elif coverage_15m >= 10:
        score += 2
    elif coverage_15m > 0:
        score += 1

    if coverage_1h >= 15:
        score += 4
    elif coverage_1h >= 8:
        score += 3
    elif coverage_1h >= 3:
        score += 2
    elif coverage_1h > 0:
        score += 1

    return score


def _avg_number(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return round(sum(values) / len(values), 2) if values else None


def _pct(count: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round((count / total) * 100, 1)


def _validate_horizon(horizon: str) -> None:
    if horizon not in MARKOUT_HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
