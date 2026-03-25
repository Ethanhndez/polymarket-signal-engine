from __future__ import annotations

from analytics.signal_outcomes import MARKOUT_HORIZONS, get_signal_outcome_view


DEFAULT_OUTCOME_LIMIT = 10000
DEFAULT_SORT_HORIZON = "1h"


def get_markout_coverage_summary(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    signal_type: str | None = None,
    trader_address: str | None = None,
) -> dict:
    """
    Returns overall markout coverage across recent signal outcomes.

    Coverage is defined strictly as a non-null value for the requested field.
    Percentages are measured against total_signals in the examined window.
    """
    outcome_rows = get_signal_outcome_view(
        limit=limit,
        signal_type=signal_type,
        trader_address=trader_address,
    )
    return _build_coverage_row(outcome_rows)


def get_markout_coverage_by_signal_type(
    limit: int = DEFAULT_OUTCOME_LIMIT,
    sort_horizon: str = DEFAULT_SORT_HORIZON,
) -> list[dict]:
    """
    Returns markout coverage grouped by signal type.

    Sorting defaults to the thinnest coverage at 1h first so sparse groups are
    easiest to spot.
    """
    _validate_horizon(sort_horizon)
    outcome_rows = get_signal_outcome_view(limit=limit)

    grouped: dict[str, list[dict]] = {}
    for row in outcome_rows:
        label = row.get("signal_type") or "UNKNOWN"
        grouped.setdefault(label, []).append(row)

    coverage_rows = []
    for signal_type, rows in grouped.items():
        coverage_row = _build_coverage_row(rows)
        coverage_row["signal_type"] = signal_type
        coverage_rows.append(coverage_row)

    return sorted(
        coverage_rows,
        key=lambda row: (
            row.get(f"coverage_{sort_horizon}_pct") is None,
            row.get(f"coverage_{sort_horizon}_pct") or 0.0,
            row.get(f"coverage_{sort_horizon}_count") or 0,
            -(row.get("total_signals") or 0),
            row.get("signal_type") or "",
        ),
    )


def _build_coverage_row(outcome_rows: list[dict]) -> dict:
    total_signals = len(outcome_rows)
    coverage_row = {
        "total_signals": total_signals,
        "entry_price_count": _count_present(outcome_rows, "entry_price"),
    }
    coverage_row["entry_price_pct"] = _pct(coverage_row["entry_price_count"], total_signals)

    for horizon_label in MARKOUT_HORIZONS:
        count = _count_present(outcome_rows, f"markout_{horizon_label}")
        coverage_row[f"coverage_{horizon_label}_count"] = count
        coverage_row[f"coverage_{horizon_label}_pct"] = _pct(count, total_signals)

    return coverage_row


def _count_present(rows: list[dict], key: str) -> int:
    return sum(1 for row in rows if row.get(key) is not None)


def _pct(count: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round((count / total) * 100, 1)


def _validate_horizon(horizon: str) -> None:
    if horizon not in MARKOUT_HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
