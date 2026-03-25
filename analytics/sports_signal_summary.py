from __future__ import annotations

from analytics.signal_outcomes import MARKOUT_HORIZONS, get_signal_outcome_view


DEFAULT_OUTCOME_LIMIT = 10000
DEFAULT_SORT_HORIZON = "1h"
EXCLUDED_PRE_EVENT_BUCKETS = {"LIVE_OR_CLOSED"}
SPORTS_TOKENS = (
    "nba", "ncaa", "nfl", "nhl", "mlb", "wnba", "soccer", "ufc", "fight",
    "playoff", "tournament", "rookie of the year", "vs.", "spread", "o/u",
)


def get_sports_signal_outcomes(limit: int = DEFAULT_OUTCOME_LIMIT) -> list[dict]:
    """Returns recent sports-only signal outcomes with event timing context."""
    return [
        row for row in get_signal_outcome_view(limit=limit)
        if _is_sports_row(row)
    ]


def get_sports_signal_type_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    _validate_horizon(sort_horizon)
    return _build_grouped_summary(
        rows=get_sports_signal_outcomes(limit=limit),
        group_key="signal_type",
        sort_horizon=sort_horizon,
    )


def get_sports_timing_bucket_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    _validate_horizon(sort_horizon)
    return _build_grouped_summary(
        rows=get_sports_signal_outcomes(limit=limit),
        group_key="event_timing_bucket",
        sort_horizon=sort_horizon,
    )


def get_sports_trader_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    min_sample_size: int = 3,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    _validate_horizon(sort_horizon)
    summary_rows = _build_grouped_summary(
        rows=get_sports_signal_outcomes(limit=limit),
        group_key="trader_address",
        sort_horizon=sort_horizon,
        label_getter=lambda row: row.get("trader_name") or (row.get("trader_address") or "UNKNOWN")[:12],
    )
    for row in summary_rows:
        sample_count = int(row.get(f"{sort_horizon}_count") or 0)
        row["sample_flag"] = "LOW" if sample_count < min_sample_size else "OK"
        row["sample_size_warning"] = sample_count < min_sample_size
    return summary_rows


def get_ranked_sports_trader_view(
    limit: int = 10,
    min_sample_size: int = 5,
    sort_horizon: str = "15m",
) -> list[dict]:
    _validate_horizon(sort_horizon)
    ranked_rows = _build_grouped_summary(
        rows=_filter_pre_event_rows(get_sports_signal_outcomes(limit=DEFAULT_OUTCOME_LIMIT)),
        group_key="trader_address",
        sort_horizon=sort_horizon,
        label_getter=lambda row: row.get("trader_name") or (row.get("trader_address") or "UNKNOWN")[:12],
    )
    for row in ranked_rows:
        sample_count = int(row.get(f"{sort_horizon}_count") or 0)
        row["sample_flag"] = "LOW" if sample_count < min_sample_size else "OK"
        row["sample_size_warning"] = sample_count < min_sample_size

    return sorted(
        ranked_rows,
        key=lambda row: (
            row["sample_size_warning"],
            row.get(f"{sort_horizon}_avg_markout") is None,
            -(row.get(f"{sort_horizon}_avg_markout") or 0.0),
            -(row.get(f"{sort_horizon}_count") or 0),
            row.get("label") or "",
        ),
    )[:limit]


def _build_grouped_summary(
    rows: list[dict],
    group_key: str,
    sort_horizon: str,
    label_getter=None,
) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        label = row.get(group_key) or "UNKNOWN"
        grouped.setdefault(str(label), []).append(row)

    summary_rows = []
    for label, group_rows in grouped.items():
        summary_row = {
            group_key: label,
            "signal_count": len(group_rows),
            "avg_hours_to_event_end": _avg_number(group_rows, "hours_to_event_end"),
            "avg_hours_to_resolution": _avg_number(group_rows, "hours_to_resolution"),
        }
        if label_getter:
            summary_row["label"] = label_getter(group_rows[0])

        for horizon_label in MARKOUT_HORIZONS:
            markouts = [
                float(row[f"markout_{horizon_label}"])
                for row in group_rows
                if row.get(f"markout_{horizon_label}") is not None
            ]
            summary_row[f"{horizon_label}_count"] = len(markouts)
            summary_row[f"{horizon_label}_avg_markout"] = round(sum(markouts) / len(markouts), 6) if markouts else None
            summary_row[f"{horizon_label}_hit_rate"] = round(
                (sum(1 for value in markouts if value > 0) / len(markouts)) * 100,
                1,
            ) if markouts else None

        summary_rows.append(summary_row)

    label_key = "label" if label_getter else group_key
    return sorted(
        summary_rows,
        key=lambda row: (
            row.get(f"{sort_horizon}_avg_markout") is None,
            -(row.get(f"{sort_horizon}_avg_markout") or 0.0),
            -(row.get(f"{sort_horizon}_count") or 0),
            row.get(label_key) or "",
        ),
    )


def _avg_number(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return round(sum(values) / len(values), 2) if values else None


def _filter_pre_event_rows(rows: list[dict]) -> list[dict]:
    return [
        row for row in rows
        if (row.get("event_timing_bucket") or "UNKNOWN") not in EXCLUDED_PRE_EVENT_BUCKETS
    ]


def get_pre_event_sports_signal_outcomes(limit: int = DEFAULT_OUTCOME_LIMIT) -> list[dict]:
    """Returns sports signal outcomes excluding live or closed event rows."""
    return _filter_pre_event_rows(get_sports_signal_outcomes(limit=limit))


def _is_sports_row(row: dict) -> bool:
    if str(row.get("category") or "").strip().lower() == "sports":
        return True

    search_text = " ".join(
        str(row.get(key) or "")
        for key in ("subcategory", "event_title", "market_question", "market_slug")
    ).lower()
    return any(token in search_text for token in SPORTS_TOKENS)


def _validate_horizon(horizon: str) -> None:
    if horizon not in MARKOUT_HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
