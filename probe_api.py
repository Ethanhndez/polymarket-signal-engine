# probe_api.py
# Run this ONCE to discover the correct Polymarket API endpoint paths.
# It tests every known variation and prints status + a sample of the response.
#
# Usage:
#   python3 probe_api.py
#
# This is a throwaway diagnostic — you won't need it after setup.

import requests
import json

HEADERS = {"Accept": "application/json"}
TIMEOUT = 10

# A real Polymarket wallet address to test with (top trader, publicly known)
# Replace with any wallet you know is active if this one gives no results
SAMPLE_WALLET = "0x0000000000000000000000000000000000000001"

ENDPOINTS_TO_TEST = [
    # ── Leaderboard candidates ────────────────────────────────
    ("GET", "https://data-api.polymarket.com/leaderboard",             {"interval": "1w", "limit": 3}),
    ("GET", "https://data-api.polymarket.com/v1/leaderboard",          {"interval": "1w", "limit": 3}),
    ("GET", "https://data-api.polymarket.com/leaderboard/",            {"interval": "1w", "limit": 3}),
    ("GET", "https://gamma-api.polymarket.com/leaderboard",            {"interval": "1w", "limit": 3}),

    # ── Activity / Trades candidates ─────────────────────────
    ("GET", "https://data-api.polymarket.com/activity",                {"user": SAMPLE_WALLET, "type": "TRADE", "limit": 2}),
    ("GET", "https://data-api.polymarket.com/v1/activity",             {"user": SAMPLE_WALLET, "type": "TRADE", "limit": 2}),

    # ── Positions candidates ──────────────────────────────────
    ("GET", "https://data-api.polymarket.com/positions",               {"user": SAMPLE_WALLET}),
    ("GET", "https://data-api.polymarket.com/v1/positions",            {"user": SAMPLE_WALLET}),

    # ── Gamma market data (sanity check) ──────────────────────
    ("GET", "https://gamma-api.polymarket.com/markets",                {"limit": 2}),
    ("GET", "https://gamma-api.polymarket.com/events",                 {"limit": 2}),
]

def probe(method, url, params):
    try:
        resp = requests.request(method, url, params=params, headers=HEADERS, timeout=TIMEOUT)
        status = resp.status_code
        try:
            body = resp.json()
            # Show first element if it's a list, or the full dict if small
            if isinstance(body, list):
                preview = body[0] if body else "(empty list)"
                count   = len(body)
            elif isinstance(body, dict):
                preview = {k: v for k, v in list(body.items())[:4]}
                count   = "dict"
            else:
                preview = str(body)[:200]
                count   = "?"
        except Exception:
            preview = resp.text[:200]
            count   = "?"

        return status, count, preview

    except requests.RequestException as e:
        return None, None, str(e)


print("=" * 70)
print("  Polymarket API Endpoint Probe")
print("=" * 70)

working = []

for method, url, params in ENDPOINTS_TO_TEST:
    short_url = url.replace("https://", "")
    print(f"\n→ {method} {short_url}")
    print(f"  params: {params}")

    status, count, preview = probe(method, url, params)

    if status == 200:
        print(f"  ✅ STATUS 200 | items: {count}")
        print(f"  PREVIEW: {json.dumps(preview, indent=2)[:300]}")
        working.append((url, params))
    elif status is None:
        print(f"  ❌ CONNECTION ERROR: {preview}")
    else:
        print(f"  ✗  STATUS {status}")


print("\n" + "=" * 70)
print("  WORKING ENDPOINTS:")
print("=" * 70)
if working:
    for url, params in working:
        print(f"  ✅ {url}")
else:
    print("  None found — check your internet connection or API changes.")

print()
