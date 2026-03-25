# main.py
# Entry point for the Polymarket Signal Engine.
#
# WHAT HAPPENS HERE:
# 1. Initialize the database (create tables if they don't exist)
# 2. Fetch the top traders from the leaderboard
# 3. Seed initial positions (reconcile from live API)
# 4. Enter the main poll loop:
#      a. For each tracked trader → fetch new trades → rebuild positions
#      b. Run signal detection (diff current state vs snapshot)
#      c. Process signals through the simulation engine
#      d. Save a PnL snapshot
#      e. Render the CLI dashboard
#      f. Sleep until next cycle
#
# HOW TO RUN:
#   python main.py
#
# STOP:
#   Ctrl+C  (handled gracefully)

import logging
import time
import sys

from config import POLL_INTERVAL_SECONDS
from db.database import init_db
from ingestion.leaderboard import refresh_leaderboard, get_tracked_traders
from ingestion.trader_data import ingest_trader, reconcile_positions
from metadata.markets import sync_recent_market_metadata
from signals.detector import (
    load_snapshot_from_db,
    run_detection_cycle,
    seed_snapshot_from_current_positions,
)
from simulation.paper_trading import process_signal, snapshot_pnl
from dashboard.cli import render_dashboard, console

# ─────────────────────────────────────────────
# Logging setup
# ─────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("pse.log"),
    ]
)
logger = logging.getLogger(__name__)


def startup():
    """
    One-time initialization before the poll loop begins.
    Safe to re-run — all operations are idempotent.
    """
    console.print("[bold cyan]⚡ Polymarket Signal Engine — Starting up...[/bold cyan]\n")

    # Step 1: Create DB tables
    logger.info("Initializing database...")
    init_db()

    # Step 2: Fetch top traders from leaderboard
    logger.info("Fetching leaderboard...")
    traders = refresh_leaderboard()

    if not traders:
        console.print("[bold red]ERROR: Could not fetch leaderboard. Check your connection.[/bold red]")
        console.print("[dim]The engine will retry on the next cycle.[/dim]\n")
        return

    addresses = get_tracked_traders()
    console.print(f"[green]Tracking {len(addresses)} traders.[/green]\n")

    # Step 3: Seed initial state via reconciliation
    # This ensures our snapshot matches reality before we start detecting signals
    logger.info("Seeding initial position state from API...")
    for trader in addresses:
        reconcile_positions(trader["address"])
        # Also run initial ingest so our raw_trades table is populated
        ingest_trader(trader["address"])

    tracked_addresses = [trader["address"] for trader in addresses]
    load_snapshot_from_db(tracked_addresses)
    seed_snapshot_from_current_positions(tracked_addresses)
    sync_recent_market_metadata(limit=200, force_refresh=False)

    console.print("[green]Startup complete. Entering poll loop...[/green]\n")


def poll_cycle():
    """
    One full poll cycle. Called every POLL_INTERVAL_SECONDS.

    Returns the number of new signals detected this cycle.
    """
    traders = get_tracked_traders()
    if not traders:
        logger.warning("No traders in DB. Will retry leaderboard next cycle.")
        return 0

    addresses = [t["address"] for t in traders]

    # ── Step 1: Ingest new trades for all tracked traders ──
    total_new_trades = 0
    for address in addresses:
        new = ingest_trader(address)
        total_new_trades += new

    logger.info("Ingested %d new trades across %d traders", total_new_trades, len(addresses))

    # ── Step 2: Detect signals from state changes ──
    signal_results = run_detection_cycle(addresses)

    # ── Step 3: Process each signal through paper trading ──
    for signal, signal_id in signal_results:
        process_signal(signal, signal_id)

    # ── Step 4: Snapshot PnL ──
    snapshot_pnl()

    return len(signal_results)


def main():
    """Main entry point."""
    try:
        startup()

        cycle = 0
        while True:
            cycle += 1
            logger.info("=== Poll Cycle #%d ===", cycle)

            try:
                new_signals = poll_cycle()
                if new_signals:
                    logger.info("Detected %d new signal(s) this cycle", new_signals)

            except Exception as e:
                # Don't crash the loop on a single cycle failure
                logger.error("Poll cycle #%d failed: %s", cycle, e, exc_info=True)

            # Refresh leaderboard every ~60 cycles (~30 min at 30s interval)
            if cycle % 60 == 0:
                logger.info("Refreshing leaderboard...")
                refresh_leaderboard()
                sync_recent_market_metadata(limit=200, force_refresh=True)
            else:
                sync_recent_market_metadata(limit=100, force_refresh=False)

            # Render dashboard
            render_dashboard()

            logger.info("Sleeping %ds until next cycle...", POLL_INTERVAL_SECONDS)
            time.sleep(POLL_INTERVAL_SECONDS)

    except KeyboardInterrupt:
        console.print("\n[bold yellow]Shutting down gracefully. Goodbye! 👋[/bold yellow]")
        sys.exit(0)


if __name__ == "__main__":
    main()
