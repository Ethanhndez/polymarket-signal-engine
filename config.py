# config.py
# Central configuration for the Polymarket Signal Engine.
# Edit these values to tune the engine's behavior.

# ─────────────────────────────────────────────
# API Base URLs (all public, no auth required)
# ─────────────────────────────────────────────
DATA_API_BASE = "https://data-api.polymarket.com"
DATA_API_V1_BASE = "https://data-api.polymarket.com/v1"  # leaderboard lives here
GAMMA_API_BASE = "https://gamma-api.polymarket.com"
CLOB_API_BASE = "https://clob.polymarket.com"

# ─────────────────────────────────────────────
# Leaderboard settings
# ─────────────────────────────────────────────
# How many top traders to pull from the leaderboard
TOP_TRADERS_COUNT = 5

# Time window for leaderboard ranking: "1d", "1w", "1m", "all"
LEADERBOARD_INTERVAL = "1w"

# ─────────────────────────────────────────────
# Polling settings
# ─────────────────────────────────────────────
# How often (in seconds) the engine polls for new trade data
POLL_INTERVAL_SECONDS = 30

# How many recent trades to fetch per trader per cycle
TRADES_FETCH_LIMIT = 50

# ─────────────────────────────────────────────
# Simulation settings
# ─────────────────────────────────────────────
# Fixed bet size in USD per signal
SIM_BET_SIZE_USDC = 10.0

# ─────────────────────────────────────────────
# Database
# ─────────────────────────────────────────────
DB_PATH = "pse.db"

# ─────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────
LOG_LEVEL = "INFO"  # DEBUG, INFO, WARNING, ERROR
