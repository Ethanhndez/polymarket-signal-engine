# dashboard/cli.py
# CLI dashboard using the `rich` library for clean terminal output.
#
# `rich` gives us colored tables, panels, and live-updating layouts
# without needing a web framework. Perfect for MVP.
#
# Install: pip install rich  (included in requirements.txt)

import logging
from datetime import datetime, timezone

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.columns import Columns
from rich.text import Text

from analytics.signal_outcome_summary import (
    get_signal_type_markout_summary,
    get_trader_markout_summary,
)
from analytics.markout_coverage import (
    get_markout_coverage_by_signal_type,
    get_markout_coverage_summary,
)
from analytics.category_selection import get_provisional_category_selection
from analytics.category_diagnostics import get_category_diagnostic_view
from analytics.signal_outcomes import get_signal_outcome_view
from analytics.sports_signal_summary import (
    get_ranked_sports_trader_view,
    get_sports_signal_type_summary,
    get_sports_timing_bucket_summary,
)
from analytics.sports_subcategory_diagnostics import get_sports_subcategory_diagnostic_view
from analytics.sports_signal_score import get_sports_signal_score_view
from analytics.signal_score import get_signal_score_view
from analytics.signal_quality import get_signal_type_quality, get_top_bottom_traders
from analytics.trader_diagnostics import get_trader_diagnostic_view
from analytics.trader_ranking import get_ranked_trader_view
from db.database import get_connection
from metadata.markets import format_market_label
from simulation.paper_trading import get_portfolio_summary

console = Console()
logger = logging.getLogger(__name__)


def render_header():
    """Prints the dashboard title bar."""
    console.rule("[bold cyan]⚡ Polymarket Signal Engine[/bold cyan]")
    console.print(f"[dim]Last refresh: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}[/dim]\n")


