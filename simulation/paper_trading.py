# simulation/paper_trading.py
# Paper trading simulation engine.
#
# WHAT THIS DOES:
# When a signal fires, this module decides whether to:
#   - ENTER a new simulated position (on NEW_POSITION)
#   - ADD to an existing position (on POSITION_INCREASE)
#   - REDUCE a position (on POSITION_DECREASE)
#   - EXIT a position (on POSITION_CLOSED)
#
# All trades use a fixed USD bet size (SIM_BET_SIZE_USDC from config).
# PnL is calculated when a position is closed.
#
# PnL FORMULA:
#   shares_bought = bet_size / entry_price
#   pnl = (exit_price - entry_price) * shares_bought
#
# In prediction markets, price is between 0 and 1.
# If you buy YES at $0.40 and it resolves to $1.00 (YES wins),
# your pnl = (1.00 - 0.40) * shares = 60% return.
# If NO wins, price goes to $0.00, pnl = -bet_size.

import logging
from datetime import datetime, timezone

from config import SIM_BET_SIZE_USDC
from db.database import get_connection

logger = logging.getLogger(__name__)


def process_signal(signal: dict, signal_id: int):
    """
    Processes a single signal and updates the simulated portfolio.
    This is called immediately after a signal is detected and stored.
    """
    signal_type    = signal["signal_type"]
    trader_address = signal["trader_address"]
    market_id      = signal["market_id"]
    outcome        = signal["outcome"]
    price          = signal["price"] or 0.0

    if signal_type == "NEW_POSITION":
        _open_position(signal_id, trader_address, market_id, outcome, price)

    elif signal_type == "POSITION_INCREASE":
        _add_to_position(signal_id, trader_address, market_id, outcome, price)

    elif signal_type == "POSITION_DECREASE":
        # Partial close — we note it but don't fully exit yet
        _partial_close(signal_id, trader_address, market_id, outcome, price, signal)

    elif signal_type == "POSITION_CLOSED":
        _close_position(signal_id, trader_address, market_id, outcome, price)


def _open_position(signal_id: int, trader_address: str, market_id: str, outcome: str, price: float):
    """Opens a new simulated position with the fixed bet size."""
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    cursor.execute("""
        INSERT INTO simulated_trades
            (signal_id, trader_address, market_id, action, outcome,
             size_usdc, entry_price, status, opened_at)
        VALUES (?, ?, ?, 'ENTER', ?, ?, ?, 'OPEN', ?)
    """, (signal_id, trader_address, market_id, outcome, SIM_BET_SIZE_USDC, price, now))

    conn.commit()
    conn.close()
    logger.info("[SIM] ENTER | %s | %s | @ $%.4f", market_id[:20], outcome, price)


def _add_to_position(signal_id: int, trader_address: str, market_id: str, outcome: str, price: float):
    """Adds another bet to an existing open position."""
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    cursor.execute("""
        INSERT INTO simulated_trades
            (signal_id, trader_address, market_id, action, outcome,
             size_usdc, entry_price, status, opened_at)
        VALUES (?, ?, ?, 'ADD', ?, ?, ?, 'OPEN', ?)
    """, (signal_id, trader_address, market_id, outcome, SIM_BET_SIZE_USDC, price, now))

    conn.commit()
    conn.close()
    logger.info("[SIM] ADD | %s | %s | @ $%.4f", market_id[:20], outcome, price)


def _partial_close(signal_id: int, trader_address: str, market_id: str,
                   outcome: str, price: float, signal: dict):
    """
    Logs a REDUCE event but doesn't close the position.
    We track the size change ratio for future PnL calculation.
    """
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    cursor.execute("""
        INSERT INTO simulated_trades
            (signal_id, trader_address, market_id, action, outcome,
             size_usdc, entry_price, status, opened_at)
        VALUES (?, ?, ?, 'REDUCE', ?, ?, ?, 'OPEN', ?)
    """, (signal_id, trader_address, market_id, outcome, SIM_BET_SIZE_USDC * 0.5, price, now))

    conn.commit()
    conn.close()
    logger.info("[SIM] REDUCE | %s | %s", market_id[:20], outcome)


