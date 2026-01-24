# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Solscan Token Analyzer Pro v4.0** - A Python tool for analyzing Solana memecoin transactions via Helius API to identify profitable early buyers ("smart money"), detect manipulation/scams, and track recurring traders across multiple tokens.

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Launch web dashboard
python3 dashboard.py

# Open http://localhost:8080
```

## Commands

```bash
# Analyze a token
python3 analyze_token.py <token_address>
python3 analyze_token.py <token_address> --save    # Save to DB

# View data
python3 analyze_token.py --top                     # Top 30 traders
python3 analyze_token.py --recurring               # Recurring traders
python3 analyze_token.py --dashboard               # Launch dashboard

# Manipulation detection
python3 manipulation_detector.py <token_address>

# Realtime monitoring
python3 realtime_listener.py                       # New pump.fun tokens
python3 realtime_watchlist.py realtime             # WebSocket mode
python3 realtime_watchlist.py polling 30           # Polling mode (30s)

# Alerts
python3 alerts.py monitor [interval]               # Monitor watchlist
python3 alerts.py test                             # Test notifications
python3 alerts.py setup-telegram                   # Telegram guide
python3 alerts.py setup-discord                    # Discord guide
```

## API Keys

- **Helius API**: `568d4165-e4bf-4719-9f7f-148ec8a2883f`
  - Free tier: 500K credits/month
  - Used for: signatures, parsing, metadata (DAS API), holders

## Architecture

### Files

| File | Description |
|------|-------------|
| `analyze_token.py` | Main analyzer - fetches & processes all transactions |
| `helius_api.py` | Helius API client with retry, DAS API, multi-pool detection |
| `database.py` | SQLite manager - tokens, traders, watchlist, alerts |
| `dashboard.py` | Web dashboard v4.0 - modern UI with all features |
| `manipulation_detector.py` | Scam/manipulation detection (Gini, bundles, timing) |
| `realtime_listener.py` | WebSocket listener for new pump.fun tokens |
| `realtime_watchlist.py` | Realtime monitoring of watchlist wallets |
| `alerts.py` | Telegram/Discord notification system |

### Database Schema

```
tokens              - Analyzed tokens with metadata and price
traders             - Aggregated stats per wallet
trader_token_stats  - Per-token performance for each trader
watchlist           - Tracked wallets for monitoring
alerts              - Notification history
```

## Dashboard v4.0

### Pages

| Page | Description |
|------|-------------|
| **Dashboard** | Overview stats + quick analyze + top 10 traders |
| **Analyser Token** | Full analysis form with progress tracking |
| **Top Traders** | Searchable list with PnL realized/unrealized |
| **Récurrents** | Traders present on 2+ tokens |
| **Early Buyers** | Filter by token, shows HOLD/SOLD status |
| **Tokens** | All analyzed tokens with Risk analysis button |
| **Watchlist** | Add/remove wallets with labels |
| **Temps Réel** | Realtime monitoring status and instructions |
| **Alertes** | Recent notifications history |
| **Détecteur Scam** | Manipulation risk analysis tool |

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/stats` | GET | Global statistics |
| `/api/traders?limit=N` | GET | Top traders |
| `/api/tokens` | GET | All tokens |
| `/api/recurring` | GET | Recurring traders |
| `/api/early-buyers?token=X` | GET | Early buyers |
| `/api/trader/<address>` | GET | Trader history |
| `/api/token/<address>` | GET | Token traders |
| `/api/manipulation/<address>` | GET | Risk score |
| `/api/watchlist` | GET | Watchlist |
| `/api/watchlist/add` | POST | Add wallet |
| `/api/watchlist/remove` | POST | Remove wallet |
| `/api/analyze` | POST | Start analysis |
| `/api/analyze/status` | GET | Analysis progress |
| `/api/realtime/status` | GET | Monitoring status |
| `/api/export/traders` | GET | CSV export |
| `/api/export/tokens` | GET | CSV export |

### Keyboard Shortcuts

- `Escape` - Close modal
- `` ` `` (backtick) - Toggle console

## Manipulation Detection

### Metrics (weighted score 0-100)

| Metric | Weight | Detection |
|--------|--------|-----------|
| Timing Clusters | 40% | Coordinated buys within 30s/1min/5min |
| Bundle Detection | 30% | Multiple buys in single transaction |
| Uniform Amounts | 20% | Similar buy amounts = bot activity |
| Gini Coefficient | 10% | Token concentration among holders |

### Risk Levels

- **SAFE** (0-15): Low manipulation indicators
- **LOW** (15-30): Minor concerns
- **MEDIUM** (30-50): Moderate risk
- **HIGH** (50-70): Significant manipulation signs
- **CRITICAL** (70-100): Likely scam/rug

## Key Logic

### Pool Detection
- Auto-detects pools appearing in >10% of swaps
- Known pools: Pump.fun, Raydium, Orca, Jupiter, Meteora

### Trade Detection
- **Buy**: Token transfer FROM pool TO wallet
- **Sell**: Token transfer FROM wallet TO pool
- **P2P**: Transfer between non-pool wallets

### PnL Calculation
```
Realized PnL = SOL received - (avg buy price * tokens sold)
Unrealized PnL = current holdings * current price - cost basis
Total PnL = Realized + Unrealized
```

### Special Detections
- **Early Buyer**: First buy within 300 seconds of token launch
- **Insider**: Sells tokens but never bought via DEX (only received P2P)
- **Recurring Trader**: Present on 2+ analyzed tokens

## Token Metadata

For pump.fun tokens, standard Metaplex metadata is often empty. The system uses:
1. Standard `token-metadata` API (Metaplex)
2. Fallback to DAS API `getAsset` (works for pump.fun)

## Realtime Monitoring

### WebSocket Mode
- Connects to Helius WebSocket
- Subscribes to watchlist wallet logs
- ~50ms latency for trade detection

### Polling Mode
- Checks signatures every N seconds
- More stable, no connection maintenance
- Configurable interval (default 30s)

## Known Pools

```python
KNOWN_POOLS = {
    "BMABLBrnycGWBpGxMTKsKp75C7LgtCFpVkMhKZ84q5nw",  # Pump.fun
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",  # Raydium AMM
    "5quBtoiQqxF9Jv6KYKctB59NT3gtJD2Y65kdnB1Uev3h",  # Raydium
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",  # Orca
    "9W959DqEETiGZocYWCQPaJ6sBmUzgfxXfqGeTEdp3aQP",  # Orca
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",  # Meteora
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",  # Jupiter
}
```

## Alert Configuration

In `alerts.py`:
```python
TELEGRAM_BOT_TOKEN = "your_bot_token"
TELEGRAM_CHAT_ID = "your_chat_id"
DISCORD_WEBHOOK_URL = "your_webhook_url"
```

## Version History

### v4.0 (Current)
- Complete UI/UX redesign with modern dark theme
- 10 dedicated pages/sections
- Manipulation detection with risk meter
- Realtime monitoring system
- DAS API for pump.fun metadata
- Responsive design (mobile support)
- Console with live logs
- Keyboard shortcuts

### v3.0
- Added manipulation detector
- WebSocket listeners for pump.fun
- Realtime watchlist monitoring

### v2.0
- Fixed SOL calculation
- Multi-pool detection
- Unrealized PnL
- Dashboard with watchlist
- Alert system

### v1.0
- Initial Helius API integration
- Basic transaction parsing
- SQLite storage
