from __future__ import annotations

from analytics.markout_coverage import (
    get_markout_coverage_by_signal_type,
    get_markout_coverage_summary,
)
from analytics.signal_outcome_summary import get_signal_type_markout_summary
from analytics.signal_outcomes import get_signal_outcome_view
from analytics.signal_quality import get_trader_signal_quality


DEFAULT_SIGNAL_LIMIT = 20
DEFAULT_ANALYTICS_LIMIT = 10000

TRADER_COMPONENT_MAX = 35
SIGNAL_TYPE_COMPONENT_MAX = 35
SAMPLE_CONFIDENCE_MAX = 15
COVERAGE_CONFIDENCE_MAX = 15
TOTAL_SCORE_MAX = 100


def get_signal_score_view(
    limit: int = DEFAULT_SIGNAL_LIMIT,
    signal_type: str | None = None,
    trader_address: str | None = None,
) -> list[dict]:
    """
    Returns recent signals with a transparent, bounded v1 prioritization score.

    Scoring is deterministic and uses only existing read-side analytics surfaces:
    - trader forward quality from simulated trade outcomes
    - signal-type forward markout quality
    - sample sufficiency
    - markout coverage confidence

    This is a conservative prioritization layer, not a prediction model.
    """
    signal_rows = get_signal_outcome_view(
        limit=limit,
        signal_type=signal_type,
        trader_address=trader_address,
    )

    trader_quality_map = {
        row["trader_address"]: row
        for row in get_trader_signal_quality(limit=DEFAULT_ANALYTICS_LIMIT, min_closed_trades=0)
    }
    signal_type_summary_map = {
        row["signal_type"]: row
        for row in get_signal_type_markout_summary(limit=DEFAULT_ANALYTICS_LIMIT, sort_horizon="1h")
    }
    signal_type_coverage_map = {
        row["signal_type"]: row
        for row in get_markout_coverage_by_signal_type(limit=DEFAULT_ANALYTICS_LIMIT, sort_horizon="1h")
    }
    overall_coverage = get_markout_coverage_summary(limit=DEFAULT_ANALYTICS_LIMIT)

    scored_rows = []
    for row in signal_rows:
        trader_row = trader_quality_map.get(row["trader_address"], {})
        signal_type_row = signal_type_summary_map.get(row["signal_type"], {})
        coverage_row = signal_type_coverage_map.get(row["signal_type"]) or overall_coverage

        trader_component = _score_trader_component(trader_row)
        signal_type_component = _score_signal_type_component(signal_type_row)
        sample_confidence_component = _score_sample_confidence(trader_row, signal_type_row)
        coverage_confidence_component = _score_coverage_confidence(coverage_row)
        total_score = min(
            TOTAL_SCORE_MAX,
            trader_component
            + signal_type_component
            + sample_confidence_component
            + coverage_confidence_component,
        )

        score_status = _get_score_status(total_score)
        sample_status = _get_sample_status(sample_confidence_component)
        coverage_status = _get_coverage_status(coverage_confidence_component)

        scored_rows.append({
            "signal_id": row["signal_id"],
            "trader_address": row["trader_address"],
            "trader_name": row.get("trader_name") or row["trader_address"][:12],
            "signal_type": row["signal_type"],
            "signal_timestamp": row["signal_timestamp"],
            "total_score": total_score,
            "score_status": score_status,
            "trader_component": trader_component,
            "signal_type_component": signal_type_component,
            "sample_confidence_component": sample_confidence_component,
            "coverage_confidence_component": coverage_confidence_component,
            "trader_closed_trades": int(trader_row.get("closed_trades", 0) or 0),
            "trader_win_rate": float(trader_row.get("win_rate", 0.0) or 0.0),
            "trader_avg_pnl": float(trader_row.get("avg_pnl_per_closed_trade", 0.0) or 0.0),
            "trader_total_pnl": float(trader_row.get("total_pnl", 0.0) or 0.0),
            "signal_type_1h_avg_markout": signal_type_row.get("1h_avg_markout"),
            "signal_type_1h_hit_rate": signal_type_row.get("1h_hit_rate"),
            "signal_type_1h_count": int(signal_type_row.get("1h_count", 0) or 0),
            "signal_type_6h_count": int(signal_type_row.get("6h_count", 0) or 0),
            "coverage_1h_pct": coverage_row.get("coverage_1h_pct"),
            "coverage_6h_pct": coverage_row.get("coverage_6h_pct"),
            "sample_status": sample_status,
            "coverage_status": coverage_status,
            "score_summary": (
                f"Trader {trader_component}/{TRADER_COMPONENT_MAX}, "
                f"type {signal_type_component}/{SIGNAL_TYPE_COMPONENT_MAX}, "
                f"sample {sample_status.lower()}, "
                f"coverage {coverage_status.lower()}"
            ),
        })

    return scored_rows