def _close_position(signal_id: int, trader_address: str, market_id: str, outcome: str, exit_price: float):
    """
    Closes all open simulated positions for this (trader, market, outcome).
    Calculates PnL for each closed leg.
    """
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    # Find all open positions for this market/outcome
    cursor.execute("""
        SELECT id, size_usdc, entry_price, action
        FROM simulated_trades
        WHERE trader_address = ? AND market_id = ? AND outcome = ? AND status = 'OPEN'
    """, (trader_address, market_id, outcome))
    open_positions = cursor.fetchall()

    if not open_positions:
        logger.debug("[SIM] No open positions to close for %s", market_id[:20])
        conn.close()
        return

    total_pnl = 0.0
    for pos in open_positions:
        entry  = pos["entry_price"] or 0.0
        size   = pos["size_usdc"]
        pnl    = 0.0

        if entry > 0:
            # shares = how many tokens we "bought" with our fixed bet
            shares = size / entry
            # PnL = (exit - entry) × shares
            pnl = (exit_price - entry) * shares

        cursor.execute("""
            UPDATE simulated_trades
            SET status     = 'CLOSED',
                exit_price = ?,
                pnl        = ?,
                closed_at  = ?
            WHERE id = ?
        """, (exit_price, round(pnl, 4), now, pos["id"]))

        total_pnl += pnl

    conn.commit()
    conn.close()

    direction = "PROFIT" if total_pnl >= 0 else "LOSS"
    logger.info("[SIM] EXIT | %s | %s | PnL: $%.4f (%s)",
                market_id[:20], outcome, total_pnl, direction)


def get_portfolio_summary() -> dict:
    """
    Returns a summary of the current simulated portfolio performance.
    This is what the CLI dashboard displays.
    """
    conn = get_connection()
    cursor = conn.cursor()

    # Closed trade stats
    cursor.execute("""
        SELECT
            COUNT(*)                            as total_closed,
            COALESCE(SUM(pnl), 0)               as total_pnl,
            COUNT(CASE WHEN pnl > 0 THEN 1 END) as wins,
            COUNT(CASE WHEN pnl <= 0 THEN 1 END) as losses,
            COALESCE(AVG(pnl), 0)               as avg_pnl
        FROM simulated_trades
        WHERE status = 'CLOSED'
    """)
    closed = cursor.fetchone()

    # Open positions count
    cursor.execute("SELECT COUNT(*) as open FROM simulated_trades WHERE status = 'OPEN'")
    open_row = cursor.fetchone()

    conn.close()

    total_closed = closed["total_closed"] or 0
    wins         = closed["wins"] or 0
    win_rate     = (wins / total_closed * 100) if total_closed > 0 else 0.0

    return {
        "total_pnl":      round(closed["total_pnl"] or 0, 4),
        "open_positions": open_row["open"] or 0,
        "closed_trades":  total_closed,
        "wins":           wins,
        "losses":         closed["losses"] or 0,
        "win_rate":       round(win_rate, 1),
        "avg_pnl":        round(closed["avg_pnl"] or 0, 4),
    }


def snapshot_pnl():
    """
    Saves a PnL history snapshot. Call this at the end of each poll cycle.
    Useful for tracking performance over time and generating charts later.
    """
    summary = get_portfolio_summary()
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO pnl_history
            (total_pnl, open_positions, closed_positions, wins, losses,
             win_rate, snapshot_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        summary["total_pnl"],
        summary["open_positions"],
        summary["closed_trades"],
        summary["wins"],
        summary["losses"],
        summary["win_rate"],
        datetime.now(timezone.utc).isoformat(),
    ))

    conn.commit()
    conn.close()
