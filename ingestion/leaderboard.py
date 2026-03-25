# ingestion/leaderboard.py
# Fetches the top-performing traders from Polymarket's leaderboard endpoint.
#
# ENDPOINT: GET https://data-api.polymarket.com/v1/leaderboard
# PARAMS:
#   interval  - time window: "1d", "1w", "1m", "all"
#   limit     - how many results to return
#   offset    - pagination offset
#
# CONFIRMED RESPONSE FIELDS (from probe_api.py):
#   proxyWallet   → wallet address (our tracking key)
#   userName      → display name
#   pnl           → profit & loss in USD
#   vol           → total volume traded  (NOT "volume")
#   xUsername     → Twitter/X handle
#   verifiedBadge → bool
#
# This module is responsible for selecting WHO we track.
# It writes trader records into the `traders` table.

import logging
import requests
from datetime import datetime, timezone

from config import DATA_API_V1_BASE, TOP_TRADERS_COUNT, LEADERBOARD_INTERVAL
from db.database import get_connection

logger = logging.getLogger(__name__)

LEADERBOARD_URL = f"{DATA_API_V1_BASE}/leaderboard"


def fetch_leaderboard(interval: str = LEADERBOARD_INTERVAL, limit: int = TOP_TRADERS_COUNT) -> list[dict]:
    """
    Calls the Polymarket leaderboard endpoint and returns raw trader data.

    Confirmed response shape (from live probe):
    [
      {
        "rank":          "1",
        "proxyWallet":   "0x...",     # wallet address — our tracking key
        "userName":      "0x...-...", # display name (often just the address)
        "xUsername":     "",
        "verifiedBadge": false,
        "vol":           1490044.49,  # total volume (field is "vol", not "volume")
        "pnl":           1641899.98,
        "profileImage":  ""
      },
      ...
    ]
    """
    params = {
        "interval": interval,
        "limit": limit,
        "offset": 0,
    }

    try:
        response = requests.get(LEADERBOARD_URL, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        logger.info("Fetched %d traders from leaderboard", len(data))
        return data
    except requests.RequestException as e:
        logger.error("Failed to fetch leaderboard: %s", e)
        return []


def upsert_traders(traders: list[dict]):
    """
    Inserts or updates trader records in the `traders` table.

    INSERT OR REPLACE will overwrite an existing row if the address
    already exists, so we always have up-to-date PnL/volume stats.
    """
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    for trader in traders:
        # Confirmed field name from live API: "proxyWallet"
        address = trader.get("proxyWallet") or trader.get("address")
        if not address:
            logger.warning("Skipping trader with no address: %s", trader)
            continue

        # "userName" is the display name; falls back to address if empty
        name = trader.get("userName") or trader.get("name") or address[:12]

        # Volume field is "vol" in the live API (not "volume" or "marketsTraded")
        volume = trader.get("vol") or trader.get("volume") or 0.0

        cursor.execute("""
            INSERT INTO traders (address, name, pnl, volume, markets_traded, added_at, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address) DO UPDATE SET
                name           = excluded.name,
                pnl            = excluded.pnl,
                volume         = excluded.volume,
                markets_traded = excluded.markets_traded,
                last_updated   = excluded.last_updated
        """, (
            address,
            name,
            trader.get("pnl", 0.0),
            volume,
            trader.get("marketsTraded") or 0,
            now,
            now,
        ))

    conn.commit()
    conn.close()
    logger.info("Upserted %d traders into database", len(traders))


def get_tracked_traders() -> list[dict]:
    """
    Returns all traders currently stored in our database.
    These are the wallets we actively monitor each poll cycle.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM traders ORDER BY pnl DESC")
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows


def refresh_leaderboard():
    """
    Full pipeline: fetch leaderboard → upsert into DB.
    Call this at startup and periodically (e.g., once per hour).
    """
    logger.info("Refreshing leaderboard (interval=%s, limit=%d)...", LEADERBOARD_INTERVAL, TOP_TRADERS_COUNT)
    traders = fetch_leaderboard()
    if traders:
        upsert_traders(traders)
    return traders
