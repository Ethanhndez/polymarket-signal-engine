from __future__ import annotations

from analytics.sports_signal_summary import (
    get_ranked_sports_trader_view,
    get_sports_signal_outcomes,
    get_sports_signal_type_summary,
    get_sports_timing_bucket_summary,
)


DEFAULT_SIGNAL_LIMIT = 20
DEFAULT_ANALYTICS_LIMIT = 10000
DEFAULT_MIN_HOURS_TO_EVENT = 1.0
DEFAULT_MAX_ROWS_PER_TRADER = 2

TRADER_COMPONENT_MAX = 40
SIGNAL_TYPE_COMPONENT_MAX = 25
TIMING_COMPONENT_MAX = 20
SAMPLE_COMPONENT_MAX = 15
TOTAL_SCORE_MAX = 100
EXCLUDED_TIMING_BUCKETS = {"LIVE_OR_CLOSED"}


def get_sports_signal_score_view(
    limit: int = DEFAULT_SIGNAL_LIMIT,
    min_hours_to_event_end: float = DEFAULT_MIN_HOURS_TO_EVENT,
    max_rows_per_trader: int = DEFAULT_MAX_ROWS_PER_TRADER,
) -> list[dict]:
    signal_rows = [
        row for row in get_sports_signal_outcomes(limit=DEFAULT_ANALYTICS_LIMIT)
        if _is_rankable_pre_event_row(row, min_hours_to_event_end=min_hours_to_event_end)
    ]

    trader_map = {
        row["trader_address"]: row
        for row in get_ranked_sports_trader_view(
            limit=DEFAULT_ANALYTICS_LIMIT,
            min_sample_size=5,
            sort_horizon="15m",
        )
    }
    signal_type_map = {
        row["signal_type"]: row
        for row in get_sports_signal_type_summary(limit=DEFAULT_ANALYTICS_LIMIT, sort_horizon="15m")
    }
    timing_map = {
        row["event_timing_bucket"]: row
        for row in get_sports_timing_bucket_summary(limit=DEFAULT_ANALYTICS_LIMIT, sort_horizon="15m")
    }

    scored_rows = []
    for row in signal_rows:
        trader_row = trader_map.get(row["trader_address"], {})
        signal_type_row = signal_type_map.get(row["signal_type"], {})
        timing_row = timing_map.get(row["event_timing_bucket"], {})

        trader_component = _score_trader_component(trader_row)
        signal_type_component = _score_forward_component(signal_type_row, base=10, max_score=SIGNAL_TYPE_COMPONENT_MAX)
        timing_component = _score_forward_component(timing_row, base=8, max_score=TIMING_COMPONENT_MAX)
        sample_component = _score_sample_component(trader_row, signal_type_row, timing_row)
        total_score = min(
            TOTAL_SCORE_MAX,
            trader_component + signal_type_component + timing_component + sample_component,
        )

        scored_rows.append({
            "signal_id": row["signal_id"],
            "trader_address": row["trader_address"],
            "trader_name": row.get("trader_name") or row["trader_address"][:12],
            "signal_type": row["signal_type"],
            "signal_timestamp": row["signal_timestamp"],
            "event_title": row.get("event_title"),
            "market_question": row.get("market_question"),
            "event_timing_bucket": row.get("event_timing_bucket"),
            "hours_to_event_end": row.get("hours_to_event_end"),
            "sports_score": total_score,
            "score_status": _get_score_status(total_score),
            "trader_component": trader_component,
            "signal_type_component": signal_type_component,
            "timing_component": timing_component,
            "sample_component": sample_component,
            "score_summary": (
                f"Trader {trader_component}/{TRADER_COMPONENT_MAX}, "
                f"type {signal_type_component}/{SIGNAL_TYPE_COMPONENT_MAX}, "
                f"timing {timing_component}/{TIMING_COMPONENT_MAX}, "
                f"sample {_get_sample_status(sample_component).lower()}"
            ),
        })

    scored_rows = _dedupe_scored_rows(scored_rows)
    scored_rows.sort(
        key=lambda row: (
            row["sports_score"],
            row["signal_timestamp"],
            row["signal_id"],
        ),
        reverse=True,
    )
    return _apply_trader_cap(scored_rows, limit=limit, max_rows_per_trader=max_rows_per_trader)