def _score_trader_component(trader_row: dict) -> int:
    if not trader_row or not trader_row.get("closed_trades"):
        return 0

    score = 15
    win_rate = float(trader_row.get("win_rate", 0.0) or 0.0)
    avg_pnl = float(trader_row.get("avg_pnl_per_closed_trade", 0.0) or 0.0)
    total_pnl = float(trader_row.get("total_pnl", 0.0) or 0.0)

    if win_rate >= 65:
        score += 10
    elif win_rate >= 55:
        score += 6
    elif win_rate >= 45:
        score += 2
    elif win_rate < 35:
        score -= 7
    else:
        score -= 3

    if avg_pnl >= 5:
        score += 6
    elif avg_pnl >= 1:
        score += 3
    elif avg_pnl <= -5:
        score -= 6
    elif avg_pnl <= -1:
        score -= 3

    if total_pnl >= 25:
        score += 4
    elif total_pnl > 0:
        score += 2
    elif total_pnl <= -25:
        score -= 4
    elif total_pnl < 0:
        score -= 2

    return max(0, min(TRADER_COMPONENT_MAX, score))


def _score_signal_type_component(signal_type_row: dict) -> int:
    score = 15
    one_hour_markout = signal_type_row.get("1h_avg_markout")
    one_hour_hit_rate = signal_type_row.get("1h_hit_rate")

    if one_hour_markout is not None:
        one_hour_markout = float(one_hour_markout)
        if one_hour_markout >= 0.05:
            score += 12
        elif one_hour_markout >= 0.02:
            score += 8
        elif one_hour_markout > 0:
            score += 4
        elif one_hour_markout <= -0.05:
            score -= 12
        elif one_hour_markout <= -0.02:
            score -= 8
        elif one_hour_markout < 0:
            score -= 4

    if one_hour_hit_rate is not None:
        one_hour_hit_rate = float(one_hour_hit_rate)
        if one_hour_hit_rate >= 65:
            score += 8
        elif one_hour_hit_rate >= 55:
            score += 4
        elif one_hour_hit_rate < 35:
            score -= 8
        elif one_hour_hit_rate < 45:
            score -= 4

    return max(0, min(SIGNAL_TYPE_COMPONENT_MAX, score))


def _score_sample_confidence(trader_row: dict, signal_type_row: dict) -> int:
    trader_closed_trades = int(trader_row.get("closed_trades", 0) or 0)
    signal_type_one_hour_count = int(signal_type_row.get("1h_count", 0) or 0)

    score = _sample_points(trader_closed_trades) + _sample_points(signal_type_one_hour_count)
    return max(0, min(SAMPLE_CONFIDENCE_MAX, score))


def _sample_points(sample_count: int) -> int:
    if sample_count >= 50:
        return 8
    if sample_count >= 20:
        return 6
    if sample_count >= 10:
        return 4
    if sample_count >= 5:
        return 2
    if sample_count >= 3:
        return 1
    return 0


def _score_coverage_confidence(coverage_row: dict) -> int:
    one_hour_pct = float(coverage_row.get("coverage_1h_pct", 0.0) or 0.0)
    six_hour_pct = float(coverage_row.get("coverage_6h_pct", 0.0) or 0.0)

    score = _coverage_points(one_hour_pct, high=80, medium=60, low=40, thin=20)
    score += _coverage_points(six_hour_pct, high=70, medium=50, low=30, thin=10)
    return max(0, min(COVERAGE_CONFIDENCE_MAX, score))


def _coverage_points(
    coverage_pct: float,
    high: int,
    medium: int,
    low: int,
    thin: int,
) -> int:
    if coverage_pct >= high:
        return 8
    if coverage_pct >= medium:
        return 6
    if coverage_pct >= low:
        return 4
    if coverage_pct >= thin:
        return 2
    return 0


def _get_score_status(total_score: int) -> str:
    if total_score >= 70:
        return "HIGH"
    if total_score >= 45:
        return "MEDIUM"
    return "LOW"


def _get_sample_status(component_score: int) -> str:
    if component_score >= 10:
        return "SUFFICIENT"
    if component_score >= 5:
        return "BUILDING"
    return "THIN"


def _get_coverage_status(component_score: int) -> str:
    if component_score >= 10:
        return "STRONG"
    if component_score >= 5:
        return "MODERATE"
    return "THIN"
