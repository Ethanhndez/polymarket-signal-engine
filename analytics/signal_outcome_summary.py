from __future__ import annotations

from statistics import median

from analytics.signal_outcomes import MARKOUT_HORIZONS, get_signal_outcome_view


DEFAULT_OUTCOME_LIMIT = 10000
DEFAULT_SORT_HORIZON = "1h"


def get_signal_type_markout_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    """
    Returns grouped forward-markout quality by signal type.

    Sorting defaults to average 1h markout, then 1h sample count, then
    alphabetical signal type.
    """
    _validate_horizon(sort_horizon)
    outcome_rows = get_signal_outcome_view(limit=limit)

    grouped: dict[str, list[dict]] = {}
    for row in outcome_rows:
        signal_type = row.get("signal_type") or "UNKNOWN"
        grouped.setdefault(signal_type, []).append(row)

    summary_rows = [
        _build_summary_row(
            group_key="signal_type",
            group_value=signal_type,
            outcome_rows=rows,
        )
        for signal_type, rows in grouped.items()
    ]

    return _sort_summary_rows(summary_rows, sort_horizon=sort_horizon, label_key="signal_type")


def get_trader_markout_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    min_sample_size: int = 3,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    """
    Returns grouped forward-markout quality by trader.

    Traders below min_sample_size remain visible and are flagged as LOW_SAMPLE.
    Sample checks use the non-null markout count at the chosen sort horizon.
    """
    _validate_horizon(sort_horizon)
    outcome_rows = get_signal_outcome_view(limit=limit)

    grouped: dict[tuple[str, str | None], list[dict]] = {}
    for row in outcome_rows:
        trader_key = (row.get("trader_address") or "UNKNOWN", row.get("trader_name"))
        grouped.setdefault(trader_key, []).append(row)

    summary_rows = []
    for (trader_address, trader_name), rows in grouped.items():
        summary_row = _build_summary_row(
            group_key="trader_address",
            group_value=trader_address,
            outcome_rows=rows,
        )
        sample_count = summary_row[f"{sort_horizon}_count"]
        summary_row["trader_name"] = trader_name or trader_address[:12]
        summary_row["sample_flag"] = "LOW" if sample_count < min_sample_size else "OK"
        summary_row["sample_size_warning"] = sample_count < min_sample_size
        summary_row["sample_status"] = "LOW_SAMPLE" if sample_count < min_sample_size else "SUFFICIENT_SAMPLE"
        summary_rows.append(summary_row)

    return sorted(
        summary_rows,
        key=lambda row: (
            row["sample_size_warning"],
            row.get(f"{sort_horizon}_avg_markout") is None,
            -(row.get(f"{sort_horizon}_avg_markout") or 0.0),
            -(row.get(f"{sort_horizon}_count") or 0),
            row.get("trader_name") or "",
        ),
    )


def _build_summary_row(
    group_key: str,
    group_value: str,
    outcome_rows: list[dict],
) -> dict:
    summary_row = {
        group_key: group_value,
        "signal_count": len(outcome_rows),
    }

    for horizon_label in MARKOUT_HORIZONS:
        markout_key = f"markout_{horizon_label}"
        markouts = [
            float(row[markout_key])
            for row in outcome_rows
            if row.get(markout_key) is not None
        ]

        summary_row[f"{horizon_label}_count"] = len(markouts)
        summary_row[f"{horizon_label}_avg_markout"] = round(sum(markouts) / len(markouts), 6) if markouts else None
        summary_row[f"{horizon_label}_hit_rate"] = round(
            (sum(1 for value in markouts if value > 0) / len(markouts)) * 100,
            1,
        ) if markouts else None
        summary_row[f"{horizon_label}_median_markout"] = round(median(markouts), 6) if markouts else None

    return summary_row


def _sort_summary_rows(
    rows: list[dict],
    sort_horizon: str,
    label_key: str,
) -> list[dict]:
    return sorted(
        rows,
        key=lambda row: (
            row.get(f"{sort_horizon}_avg_markout") is None,
            -(row.get(f"{sort_horizon}_avg_markout") or 0.0),
            -(row.get(f"{sort_horizon}_count") or 0),
            row.get(label_key) or "",
        ),
    )


def _validate_horizon(horizon: str) -> None:
    if horizon not in MARKOUT_HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