def _score_trader_component(trader_row: dict) -> int:
    if not trader_row or trader_row.get("sample_size_warning"):
        return 0

    score = 15
    avg_markout = float(trader_row.get("15m_avg_markout", 0.0) or 0.0)
    hit_rate = float(trader_row.get("15m_hit_rate", 0.0) or 0.0)

    if avg_markout >= 0.01:
        score += 12
    elif avg_markout > 0:
        score += 7
    elif avg_markout <= -0.01:
        score -= 10
    elif avg_markout < 0:
        score -= 5

    if hit_rate >= 60:
        score += 13
    elif hit_rate >= 45:
        score += 7
    elif hit_rate < 20:
        score -= 8
    elif hit_rate < 35:
        score -= 4

    return max(0, min(TRADER_COMPONENT_MAX, score))


def _score_forward_component(summary_row: dict, base: int, max_score: int) -> int:
    if not summary_row:
        return 0

    score = base
    avg_markout = float(summary_row.get("15m_avg_markout", 0.0) or 0.0)
    hit_rate = float(summary_row.get("15m_hit_rate", 0.0) or 0.0)

    if avg_markout >= 0.01:
        score += 8
    elif avg_markout > 0:
        score += 4
    elif avg_markout <= -0.01:
        score -= 8
    elif avg_markout < 0:
        score -= 4

    if hit_rate >= 55:
        score += 6
    elif hit_rate >= 45:
        score += 3
    elif hit_rate < 20:
        score -= 4
    elif hit_rate < 35:
        score -= 2

    return max(0, min(max_score, score))


def _score_sample_component(trader_row: dict, signal_type_row: dict, timing_row: dict) -> int:
    score = (
        _sample_points(int(trader_row.get("15m_count", 0) or 0), high=50, medium=20, low=10)
        + _sample_points(int(signal_type_row.get("15m_count", 0) or 0), high=100, medium=40, low=15)
        + _sample_points(int(timing_row.get("15m_count", 0) or 0), high=80, medium=30, low=10)
    )
    return max(0, min(SAMPLE_COMPONENT_MAX, score))


def _sample_points(count: int, high: int, medium: int, low: int) -> int:
    if count >= high:
        return 5
    if count >= medium:
        return 3
    if count >= low:
        return 1
    return 0


def _get_sample_status(component_score: int) -> str:
    if component_score >= 10:
        return "SUFFICIENT"
    if component_score >= 5:
        return "BUILDING"
    return "THIN"


def _get_score_status(total_score: int) -> str:
    if total_score >= 65:
        return "HIGH"
    if total_score >= 40:
        return "MEDIUM"
    return "LOW"


def _is_rankable_pre_event_row(row: dict, min_hours_to_event_end: float) -> bool:
    if row.get("event_timing_bucket") in EXCLUDED_TIMING_BUCKETS:
        return False

    hours_to_event_end = row.get("hours_to_event_end")
    if hours_to_event_end is None:
        return False

    return float(hours_to_event_end) >= float(min_hours_to_event_end)


def _dedupe_scored_rows(rows: list[dict]) -> list[dict]:
    deduped: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        dedupe_key = (
            str(row.get("market_question") or row.get("event_title") or row["signal_id"]),
            str(row["signal_type"]),
            str(row["trader_address"]),
        )
        existing = deduped.get(dedupe_key)
        if existing is None or _is_better_row(row, existing):
            deduped[dedupe_key] = row
    return list(deduped.values())


def _is_better_row(candidate: dict, current: dict) -> bool:
    return (
        candidate["sports_score"],
        candidate["signal_timestamp"],
        candidate["signal_id"],
    ) > (
        current["sports_score"],
        current["signal_timestamp"],
        current["signal_id"],
    )


def _apply_trader_cap(rows: list[dict], limit: int, max_rows_per_trader: int) -> list[dict]:
    selected_rows: list[dict] = []
    trader_counts: dict[str, int] = {}

    for row in rows:
        trader_key = str(row["trader_address"])
        if trader_counts.get(trader_key, 0) >= max_rows_per_trader:
            continue

        selected_rows.append(row)
        trader_counts[trader_key] = trader_counts.get(trader_key, 0) + 1
        if len(selected_rows) >= limit:
            break

    return selected_rows
