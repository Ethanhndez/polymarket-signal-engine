# db/database.py
# Handles SQLite database initialization and schema creation.
#
# WHY SQLITE?
# For an MVP that runs locally, SQLite is perfect — it's a single file,
# requires no server setup, and Python has built-in support via the
# `sqlite3` module. No install needed.
#
# SCHEMA DESIGN PHILOSOPHY:
# We separate raw trade data from inferred state. This means:
#   1. raw_trades = exactly what the API returned (source of truth)
#   2. inferred_positions = what we've calculated from those trades
#   3. signals = events we detected when inferred state changed
#   4. simulated_trades = our paper-trading responses to those signals

import sqlite3
import logging
from config import DB_PATH

logger = logging.getLogger(__name__)


def get_connection() -> sqlite3.Connection:
    """
    Opens and returns a SQLite connection.
    row_factory = sqlite3.Row makes rows behave like dicts,
    so you can do row["trader_address"] instead of row[0].
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrent read performance
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """
    Creates all tables if they don't already exist.
    Safe to call on every startup — IF NOT EXISTS prevents duplication.
    """
    conn = get_connection()
    cursor = conn.cursor()

    # ── traders ───────────────────────────────────────────────────────────
    # The traders we're actively monitoring. Populated from the leaderboard.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS traders (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            address       TEXT UNIQUE NOT NULL,
            name          TEXT,
            pnl           REAL,
            volume        REAL,
            markets_traded INTEGER,
            added_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_updated  TIMESTAMP
        )
    """)

    # ── raw_trades ────────────────────────────────────────────────────────
    # Every trade event fetched from the /activity endpoint.
    # trade_id UNIQUE prevents us from inserting the same trade twice,
    # which is critical when we poll the same window repeatedly.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS raw_trades (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            trader_address  TEXT NOT NULL,
            trade_id        TEXT UNIQUE,
            market_id       TEXT NOT NULL,
            market_question TEXT,
            outcome         TEXT,
            side            TEXT,
            size            REAL,
            price           REAL,
            usd_amount      REAL,
            timestamp       TIMESTAMP NOT NULL,
            raw_json        TEXT,
            fetched_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── inferred_positions ────────────────────────────────────────────────
    # Reconstructed position state, computed by replaying raw_trades.
    # One row per (trader, market, outcome) combination.
    # UNIQUE constraint lets us use INSERT OR REPLACE to update in-place.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS inferred_positions (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            trader_address   TEXT NOT NULL,
            market_id        TEXT NOT NULL,
            outcome          TEXT NOT NULL,
            net_size         REAL DEFAULT 0,
            avg_entry_price  REAL,
            total_cost_basis REAL DEFAULT 0,
            last_trade_at    TIMESTAMP,
            last_updated     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(trader_address, market_id, outcome)
        )
    """)

    # ── trader_sync_state ────────────────────────────────────────────────
    # Per-trader high-water mark for incremental trade processing.
    # last_processed_raw_trade_id tracks the newest raw_trades row that has
    # already been applied to inferred_positions for this trader.
    # last_processed_trade_at lets us detect late-arriving older trades and
    # fall back to a deterministic full rebuild when needed.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trader_sync_state (
            id                          INTEGER PRIMARY KEY AUTOINCREMENT,
            trader_address              TEXT UNIQUE NOT NULL,
            last_processed_raw_trade_id INTEGER DEFAULT 0,
            last_processed_trade_at     TIMESTAMP,
            last_synced_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── market_metadata ──────────────────────────────────────────────────
    # Cached Gamma metadata keyed by conditionId / market_id.
    # This is a read-path enrichment layer only: it improves signal/dashboard
    # readability without affecting trade ingestion or position reconstruction.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS market_metadata (
            market_id            TEXT PRIMARY KEY,
            question             TEXT,
            category             TEXT,
            subcategory          TEXT,
            event_title          TEXT,
            end_date             TIMESTAMP,
            resolution_date      TIMESTAMP,
            slug                 TEXT,
            fetch_status         TEXT DEFAULT 'pending',
            last_refreshed_at    TIMESTAMP,
            last_attempted_at    TIMESTAMP
        )
    """)

    # ── signals ───────────────────────────────────────────────────────────
    # A signal is generated whenever inferred_positions changes state.
    # signal_type is one of: NEW_POSITION, POSITION_INCREASE,
    #                         POSITION_DECREASE, POSITION_CLOSED
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS signals (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            trader_address  TEXT NOT NULL,
            market_id       TEXT NOT NULL,
            market_question TEXT,
            signal_type     TEXT NOT NULL,
            outcome         TEXT,
            prev_size       REAL DEFAULT 0,
            new_size        REAL DEFAULT 0,
            price           REAL,
            confidence      REAL DEFAULT 1.0,
            detected_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ── position_snapshots ────────────────────────────────────────────────
    # Persisted baseline used by the signal detector.
    # One row per (trader, market, outcome), representing the last committed
    # state that future cycles should diff against. This survives process
    # restarts and prevents existing positions from being re-emitted as
    # NEW_POSITION on startup.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS position_snapshots (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            trader_address   TEXT NOT NULL,
            market_id        TEXT NOT NULL,
            outcome          TEXT NOT NULL,
            net_size         REAL DEFAULT 0,
            avg_entry_price  REAL DEFAULT 0,
            last_trade_at    TIMESTAMP,
            snapshot_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(trader_address, market_id, outcome)
        )
    """)

    # ── simulated_trades ──────────────────────────────────────────────────
    # Paper trading log. Each signal can trigger an entry or exit.
    # We use a fixed bet size (SIM_BET_SIZE_USDC from config).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS simulated_trades (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id      INTEGER REFERENCES signals(id),
            trader_address TEXT NOT NULL,
            market_id      TEXT NOT NULL,
            action         TEXT NOT NULL,
            outcome        TEXT,
            size_usdc      REAL DEFAULT 10.0,
            entry_price    REAL,
            exit_price     REAL,
            pnl            REAL DEFAULT 0,
            status         TEXT DEFAULT 'OPEN',
            opened_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            closed_at      TIMESTAMP
        )
    """)

    # ── pnl_history ───────────────────────────────────────────────────────
    # Periodic snapshots of simulation performance. Useful for charting later.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pnl_history (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            total_pnl        REAL DEFAULT 0,
            open_positions   INTEGER DEFAULT 0,
            closed_positions INTEGER DEFAULT 0,
            wins             INTEGER DEFAULT 0,
            losses           INTEGER DEFAULT 0,
            win_rate         REAL DEFAULT 0,
            snapshot_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()
    logger.info("Database initialized at: %s", DB_PATH)
