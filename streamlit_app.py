from __future__ import annotations

import streamlit as st

from analytics.category_diagnostics import get_category_diagnostic_view
from analytics.category_selection import get_provisional_category_selection
from analytics.manual_trades import get_manual_trade_summary, get_manual_trades
from analytics.signal_outcomes import get_signal_outcome_view
from analytics.signal_quality import get_signal_type_quality, get_trader_signal_quality
from analytics.signal_score import get_signal_score_view
from analytics.sports_signal_score import get_sports_signal_score_view
from analytics.sports_signal_summary import (
    get_ranked_sports_trader_view,
    get_sports_signal_type_summary,
    get_sports_timing_bucket_summary,
)
from analytics.sports_subcategory_diagnostics import get_sports_subcategory_diagnostic_view
from db.database import get_connection
from simulation.paper_trading import get_portfolio_summary


st.set_page_config(
    page_title="Polymarket Signal Engine",
    page_icon="📈",
    layout="wide",
)


@st.cache_data(ttl=30)
def load_dashboard_data() -> dict:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) AS count FROM traders")
    trader_count = int(cursor.fetchone()["count"] or 0)
    cursor.execute("SELECT COUNT(*) AS count FROM signals")
    signal_count = int(cursor.fetchone()["count"] or 0)
    cursor.execute("SELECT COUNT(*) AS count FROM simulated_trades")
    simulated_trade_count = int(cursor.fetchone()["count"] or 0)
    conn.close()

    return {
        "portfolio": get_portfolio_summary(),
        "selection": get_provisional_category_selection(),
        "recent_signals": get_signal_outcome_view(limit=15),
        "signal_scores": get_signal_score_view(limit=10),
        "sports_scores": get_sports_signal_score_view(limit=10),
        "category_rows": get_category_diagnostic_view(limit=10),
        "sports_bucket_rows": get_sports_subcategory_diagnostic_view(limit=10),
        "sports_type_rows": get_sports_signal_type_summary(limit=10_000, sort_horizon="15m")[:10],
        "sports_timing_rows": get_sports_timing_bucket_summary(limit=10_000, sort_horizon="15m")[:10],
        "sports_trader_rows": get_ranked_sports_trader_view(limit=10, min_sample_size=5, sort_horizon="15m"),
        "trader_quality_rows": get_trader_signal_quality(limit=10, min_closed_trades=0),
        "signal_type_quality_rows": get_signal_type_quality(),
        "manual_trade_summary": get_manual_trade_summary(),
        "manual_trade_rows": get_manual_trades(limit=10),
        "trader_count": trader_count,
        "signal_count": signal_count,
        "simulated_trade_count": simulated_trade_count,
    }


def fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}%"


def fmt_markout(value: float | None) -> str:
    return "—" if value is None else f"{value:+.4f}"


def rows_for_signals(rows: list[dict]) -> list[dict]:
    return [
        {
            "Time": row["signal_timestamp"],
            "Trader": row.get("trader_name") or row["trader_address"][:12],
            "Signal": row["signal_type"],
            "Market": row.get("market_question") or row.get("event_title") or row["market_id"],
            "Category": row.get("category") or "UNKNOWN",
            "Timing": row.get("event_timing_bucket") or "UNKNOWN",
            "15m": fmt_markout(row.get("markout_15m")),
            "1h": fmt_markout(row.get("markout_1h")),
        }
        for row in rows
    ]


def rows_for_scores(rows: list[dict], score_key: str) -> list[dict]:
    return [
        {
            "Time": row["signal_timestamp"],
            "Trader": row.get("trader_name") or row["trader_address"][:12],
            "Signal": row["signal_type"],
            "Bucket": row.get("event_timing_bucket") or "—",
            "Score": row[score_key],
            "Band": row["score_status"],
            "Summary": row["score_summary"],
        }
        for row in rows
    ]


data = load_dashboard_data()
portfolio = data["portfolio"]
selection = data["selection"]

st.title("Polymarket Signal Engine")
st.caption("Signal tracker, category diagnostics, paper-trading analytics, and manual decision support.")

metric_cols = st.columns(6)
metric_cols[0].metric("Tracked Traders", data["trader_count"])
metric_cols[1].metric("Signals", data["signal_count"])
metric_cols[2].metric("Sim Trades", data["simulated_trade_count"])
metric_cols[3].metric("Open Positions", portfolio["open_positions"])
metric_cols[4].metric("Closed Trades", portfolio["closed_trades"])
metric_cols[5].metric("Paper PnL", f"${portfolio['total_pnl']:.2f}")

with st.container(border=True):
    st.subheader("Current Active Winner")
    winner_cols = st.columns(4)
    winner_cols[0].metric("Active Category", selection["top_category"], selection["category_status"])
    winner_cols[1].metric("Category Rank", selection["category_rank"])
    winner_cols[2].metric("Active Sports Wedge", selection["top_sports_bucket"])
    winner_cols[3].metric("Sports Wedge Rank", selection["sports_bucket_rank"])
    st.write(selection["summary"])

tab_overview, tab_signals, tab_categories, tab_sports, tab_manual = st.tabs(
    ["Overview", "Signals", "Categories", "Sports", "Manual Trades"]
)

with tab_overview:
    left, right = st.columns(2)
    with left:
        st.subheader("Portfolio Summary")
        st.write({
            "total_pnl": portfolio["total_pnl"],
            "open_positions": portfolio["open_positions"],
            "closed_trades": portfolio["closed_trades"],
            "wins": portfolio["wins"],
            "losses": portfolio["losses"],
            "win_rate": portfolio["win_rate"],
            "avg_pnl": portfolio["avg_pnl"],
        })
    with right:
        st.subheader("Signal Type Quality")
        st.dataframe(data["signal_type_quality_rows"], use_container_width=True, hide_index=True)

    st.subheader("Trader Quality")
    st.dataframe(data["trader_quality_rows"], use_container_width=True, hide_index=True)

with tab_signals:
    st.subheader("Recent Signals")
    st.dataframe(rows_for_signals(data["recent_signals"]), use_container_width=True, hide_index=True)
    st.subheader("Signal Scores")
    st.dataframe(rows_for_scores(data["signal_scores"], "total_score"), use_container_width=True, hide_index=True)

with tab_categories:
    st.subheader("Category Diagnostics")
    st.dataframe(data["category_rows"], use_container_width=True, hide_index=True)

with tab_sports:
    left, right = st.columns(2)
    with left:
        st.subheader("Sports Subcategory Diagnostics")
        st.dataframe(data["sports_bucket_rows"], use_container_width=True, hide_index=True)
    with right:
        st.subheader("Sports Signal Scores")
        st.dataframe(rows_for_scores(data["sports_scores"], "sports_score"), use_container_width=True, hide_index=True)

    left, mid, right = st.columns(3)
    with left:
        st.subheader("Sports Signal Types")
        st.dataframe(data["sports_type_rows"], use_container_width=True, hide_index=True)
    with mid:
        st.subheader("Sports Timing Buckets")
        st.dataframe(data["sports_timing_rows"], use_container_width=True, hide_index=True)
    with right:
        st.subheader("Sports Trader Ranking")
        st.dataframe(data["sports_trader_rows"], use_container_width=True, hide_index=True)

with tab_manual:
    st.subheader("Manual Trade Experiment")
    st.write(data["manual_trade_summary"])
    st.dataframe(data["manual_trade_rows"], use_container_width=True, hide_index=True)