def render_tracked_traders():
    """Displays the traders we're currently monitoring."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT address, name, pnl, volume, markets_traded FROM traders ORDER BY pnl DESC")
    traders = cursor.fetchall()
    conn.close()

    table = Table(title="Tracked Traders", show_header=True, header_style="bold magenta")
    table.add_column("Address",        style="cyan",  no_wrap=True)
    table.add_column("Name",           style="white")
    table.add_column("PnL (USD)",      style="green", justify="right")
    table.add_column("Volume",         justify="right")
    table.add_column("Markets",        justify="right")

    for t in traders:
        pnl_str = f"${t['pnl']:,.2f}" if t['pnl'] else "N/A"
        vol_str = f"${t['volume']:,.0f}" if t['volume'] else "N/A"
        table.add_row(
            t["address"][:12] + "...",
            t["name"] or "—",
            pnl_str,
            vol_str,
            str(t["markets_traded"] or 0),
        )

    console.print(table)


def render_recent_signals(limit: int = 10):
    """Shows the most recent signals detected."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT signals.trader_address, signals.signal_type,
               COALESCE(market_metadata.question, signals.market_question) AS question,
               market_metadata.category,
               market_metadata.subcategory,
               market_metadata.event_title,
               market_metadata.end_date,
               signals.market_id,
               signals.outcome,
               signals.prev_size,
               signals.new_size,
               signals.price,
               signals.detected_at
        FROM signals
        LEFT JOIN market_metadata
          ON market_metadata.market_id = signals.market_id
        ORDER BY detected_at DESC
        LIMIT ?
    """, (limit,))
    signals = cursor.fetchall()
    conn.close()

    if not signals:
        console.print("[dim]No signals detected yet.[/dim]\n")
        return

    table = Table(title=f"Recent Signals (last {limit})", show_header=True, header_style="bold yellow")
    table.add_column("Time",     style="dim",    no_wrap=True)
    table.add_column("Trader",   style="cyan")
    table.add_column("Signal",   style="bold")
    table.add_column("Market",   max_width=40)
    table.add_column("Outcome",  justify="center")
    table.add_column("Size",     justify="right")
    table.add_column("@ Price",  justify="right")

    SIGNAL_COLORS = {
        "NEW_POSITION":      "green",
        "POSITION_INCREASE": "bright_green",
        "POSITION_DECREASE": "yellow",
        "POSITION_CLOSED":   "red",
    }

    for sig in signals:
        color = SIGNAL_COLORS.get(sig["signal_type"], "white")
        size_change = f"{sig['prev_size']:.1f} → {sig['new_size']:.1f}"
        price_str   = f"${sig['price']:.4f}" if sig["price"] else "—"

        # Parse timestamp for display
        try:
            ts = datetime.fromisoformat(sig["detected_at"]).strftime("%H:%M:%S")
        except Exception:
            ts = str(sig["detected_at"])[:8]

        table.add_row(
            ts,
            sig["trader_address"][:10] + "...",
            Text(sig["signal_type"], style=color),
            format_market_label(sig),
            sig["outcome"] or "—",
            size_change,
            price_str,
        )

    console.print(table)


def render_portfolio():
    """Shows the simulated portfolio performance summary."""
    summary = get_portfolio_summary()

    pnl_color  = "green" if summary["total_pnl"] >= 0 else "red"
    pnl_sign   = "+" if summary["total_pnl"] >= 0 else ""

    lines = [
        f"[bold]Total PnL:[/bold]       [{pnl_color}]{pnl_sign}${summary['total_pnl']:.4f}[/{pnl_color}]",
        f"[bold]Open Positions:[/bold]  {summary['open_positions']}",
        f"[bold]Closed Trades:[/bold]   {summary['closed_trades']}",
        f"[bold]Win / Loss:[/bold]      {summary['wins']} / {summary['losses']}",
        f"[bold]Win Rate:[/bold]        {summary['win_rate']}%",
        f"[bold]Avg PnL/Trade:[/bold]   ${summary['avg_pnl']:.4f}",
    ]

    console.print(Panel(
        "\n".join(lines),
        title="[bold]Simulated Portfolio[/bold]",
        border_style="blue",
        expand=False,
    ))


def _format_hold_time(seconds: float) -> str:
    """Formats average hold time in a compact human-readable form."""
    if not seconds or seconds <= 0:
        return "—"

    hours = seconds / 3600
    if hours < 24:
        return f"{hours:.1f}h"

    return f"{hours / 24:.1f}d"


def render_signal_quality():
    """Displays compact forward-performance metrics by trader and signal type."""
    trader_quality = get_top_bottom_traders(limit=3, min_closed_trades=1)
    signal_type_quality = get_signal_type_quality()

    trader_table = Table(title="Trader Quality", show_header=True, header_style="bold cyan")
    trader_table.add_column("Trader", style="cyan", no_wrap=True)
    trader_table.add_column("Closed", justify="right")
    trader_table.add_column("Win%", justify="right")
    trader_table.add_column("Avg PnL", justify="right")
    trader_table.add_column("Total PnL", justify="right")
    trader_table.add_column("Open", justify="right")

    displayed_any_trader = False
    for row in trader_quality["top"]:
        displayed_any_trader = True
        trader_table.add_row(
            row["trader_address"][:10] + "...",
            str(row["closed_trades"]),
            f"{row['win_rate']:.1f}%",
            f"${row['avg_pnl_per_closed_trade']:.2f}",
            f"${row['total_pnl']:.2f}",
            str(row["open_trades"]),
        )

    if not displayed_any_trader:
        trader_table.add_row("—", "0", "0.0%", "$0.00", "$0.00", "0")

    type_table = Table(title="Signal Type Quality", show_header=True, header_style="bold green")
    type_table.add_column("Type", style="white")
    type_table.add_column("Closed", justify="right")
    type_table.add_column("Win%", justify="right")
    type_table.add_column("Avg PnL", justify="right")
    type_table.add_column("Hold", justify="right")

    if signal_type_quality:
        for row in signal_type_quality:
            type_table.add_row(
                row["signal_type"],
                str(row["closed_trades"]),
                f"{row['win_rate']:.1f}%",
                f"${row['avg_pnl']:.2f}",
                _format_hold_time(row["avg_hold_seconds"]),
            )
    else:
        type_table.add_row("—", "0", "0.0%", "$0.00", "—")

    console.print(Columns([trader_table, type_table], expand=True))


def render_signal_outcomes(limit: int = 5):
    """Displays recent fixed-horizon signal markouts."""
    outcome_rows = get_signal_outcome_view(limit=limit)

    table = Table(title="Signal Outcomes", show_header=True, header_style="bold cyan")
    table.add_column("Time", style="dim", no_wrap=True)
    table.add_column("Trader", style="cyan", no_wrap=True)
    table.add_column("Signal", style="white")
    table.add_column("Market", max_width=32)
    table.add_column("Entry", justify="right")
    table.add_column("15m", justify="right")
    table.add_column("1h", justify="right")
    table.add_column("6h", justify="right")

    if not outcome_rows:
        table.add_row("—", "—", "—", "—", "—", "—", "—", "—")
        console.print(table)
        return

    for row in outcome_rows:
        try:
            ts = datetime.fromisoformat(row["signal_timestamp"]).strftime("%H:%M:%S")
        except Exception:
            ts = str(row["signal_timestamp"])[:8]

        table.add_row(
            ts,
            ((row["trader_name"] or row["trader_address"])[:12]),
            row["signal_type"],
            (row["market_question"] or row["market_id"] or "—")[:32],
            _format_outcome_price(row["entry_price"]),
            _format_markout(row["markout_15m"]),
            _format_markout(row["markout_1h"]),
            _format_markout(row["markout_6h"]),
        )

    console.print(table)
    console.print("[dim]Markouts use the first later raw trade for the same market and outcome at or after each horizon. Blank values mean no stored later trade yet.[/dim]")


def render_markout_summaries(limit: int = 5):
    """Displays grouped markout summaries by signal type and trader."""
    signal_type_rows = get_signal_type_markout_summary(limit=10000)[:limit]
    trader_rows = get_trader_markout_summary(limit=10000)[:limit]

    type_table = Table(title="Signal Type Markouts", show_header=True, header_style="bold green")
    type_table.add_column("Type", style="white")
    type_table.add_column("15m N", justify="right")
    type_table.add_column("15m Avg", justify="right")
    type_table.add_column("1h N", justify="right")
    type_table.add_column("1h Avg", justify="right")
    type_table.add_column("1h Hit", justify="right")
    type_table.add_column("6h N", justify="right")
    type_table.add_column("6h Avg", justify="right")

    if signal_type_rows:
        for row in signal_type_rows:
            type_table.add_row(
                row["signal_type"],
                str(row["15m_count"]),
                _format_markout(row["15m_avg_markout"]),
                str(row["1h_count"]),
                _format_markout(row["1h_avg_markout"]),
                _format_pct(row["1h_hit_rate"]),
                str(row["6h_count"]),
                _format_markout(row["6h_avg_markout"]),
            )
    else:
        type_table.add_row("—", "0", "—", "0", "—", "—", "0", "—")

    trader_table = Table(title="Trader Markouts", show_header=True, header_style="bold cyan")
    trader_table.add_column("Trader", style="cyan", no_wrap=True)
    trader_table.add_column("1h N", justify="right")
    trader_table.add_column("1h Avg", justify="right")
    trader_table.add_column("1h Hit", justify="right")
    trader_table.add_column("6h N", justify="right")
    trader_table.add_column("6h Avg", justify="right")
    trader_table.add_column("Sample", justify="center")

    if trader_rows:
        for row in trader_rows:
            trader_table.add_row(
                (row["trader_name"] or row["trader_address"])[:14],
                str(row["1h_count"]),
                _format_markout(row["1h_avg_markout"]),
                _format_pct(row["1h_hit_rate"]),
                str(row["6h_count"]),
                _format_markout(row["6h_avg_markout"]),
                row["sample_flag"],
            )
    else:
        trader_table.add_row("—", "0", "—", "—", "0", "—", "LOW")

    console.print(Columns([type_table, trader_table], expand=True))
    console.print(_build_markout_coverage_note(signal_type_rows, trader_rows))


def render_markout_coverage(limit: int = 5):
    """Displays compact markout coverage diagnostics for recent signal outcomes."""
    overall = get_markout_coverage_summary(limit=10000)
    signal_type_rows = get_markout_coverage_by_signal_type(limit=10000)[:limit]

    overall_table = Table(title="Markout Coverage", show_header=True, header_style="bold blue")
    overall_table.add_column("Signals", justify="right")
    overall_table.add_column("Entry", justify="right")
    overall_table.add_column("15m", justify="right")
    overall_table.add_column("1h", justify="right")
    overall_table.add_column("6h", justify="right")
    overall_table.add_row(
        str(overall.get("total_signals") or 0),
        _format_pct(overall.get("entry_price_pct")),
        _format_pct(overall.get("coverage_15m_pct")),
        _format_pct(overall.get("coverage_1h_pct")),
        _format_pct(overall.get("coverage_6h_pct")),
    )

    type_table = Table(title="Lowest Coverage Signal Types", show_header=True, header_style="bold yellow")
    type_table.add_column("Type", style="white")
    type_table.add_column("Signals", justify="right")
    type_table.add_column("15m", justify="right")
    type_table.add_column("1h", justify="right")
    type_table.add_column("6h", justify="right")

    if signal_type_rows:
        for row in signal_type_rows:
            type_table.add_row(
                row["signal_type"],
                str(row["total_signals"]),
                _format_pct(row.get("coverage_15m_pct")),
                _format_pct(row.get("coverage_1h_pct")),
                _format_pct(row.get("coverage_6h_pct")),
            )
    else:
        type_table.add_row("—", "0", "—", "—", "—")

    console.print(Columns([overall_table, type_table], expand=True))
    console.print("[dim]Low 1h/6h coverage means grouped markout summaries are still early/unstable.[/dim]")


def render_category_diagnostics(limit: int = 6):
    """Displays cross-category signal quality diagnostics."""
    category_rows = get_category_diagnostic_view(limit=limit, sort_horizon="15m")

    table = Table(title="Category Diagnostics", show_header=True, header_style="bold blue")
    table.add_column("Category", style="cyan")
    table.add_column("Rank", justify="right")
    table.add_column("Status", justify="center")
    table.add_column("Signals", justify="right")
    table.add_column("Traders", justify="right")
    table.add_column("Top Signal", style="white")
    table.add_column("15m Cov", justify="right")
    table.add_column("15m Avg", justify="right")
    table.add_column("1h Cov", justify="right")
    table.add_column("Avg Hrs", justify="right")

    if category_rows:
        for index, row in enumerate(category_rows, start=1):
            table.add_row(
                row["category"],
                str(row["selection_score"]),
                row["selection_status"],
                str(row["signal_count"]),
                str(row["trader_count"]),
                row["top_signal_type"],
                _format_pct(row["15m_coverage_pct"]),
                _format_markout(row["15m_avg_markout"]),
                _format_pct(row["1h_coverage_pct"]),
                _format_hours(row["avg_hours_to_event_end"]),
            )
    else:
        table.add_row("—", "0", "THIN", "0", "0", "—", "—", "—", "—", "—")

    console.print(table)
    console.print("[dim]Rank combines signal density, trader breadth, short-horizon coverage, and event-timing interpretability to help pick a first category.[/dim]")


def render_provisional_category_selection():
    """Displays the current active category and sports wedge choice."""
    selection = get_provisional_category_selection()
    lines = [
        f"[bold]Active Category:[/bold] {selection['top_category']} ({selection['category_status']}, rank {selection['category_rank']})",
        f"[bold]Signals / Traders:[/bold] {selection['category_signals']} / {selection['category_traders']}",
        f"[bold]15m Coverage:[/bold] {_format_pct(selection['category_15m_coverage_pct'])}",
        f"[bold]Active Sports Wedge:[/bold] {selection['top_sports_bucket']} (rank {selection['sports_bucket_rank']})",
        f"[bold]Sports Signals / Traders:[/bold] {selection['sports_bucket_signals']} / {selection['sports_bucket_traders']}",
    ]
    console.print(Panel(
        "\n".join(lines),
        title="[bold]Current Active Winner[/bold]",
        border_style="green",
        expand=False,
    ))
    console.print(f"[dim]{selection['summary']}[/dim]")


def render_sports_subcategory_diagnostics(limit: int = 6):
    """Displays internal diagnostics for sports market subtypes."""
    rows = get_sports_subcategory_diagnostic_view(limit=limit, sort_horizon="15m")

    table = Table(title="Sports Subcategory Diagnostics", show_header=True, header_style="bold magenta")
    table.add_column("Bucket", style="magenta")
    table.add_column("Rank", justify="right")
    table.add_column("Signals", justify="right")
    table.add_column("Traders", justify="right")
    table.add_column("15m Cov", justify="right")
    table.add_column("15m Avg", justify="right")
    table.add_column("1h Cov", justify="right")
    table.add_column("Avg Hrs", justify="right")

    if rows:
        for row in rows:
            table.add_row(
                row["sports_bucket"],
                str(row["selection_score"]),
                str(row["signal_count"]),
                str(row["trader_count"]),
                _format_pct(row["15m_coverage_pct"]),
                _format_markout(row["15m_avg_markout"]),
                _format_pct(row["1h_coverage_pct"]),
                _format_hours(row["avg_hours_to_event_end"]),
            )
    else:
        table.add_row("—", "0", "0", "0", "—", "—", "—", "—")

    console.print(table)
    console.print("[dim]Use this view to split Sports into more actionable subtypes before specializing too deeply.[/dim]")


def render_signal_scores(limit: int = 5):
    """Displays recent signals with transparent priority scores."""
    score_rows = get_signal_score_view(limit=limit)

    table = Table(title="Signal Scores", show_header=True, header_style="bold magenta")
    table.add_column("Time", style="dim", no_wrap=True)
    table.add_column("Trader", style="cyan", no_wrap=True)
    table.add_column("Signal", style="white")
    table.add_column("Score", justify="right")
    table.add_column("Band", justify="center")
    table.add_column("Summary", max_width=56)

    if not score_rows:
        table.add_row("—", "—", "—", "0", "LOW", "No scored signals yet.")
        console.print(table)
        return

    for row in score_rows:
        try:
            ts = datetime.fromisoformat(row["signal_timestamp"]).strftime("%H:%M:%S")
        except Exception:
            ts = str(row["signal_timestamp"])[:8]

        band = row["score_status"]
        band_style = "green" if band == "HIGH" else "yellow" if band == "MEDIUM" else "red"
        table.add_row(
            ts,
            (row["trader_name"] or row["trader_address"])[:12],
            row["signal_type"],
            str(row["total_score"]),
            f"[{band_style}]{band}[/{band_style}]",
            row["score_summary"],
        )

    console.print(table)
    console.print("[dim]Scores are bounded to 100 and combine trader stats, signal-type markouts, sample size, and markout coverage.[/dim]")


def render_sports_signal_summary(limit: int = 5):
    """Displays sports-only markout summaries by signal type and event timing."""
    type_rows = get_sports_signal_type_summary(limit=10000, sort_horizon="15m")[:limit]
    timing_rows = get_sports_timing_bucket_summary(limit=10000, sort_horizon="15m")[:limit]
    trader_rows = get_ranked_sports_trader_view(limit=limit, min_sample_size=5, sort_horizon="15m")

    type_table = Table(title="Sports Signal Types", show_header=True, header_style="bold green")
    type_table.add_column("Type", style="white")
    type_table.add_column("Signals", justify="right")
    type_table.add_column("15m N", justify="right")
    type_table.add_column("15m Avg", justify="right")
    type_table.add_column("15m Hit", justify="right")
    type_table.add_column("Avg Hrs", justify="right")

    if type_rows:
        for row in type_rows:
            type_table.add_row(
                row["signal_type"],
                str(row["signal_count"]),
                str(row["15m_count"]),
                _format_markout(row["15m_avg_markout"]),
                _format_pct(row["15m_hit_rate"]),
                _format_hours(row["avg_hours_to_event_end"]),
            )
    else:
        type_table.add_row("—", "0", "0", "—", "—", "—")

    timing_table = Table(title="Sports Timing Buckets", show_header=True, header_style="bold cyan")
    timing_table.add_column("Bucket", style="cyan")
    timing_table.add_column("Signals", justify="right")
    timing_table.add_column("15m N", justify="right")
    timing_table.add_column("15m Avg", justify="right")
    timing_table.add_column("15m Hit", justify="right")
    timing_table.add_column("Avg Hrs", justify="right")

    if timing_rows:
        for row in timing_rows:
            timing_table.add_row(
                row["event_timing_bucket"],
                str(row["signal_count"]),
                str(row["15m_count"]),
                _format_markout(row["15m_avg_markout"]),
                _format_pct(row["15m_hit_rate"]),
                _format_hours(row["avg_hours_to_event_end"]),
            )
    else:
        timing_table.add_row("—", "0", "0", "—", "—", "—")

    trader_table = Table(title="Sports Trader Ranking", show_header=True, header_style="bold magenta")
    trader_table.add_column("Trader", style="magenta")
    trader_table.add_column("Signals", justify="right")
    trader_table.add_column("15m N", justify="right")
    trader_table.add_column("15m Avg", justify="right")
    trader_table.add_column("15m Hit", justify="right")
    trader_table.add_column("Sample", justify="center")

    if trader_rows:
        for row in trader_rows:
            trader_table.add_row(
                (row.get("label") or row["trader_address"])[:16],
                str(row["signal_count"]),
                str(row["15m_count"]),
                _format_markout(row["15m_avg_markout"]),
                _format_pct(row["15m_hit_rate"]),
                row["sample_flag"],
            )
    else:
        trader_table.add_row("—", "0", "0", "—", "—", "LOW")

    console.print(Columns([type_table, timing_table, trader_table], expand=True))
    console.print("[dim]Sports-only summaries are sorted by 15m markout and grouped by signal semantics, time-to-event bucket, and trader.[/dim]")


def render_sports_signal_scores(limit: int = 5):
    """Displays sports-only pre-event signal scores."""
    score_rows = get_sports_signal_score_view(limit=limit)

    table = Table(title="Sports Signal Scores", show_header=True, header_style="bold yellow")
    table.add_column("Time", style="dim", no_wrap=True)
    table.add_column("Trader", style="cyan", no_wrap=True)
    table.add_column("Signal", style="white")
    table.add_column("Bucket", justify="center")
    table.add_column("Score", justify="right")
    table.add_column("Band", justify="center")
    table.add_column("Summary", max_width=52)

    if not score_rows:
        table.add_row("—", "—", "—", "—", "0", "LOW", "No pre-event sports signals yet.")
        console.print(table)
        return

    for row in score_rows:
        try:
            ts = datetime.fromisoformat(row["signal_timestamp"]).strftime("%H:%M:%S")
        except Exception:
            ts = str(row["signal_timestamp"])[:8]

        band = row["score_status"]
        band_style = "green" if band == "HIGH" else "yellow" if band == "MEDIUM" else "red"
        table.add_row(
            ts,
            (row["trader_name"] or row["trader_address"])[:12],
            row["signal_type"],
            row["event_timing_bucket"] or "—",
            str(row["sports_score"]),
            f"[{band_style}]{band}[/{band_style}]",
            row["score_summary"],
        )

    console.print(table)
    console.print("[dim]Sports scores use sports-only trader, signal-type, and timing analytics, excluding live/closed rows.[/dim]")


def render_trader_ranking_view():
    """Displays external leaderboard context against internal forward performance."""
    ranked_traders = get_ranked_trader_view(
        rank_by="realized_total_pnl",
        limit=5,
        min_sample_size=3,
    )

    table = Table(title="Trader Ranking View", show_header=True, header_style="bold magenta")
    table.add_column("Sys", justify="right")
    table.add_column("Ext", justify="right")
    table.add_column("Trader", style="cyan", no_wrap=True)
    table.add_column("Ext PnL", justify="right")
    table.add_column("Signals", justify="right")
    table.add_column("Closed", justify="right")
    table.add_column("Win%", justify="right")
    table.add_column("Sys PnL", justify="right")
    table.add_column("Avg", justify="right")
    table.add_column("Hold", justify="right")
    table.add_column("Sample", justify="center")

    if not ranked_traders:
        table.add_row("—", "—", "—", "$0.00", "0", "0", "0.0%", "$0.00", "$0.00", "—", "LOW")
        console.print(table)
        return

    for row in ranked_traders:
        table.add_row(
            str(row["system_rank"]),
            str(row["external_rank"]),
            (row["name"] or row["trader_address"])[:14],
            f"${row['external_pnl']:.0f}",
            str(row["total_signals"]),
            str(row["closed_simulated_trades"]),
            f"{row['system_win_rate']:.1f}%",
            f"${row['system_total_pnl']:.2f}",
            f"${row['system_avg_pnl']:.2f}",
            _format_hold_time(row["avg_hold_seconds"]),
            row["sample_flag"],
        )

    console.print(table)
    console.print("[dim]Sys = internal forward-performance rank. Ext = external leaderboard rank by tracked trader PnL.[/dim]")


def render_trader_diagnostics_view():
    """Displays top external-vs-internal mismatch cases."""
    diagnostics = get_trader_diagnostic_view(limit=5, min_sample_size=3)

    table = Table(title="Trader Diagnostics", show_header=True, header_style="bold yellow")
    table.add_column("Label", style="bold")
    table.add_column("Trader", style="cyan", no_wrap=True)
    table.add_column("Ext", justify="right")
    table.add_column("Int", justify="right")
    table.add_column("Delta", justify="right")
    table.add_column("Closed", justify="right")
    table.add_column("Win%", justify="right")
    table.add_column("Sys PnL", justify="right")
    table.add_column("Sample", justify="center")

    if not diagnostics:
        table.add_row("—", "—", "—", "—", "0", "0", "0.0%", "$0.00", "LOW")
        console.print(table)
        return

    for row in diagnostics:
        table.add_row(
            row["diagnostic_label"],
            (row["name"] or row["address"])[:14],
            str(row["external_rank"]),
            str(row["internal_rank_by_realized_pnl"]),
            f"{row['rank_delta']:+d}",
            str(row["closed_simulated_trades"]),
            f"{row['system_win_rate']:.1f}%",
            f"${row['system_realized_total_pnl']:.2f}",
            row["sample_flag"],
        )

    console.print(table)
    console.print("[dim]Delta = external rank minus internal realized-PnL rank. Large moves with LOW sample are informational only.[/dim]")


def render_dashboard():
    """
    Full dashboard render. Called at the end of each poll cycle.
    Clears the screen and reprints everything fresh.
    """
    console.clear()
    render_header()
    render_tracked_traders()
    console.print()
    render_recent_signals()
    console.print()
    render_signal_outcomes()
    console.print()
    render_markout_summaries()
    console.print()
    render_markout_coverage()
    console.print()
    render_category_diagnostics()
    console.print()
    render_provisional_category_selection()
    console.print()
    render_sports_subcategory_diagnostics()
    console.print()
    render_sports_signal_summary()
    console.print()
    render_sports_signal_scores()
    console.print()
    render_signal_scores()
    console.print()
    render_portfolio()
    console.print()
    render_signal_quality()
    console.print()
    render_trader_ranking_view()
    console.print()
    render_trader_diagnostics_view()
    console.print()


def _format_outcome_price(value: float | None) -> str:
    if value is None:
        return "—"
    return f"${value:.4f}"


def _format_markout(value: float | None) -> str:
    if value is None:
        return "—"

    color = "green" if value > 0 else "red" if value < 0 else "white"
    sign = "+" if value > 0 else ""
    return f"[{color}]{sign}{value:.4f}[/{color}]"


def _format_pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}%"


def _format_hours(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}h"


def _build_markout_coverage_note(signal_type_rows: list[dict], trader_rows: list[dict]) -> str:
    visible_rows = signal_type_rows + trader_rows
    if not visible_rows:
        return "[dim]Forward markout coverage is still building. Blank values mean no later trade is stored for that horizon yet.[/dim]"

    one_hour_missing = sum(1 for row in visible_rows if not row.get("1h_count"))
    six_hour_missing = sum(1 for row in visible_rows if not row.get("6h_count"))
    total_rows = len(visible_rows)

    if one_hour_missing * 2 >= total_rows or six_hour_missing * 2 >= total_rows:
        return (
            "[yellow]Sparse coverage:[/yellow] "
            f"{one_hour_missing}/{total_rows} visible rows have no 1h markout sample and "
            f"{six_hour_missing}/{total_rows} have no 6h sample. "
            "[dim]Blank values mean no later trade is stored for that horizon yet.[/dim]"
        )

    return "[dim]Forward markout coverage is still limited. Blank values mean no later trade is stored for that horizon yet.[/dim]"
