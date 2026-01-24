# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Solscan Token Analyzer v2.0 - A Python tool for analyzing Solana token transactions via Helius API to identify profitable early buyers ("smart money") and track recurring traders across multiple tokens.

## Commands

```bash
# Analyze a token (fetches all transactions via Helius API)
python3 analyze_token.py <token_address>

# Analyze and save ALL traders to database
python3 analyze_token.py <token_address> --save

# View top 30 traders across all analyzed tokens
python3 analyze_token.py --top

# Find recurring traders (present on 2+ tokens)
python3 analyze_token.py --recurring

# Launch web dashboard on port 8080
python3 analyze_token.py --dashboard
# or directly:
python3 dashboard.py [port]

# Alert system
python3 alerts.py monitor [interval]     # Monitor watchlist wallets
python3 alerts.py test                   # Test notifications
python3 alerts.py setup-telegram         # Telegram config guide
python3 alerts.py setup-discord          # Discord config guide
```

## API Keys

- **Helius API** (primary): `568d4165-e4bf-4719-9f7f-148ec8a2883f`
  - Free tier: 500K credits/month
  - Used for: signatures, transaction parsing, token metadata, price fetching

## Architecture

### Files

| File | Description |
|------|-------------|
| `analyze_token.py` | Main analyzer using Helius API v2.0 |
| `helius_api.py` | Helius API client with retry, multi-pool detection, price fetching |
| `database.py` | SQLite database manager with watchlist, alerts support |
| `dashboard.py` | Web dashboard v2.0 with trader detail, CSV export, auto-refresh |
| `alerts.py` | Telegram/Discord notification system |
| `analyzer.py` | Legacy CSV-based analyzer (deprecated) |
| `solscan_data.db` | SQLite database |

### Data Flow
1. `HeliusAPI.get_signatures_for_address()` fetches all transaction signatures (paginated, 1000/request)
2. `HeliusAPI.parse_transactions()` gets detailed transaction data in batches of 100
3. `HeliusAPI.detect_pools_in_transactions()` auto-detects pool addresses
4. `TokenAnalyzer._process_transaction()` categorizes each transaction (buy/sell/P2P)
5. Results stored in SQLite for cross-token analysis
6. Dashboard displays rankings via HTTP API
7. Alert system monitors watchlist and sends notifications

### Key Components

**WalletStats (dataclass)**: Tracks per-wallet metrics including:
- DEX purchases/sales with SOL amounts
- P2P transfers received/sent
- Computed properties: `realized_pnl_sol`, `unrealized_pnl_sol`, `total_pnl_sol`, `is_potential_insider`, `current_holdings`

**TokenAnalyzer**: Main analysis engine
- Pagination: fetches up to 20,000 transactions per token
- Multi-pool detection: Pump.fun, Raydium, Orca, Jupiter, Meteora
- Price fetching via Jupiter Price API
- Saves ALL traders (not just top 50)

**HeliusAPI**: API client with improvements
- Exponential backoff retry (3 attempts)
- Rate limiting (100ms between requests)
- Parallel transaction parsing
- Pool auto-detection
- Live token price fetching

**Database Schema**:
- `tokens`: Analyzed tokens with metadata and current price
- `traders`: Aggregated stats per wallet across all tokens
- `trader_token_stats`: Per-token performance for each trader
- `watchlist`: Tracked wallets for monitoring
- `alerts`: Notification history

### Dashboard v2.0 Features

| Feature | Description |
|---------|-------------|
| Trader Detail | Click to see full history across all tokens |
| CSV Export | Download traders or tokens as CSV |
| Watchlist | Add wallets to monitor |
| Auto-refresh | Configurable interval (5-300s) |
| Early Buyers Tab | Filter by first 5 minutes |
| PnL Display | Both realized and unrealized |

### Dashboard API Endpoints

| Endpoint | Description |
|----------|-------------|
| `/` | Web dashboard UI |
| `/api/stats` | Global statistics |
| `/api/traders` | Top traders with limit param |
| `/api/tokens` | All analyzed tokens |
| `/api/recurring` | Traders on 2+ tokens |
| `/api/early-buyers` | Early buyers list |
| `/api/trader/<address>` | Trader history |
| `/api/token/<address>` | Token's top traders |
| `/api/watchlist` | Get watchlist |
| `/api/watchlist/add` | POST - Add to watchlist |
| `/api/watchlist/remove` | POST - Remove from watchlist |
| `/api/export/traders` | CSV export |
| `/api/export/tokens` | CSV export |

## Key Logic

- **Pool Detection**: Auto-detects pools appearing in >10% of swaps
- **Buy detection**: Token transfer FROM pool TO wallet
- **Sell detection**: Token transfer FROM wallet TO pool
- **SOL calculation**: Filter by direction (SOL going TO pool for buys, FROM pool for sells)
- **Insider detection**: Wallet sells tokens but never bought via DEX (only received P2P)
- **Early buyer**: First buy within 5 minutes of token launch (300 seconds)
- **PnL calculation**:
  - Realized = SOL received from sales - (avg buy price * tokens sold)
  - Unrealized = current holdings * current price - cost basis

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

## Alert System

Configure in `alerts.py`:
```python
TELEGRAM_BOT_TOKEN = "your_bot_token"
TELEGRAM_CHAT_ID = "your_chat_id"
DISCORD_WEBHOOK_URL = "your_webhook_url"
```

Features:
- Monitors watchlist wallets every X seconds
- Sends alerts on buy/sell activity
- Supports both Telegram and Discord
- Stores alerts in DB for retry

## Recent Improvements (v2.0)

1. **Fixed SOL calculation** - Filters by transfer direction
2. **Multi-pool detection** - Supports Raydium, Orca, Jupiter, Meteora
3. **Unrealized PnL** - Live price from Jupiter API
4. **Retry with backoff** - Handles API errors gracefully
5. **Saves all traders** - Not just top 50
6. **Dashboard v2** - Detail pages, CSV export, watchlist, auto-refresh
7. **Alert system** - Telegram/Discord notifications
8. **Parallel processing** - Faster transaction parsing
