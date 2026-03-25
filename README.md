# Polymarket Signal Engine

Polymarket Signal Engine (PSE) is a Python-based research system for tracking Polymarket trader behavior, converting position changes into signals, measuring forward outcomes, ranking signal quality, and comparing categories to find the most promising specialization target.

PSE is not an automated betting bot. It is a market intelligence, paper-trading, and manual decision-support engine.

## What It Does
- tracks notable Polymarket traders
- ingests public trade activity
- reconstructs positions from trade streams
- emits typed signals:
  - `NEW_POSITION`
  - `POSITION_INCREASE`
  - `POSITION_DECREASE`
  - `POSITION_CLOSED`
- simulates paper trades
- computes forward markouts at `15m`, `1h`, and `6h`
- scores recent signals with transparent rules-based scoring
- compares categories and sports subcategories to identify the strongest current research wedge

## Current Project Goal
The active goal is to determine which category is the best first specialization target by comparing:
- signal density
- trader breadth
- short-horizon follow-through
- interpretability

The current system can already identify:
- the current active category winner
- the strongest current sports wedge
- sports-specific trader, timing, and signal-type behavior

## Current Status
The current active winner is expected to be visible directly in the CLI dashboard.

At the time of the latest local analysis:
- `Sports` was the current active category winner
- `NBA` was the strongest current sports wedge

This should be treated as a current-window result, not a permanent truth.

## What PSE Is Not
- not a live execution bot
- not a copy-trading engine
- not a production trading system
- not a validated alpha engine
- not a recommendation system for real-money betting

## Architecture
Core storage and infra:
- SQLite only
- raw SQL via `db/database.py`
- `rich` terminal dashboard
- polling loop in `main.py`

Core analytics:
- `analytics/signal_outcomes.py`
- `analytics/signal_outcome_summary.py`
- `analytics/markout_coverage.py`
- `analytics/signal_quality.py`
- `analytics/signal_score.py`
- `analytics/trader_ranking.py`
- `analytics/trader_diagnostics.py`
- `analytics/manual_trades.py`
- `analytics/category_diagnostics.py`
- `analytics/category_selection.py`
- `analytics/sports_signal_summary.py`
- `analytics/sports_signal_score.py`
- `analytics/sports_subcategory_diagnostics.py`

## Running The Project
Create a virtual environment and install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the live research engine:

```bash
python3 main.py
```

The dashboard will render:
- tracked traders
- recent signals
- markout summaries
- category diagnostics
- current active winner
- sports diagnostics and sports scores
- simulated portfolio

Run the browser dashboard:

```bash
streamlit run streamlit_app.py
```

The Streamlit app provides:
- overview metrics
- current active winner
- recent signals
- signal scores
- category diagnostics
- sports diagnostics
- manual trade tracking

## Manual Trade Logging
PSE includes an isolated manual trade experiment module:

- `analytics/manual_trades.py`

This is for logging tiny operator-run manual bets alongside system context. It is not connected to live execution.

## Tonight's Finish Line
The current end-of-night finish line is:
- the repo clearly explains what PSE is
- the dashboard identifies the current active winner
- the dashboard identifies the strongest current Sports wedge
- the project is ready to initialize and push to GitHub

## Next Step
The next high-leverage step is to keep refining category and subtype evidence until one category-signal-trader pattern is strong enough to justify a serious paper portfolio.
