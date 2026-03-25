from __future__ import annotations

from analytics.category_diagnostics import get_category_diagnostic_view
from analytics.sports_subcategory_diagnostics import get_sports_subcategory_diagnostic_view


def get_provisional_category_selection() -> dict:
    category_rows = get_category_diagnostic_view(limit=3, sort_horizon="15m")
    sports_rows = get_sports_subcategory_diagnostic_view(limit=3, sort_horizon="15m")

    top_category = category_rows[0] if category_rows else {}
    top_sports_bucket = sports_rows[0] if sports_rows else {}

    return {
        "top_category": top_category.get("category") or "UNKNOWN",
        "category_rank": int(top_category.get("selection_score") or 0),
        "category_status": top_category.get("selection_status") or "THIN",
        "category_signals": int(top_category.get("signal_count") or 0),
        "category_traders": int(top_category.get("trader_count") or 0),
        "category_15m_coverage_pct": top_category.get("15m_coverage_pct"),
        "top_sports_bucket": top_sports_bucket.get("sports_bucket") or "UNKNOWN",
        "sports_bucket_rank": int(top_sports_bucket.get("selection_score") or 0),
        "sports_bucket_signals": int(top_sports_bucket.get("signal_count") or 0),
        "sports_bucket_traders": int(top_sports_bucket.get("trader_count") or 0),
        "sports_bucket_15m_coverage_pct": top_sports_bucket.get("15m_coverage_pct"),
        "summary": _build_summary(top_category, top_sports_bucket),
    }


def _build_summary(top_category: dict, top_sports_bucket: dict) -> str:
    category = top_category.get("category") or "UNKNOWN"
    category_rank = int(top_category.get("selection_score") or 0)
    sports_bucket = top_sports_bucket.get("sports_bucket") or "UNKNOWN"
    sports_bucket_rank = int(top_sports_bucket.get("selection_score") or 0)

    if category == "Sports":
        return (
            f"Sports is the current active winner (rank {category_rank}) "
            f"and {sports_bucket} is the strongest active sports wedge (rank {sports_bucket_rank})."
        )

    return f"{category} is the current active winner (rank {category_rank})."
