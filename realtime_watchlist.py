#!/usr/bin/env python3
"""
Realtime Watchlist Monitor - Alertes temps réel pour les wallets surveillés
- Helius Geyser WebSocket pour latence minimale
- Détection instantanée des trades
- Notifications Telegram/Discord

Inspiré de: https://github.com/insionCEO/solana-sniper-copy-mev-trading-bot
"""

import asyncio
import json
import time
import aiohttp
import requests  # Pour PollingWatchlist (sync)
from datetime import datetime
from typing import Callable, Optional
from dataclasses import dataclass
from database import Database
from alerts import AlertSystem


# Configuration
HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"
DB_PATH = "solscan_data.db"

# Wrapped SOL
WSOL_MINT = "So11111111111111111111111111111111111111112"


@dataclass
class WalletTrade:
    """Trade détecté sur un wallet surveillé."""
    wallet_address: str
    wallet_label: str
    token_address: str
    token_name: str
    token_symbol: str
    is_buy: bool
    sol_amount: float
    token_amount: float
    timestamp: datetime
    signature: str
    source: str  # PUMP_FUN, RAYDIUM, etc.

    def to_dict(self) -> dict:
        return {
            "wallet_address": self.wallet_address,
            "wallet_label": self.wallet_label,
            "token_address": self.token_address,
            "token_name": self.token_name,
            "token_symbol": self.token_symbol,
            "is_buy": self.is_buy,
            "action": "BUY" if self.is_buy else "SELL",
            "sol_amount": self.sol_amount,
            "token_amount": self.token_amount,
            "timestamp": self.timestamp.isoformat(),
            "signature": self.signature,
            "source": self.source
        }


class RealtimeWatchlist:
    """
    Moniteur temps réel pour les wallets de la watchlist.
    Utilise Helius Enhanced WebSocket pour une latence minimale.
    """

    def __init__(
        self,
        helius_api_key: str = HELIUS_API_KEY,
        db_path: str = DB_PATH
    ):
        self.api_key = helius_api_key
        self.db = Database(db_path)
        self.alert_system = AlertSystem(db_path, helius_api_key)

        # WebSocket URLs
        self.ws_url = f"wss://mainnet.helius-rpc.com/?api-key={helius_api_key}"
        self.atlas_ws_url = f"wss://atlas-mainnet.helius-rpc.com/?api-key={helius_api_key}"

        # État
        self.running = False
        self.watched_wallets = {}  # address -> label
        self.subscription_ids = {}  # address -> subscription_id
        self.ws = None

        # Callbacks
        self.on_trade: Optional[Callable[[WalletTrade], None]] = None
        self.on_error: Optional[Callable[[Exception], None]] = None

        # Cache pour éviter les doublons
        self.processed_signatures = set()
        self.max_cache_size = 10000

        # Session HTTP async
        self.http_session: Optional[aiohttp.ClientSession] = None

    def load_watchlist(self):
        """Charge la watchlist depuis la DB."""
        watchlist = self.db.get_watchlist()
        self.watched_wallets = {
            w["address"]: w.get("label", "")
            for w in watchlist
        }
        print(f"Loaded {len(self.watched_wallets)} wallets from watchlist")

    def add_wallet(self, address: str, label: str = ""):
        """Ajoute un wallet à surveiller."""
        self.watched_wallets[address] = label
        self.db.add_to_watchlist(address, label)
        print(f"Added wallet: {address[:20]}... ({label})")

    def remove_wallet(self, address: str):
        """Retire un wallet de la surveillance."""
        if address in self.watched_wallets:
            del self.watched_wallets[address]
            self.db.remove_from_watchlist(address)

    async def start(self):
        """Démarre le monitoring temps réel."""
        self.load_watchlist()

        if not self.watched_wallets:
            print("No wallets in watchlist. Add some first.")
            return

        self.running = True
        print(f"\n{'='*60}")
        print("REALTIME WATCHLIST MONITOR")
        print(f"{'='*60}")
        print(f"Watching {len(self.watched_wallets)} wallets")
        print(f"WebSocket: Helius Enhanced API")
        print(f"Press Ctrl+C to stop\n")

        # Créer la session HTTP async
        self.http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10),
            headers={'Content-Type': 'application/json'}
        )

        try:
            while self.running:
                try:
                    # Utiliser websockets standard avec l'API Helius
                    import websockets

                    async with websockets.connect(
                        self.ws_url,
                        ping_interval=30,
                        ping_timeout=10,
                        close_timeout=10
                    ) as ws:
                        self.ws = ws
                        print(f"[{self._now()}] Connected to Helius WebSocket")

                        # S'abonner à chaque wallet
                        await self._subscribe_all_wallets(ws)

                        # Écouter les messages
                        async for message in ws:
                            try:
                                await self._handle_message(message)
                            except Exception as e:
                                print(f"[{self._now()}] Error handling message: {e}")

                except Exception as e:
                    print(f"[{self._now()}] WebSocket error: {e}")
                    if self.running:
                        print(f"[{self._now()}] Reconnecting in 5s...")
                        await asyncio.sleep(5)
        finally:
            # Fermer la session HTTP
            if self.http_session:
                await self.http_session.close()

    async def stop(self):
        """Arrête le monitoring."""
        self.running = False
        if self.ws:
            await self.ws.close()

    async def _subscribe_all_wallets(self, ws):
        """S'abonne aux logs de tous les wallets."""
        for i, (address, label) in enumerate(self.watched_wallets.items()):
            subscribe_msg = {
                "jsonrpc": "2.0",
                "id": i + 1,
                "method": "logsSubscribe",
                "params": [
                    {"mentions": [address]},
                    {"commitment": "confirmed"}
                ]
            }

            await ws.send(json.dumps(subscribe_msg))
            self.subscription_ids[address] = i + 1

            # Rate limiting
            await asyncio.sleep(0.1)

        print(f"[{self._now()}] Subscribed to {len(self.watched_wallets)} wallets")

    async def _handle_message(self, message: str):
        """Traite un message WebSocket."""
        data = json.loads(message)

        # Confirmation d'abonnement
        if "result" in data and isinstance(data["result"], int):
            return

        # Erreur
        if "error" in data:
            print(f"[{self._now()}] Subscription error: {data['error']}")
            return

        # Notification de log
        if "method" in data and data["method"] == "logsNotification":
            log_value = data["params"]["result"]["value"]
            await self._process_log(log_value)

    async def _process_log(self, log_data: dict):
        """Traite un log de transaction."""
        signature = log_data.get("signature", "")

        # Éviter les doublons
        if signature in self.processed_signatures:
            return

        self.processed_signatures.add(signature)

        # Nettoyer le cache si trop grand
        if len(self.processed_signatures) > self.max_cache_size:
            self.processed_signatures = set(list(self.processed_signatures)[-5000:])

        logs = log_data.get("logs", [])

        # Détecter si c'est un swap
        is_swap = any(
            keyword in " ".join(logs).lower()
            for keyword in ["swap", "buy", "sell", "exchange"]
        )

        if is_swap:
            # Récupérer les détails de la transaction
            trade = await self._fetch_trade_details(signature)
            if trade:
                await self._handle_trade(trade)

    async def _fetch_trade_details(self, signature: str) -> Optional[WalletTrade]:
        """Récupère les détails d'une transaction de swap (async)."""
        if not self.http_session:
            return None

        try:
            url = f"https://api.helius.xyz/v0/transactions?api-key={self.api_key}"
            async with self.http_session.post(url, json={
                "transactions": [signature]
            }) as response:
                if response.status != 200:
                    return None

                txs = await response.json()
                if not txs:
                    return None

                tx = txs[0]
                tx_type = tx.get("type", "")

                # Seulement les swaps
                if tx_type not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                    return None

                fee_payer = tx.get("feePayer", "")
                source = tx.get("source", "UNKNOWN")
                timestamp = tx.get("timestamp", 0)

                # Trouver quel wallet de notre watchlist est impliqué
                wallet_address = None
                wallet_label = ""

                for addr, label in self.watched_wallets.items():
                    if addr == fee_payer:
                        wallet_address = addr
                        wallet_label = label
                        break

                    # Chercher aussi dans les transferts
                    for transfer in tx.get("tokenTransfers", []):
                        if addr in [transfer.get("fromUserAccount"), transfer.get("toUserAccount")]:
                            wallet_address = addr
                            wallet_label = label
                            break

                if not wallet_address:
                    return None

                # Analyser les transferts de tokens
                token_transfers = tx.get("tokenTransfers", [])

                token_address = None
                token_amount = 0
                sol_amount = 0
                is_buy = False

                for transfer in token_transfers:
                    mint = transfer.get("mint", "")
                    from_addr = transfer.get("fromUserAccount", "")
                    to_addr = transfer.get("toUserAccount", "")
                    amount = float(transfer.get("tokenAmount", 0))

                    if mint == WSOL_MINT or mint.startswith("So1111111"):
                        sol_amount += amount
                    else:
                        token_address = mint
                        token_amount = amount

                        # Déterminer si c'est un achat ou une vente
                        if to_addr == wallet_address:
                            is_buy = True
                        elif from_addr == wallet_address:
                            is_buy = False

                if not token_address:
                    return None

                # Récupérer les infos du token
                token_name, token_symbol = await self._get_token_info(token_address)

                return WalletTrade(
                    wallet_address=wallet_address,
                    wallet_label=wallet_label,
                    token_address=token_address,
                    token_name=token_name,
                    token_symbol=token_symbol,
                    is_buy=is_buy,
                    sol_amount=sol_amount,
                    token_amount=token_amount,
                    timestamp=datetime.fromtimestamp(timestamp) if timestamp else datetime.now(),
                    signature=signature,
                    source=source
                )

        except Exception as e:
            print(f"[{self._now()}] Error fetching trade details: {e}")
            return None

    async def _get_token_info(self, token_address: str) -> tuple[str, str]:
        """Récupère les infos d'un token (async)."""
        if not self.http_session:
            return "Unknown", "???"

        try:
            url = f"https://api.helius.xyz/v0/token-metadata?api-key={self.api_key}"
            async with self.http_session.post(url, json={
                "mintAccounts": [token_address]
            }) as response:
                if response.status == 200:
                    data = await response.json()
                    if data and len(data) > 0:
                        meta = data[0]
                        onchain = meta.get("onChainMetadata", {})
                        onchain_data = onchain.get("metadata", {}).get("data", {}) if onchain else {}
                        offchain = meta.get("offChainMetadata", {}).get("metadata", {}) or {}

                        name = onchain_data.get("name") or offchain.get("name", "Unknown")
                        symbol = onchain_data.get("symbol") or offchain.get("symbol", "???")
                        return name, symbol

        except Exception:
            pass

        return "Unknown", "???"

    async def _handle_trade(self, trade: WalletTrade):
        """Gère un trade détecté."""
        action = "BUY" if trade.is_buy else "SELL"
        emoji = "🟢" if trade.is_buy else "🔴"

        print(f"\n[{self._now()}] {emoji} {action} DETECTED!")
        print(f"   Wallet: {trade.wallet_address[:20]}... ({trade.wallet_label})")
        print(f"   Token: {trade.token_name} ({trade.token_symbol})")
        print(f"   Amount: {trade.sol_amount:.4f} SOL / {trade.token_amount:,.2f} tokens")
        print(f"   Source: {trade.source}")
        print(f"   Tx: {trade.signature[:20]}...")

        # Callback
        if self.on_trade:
            self.on_trade(trade)

        # Envoyer l'alerte
        self.alert_system.send_alert(
            alert_type=action,
            trader_address=trade.wallet_address,
            token_address=trade.token_address,
            details={
                "token_name": trade.token_name,
                "token_symbol": trade.token_symbol,
                "amount_sol": trade.sol_amount,
                "amount_tokens": trade.token_amount,
                "wallet_label": trade.wallet_label,
                "source": trade.source,
                "signature": trade.signature
            }
        )

    def _now(self) -> str:
        """Retourne l'heure actuelle formatée."""
        return datetime.now().strftime("%H:%M:%S")


class PollingWatchlist:
    """
    Alternative au WebSocket: polling régulier.
    Moins rapide mais plus stable et ne nécessite pas de maintenir une connexion.
    """

    def __init__(
        self,
        helius_api_key: str = HELIUS_API_KEY,
        db_path: str = DB_PATH,
        check_interval: int = 30
    ):
        self.api_key = helius_api_key
        self.db = Database(db_path)
        self.alert_system = AlertSystem(db_path, helius_api_key)
        self.check_interval = check_interval

        self.running = False
        self.last_signatures = {}  # wallet -> last_seen_signature

    def start(self):
        """Démarre le polling."""
        self.running = True
        watchlist = self.db.get_watchlist()

        if not watchlist:
            print("No wallets in watchlist.")
            return

        print(f"\n{'='*60}")
        print("WATCHLIST POLLING MONITOR")
        print(f"{'='*60}")
        print(f"Watching {len(watchlist)} wallets")
        print(f"Check interval: {self.check_interval}s")
        print(f"Press Ctrl+C to stop\n")

        try:
            while self.running:
                for wallet in watchlist:
                    address = wallet["address"]
                    label = wallet.get("label", "")

                    self._check_wallet(address, label)
                    time.sleep(0.5)  # Rate limiting

                print(f"[{self._now()}] Checked {len(watchlist)} wallets")
                time.sleep(self.check_interval)

        except KeyboardInterrupt:
            print("\nStopping...")
            self.running = False

    def _check_wallet(self, address: str, label: str):
        """Vérifie les nouvelles transactions d'un wallet."""
        try:
            # Récupérer les dernières signatures
            url = f"https://mainnet.helius-rpc.com/?api-key={self.api_key}"
            response = requests.post(url, json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "getSignaturesForAddress",
                "params": [address, {"limit": 5}]
            }, timeout=10)

            if response.status_code != 200:
                return

            data = response.json()
            sigs = data.get("result", [])

            if not sigs:
                return

            latest_sig = sigs[0]["signature"]
            last_seen = self.last_signatures.get(address)

            if last_seen is None:
                # Première fois qu'on voit ce wallet
                self.last_signatures[address] = latest_sig
                return

            if latest_sig == last_seen:
                # Pas de nouvelle transaction
                return

            # Nouvelles transactions!
            new_sigs = []
            for sig in sigs:
                if sig["signature"] == last_seen:
                    break
                new_sigs.append(sig["signature"])

            self.last_signatures[address] = latest_sig

            # Analyser les nouvelles transactions
            if new_sigs:
                self._analyze_transactions(address, label, new_sigs)

        except Exception as e:
            print(f"[{self._now()}] Error checking {address[:12]}...: {e}")

    def _analyze_transactions(self, wallet: str, label: str, signatures: list[str]):
        """Analyse les nouvelles transactions."""
        try:
            url = f"https://api.helius.xyz/v0/transactions?api-key={self.api_key}"
            response = requests.post(url, json={
                "transactions": signatures[:10]
            }, timeout=15)

            if response.status_code != 200:
                return

            txs = response.json()

            for tx in txs:
                tx_type = tx.get("type", "")
                if tx_type not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                    continue

                # C'est un swap!
                source = tx.get("source", "")
                signature = tx.get("signature", "")

                for transfer in tx.get("tokenTransfers", []):
                    mint = transfer.get("mint", "")
                    if mint.startswith("So1111111"):
                        continue

                    from_addr = transfer.get("fromUserAccount", "")
                    to_addr = transfer.get("toUserAccount", "")
                    amount = float(transfer.get("tokenAmount", 0))

                    is_buy = (to_addr == wallet)
                    action = "BUY" if is_buy else "SELL"
                    emoji = "🟢" if is_buy else "🔴"

                    print(f"\n[{self._now()}] {emoji} {action}: {wallet[:12]}... ({label})")
                    print(f"   Token: {mint[:20]}...")
                    print(f"   Source: {source}")

                    # Envoyer l'alerte
                    self.alert_system.send_alert(
                        alert_type=action,
                        trader_address=wallet,
                        token_address=mint,
                        details={
                            "token_name": "Unknown",
                            "token_symbol": "???",
                            "amount_tokens": amount,
                            "amount_sol": 0,
                            "wallet_label": label,
                            "source": source
                        }
                    )

        except Exception as e:
            print(f"[{self._now()}] Error analyzing txs: {e}")

    def _now(self) -> str:
        return datetime.now().strftime("%H:%M:%S")


def run_realtime_monitor(helius_api_key: str = HELIUS_API_KEY):
    """Lance le moniteur temps réel (WebSocket)."""
    import websockets  # Vérifier que websockets est installé

    monitor = RealtimeWatchlist(helius_api_key)

    try:
        asyncio.run(monitor.start())
    except KeyboardInterrupt:
        print("\nStopping monitor...")


def run_polling_monitor(
    helius_api_key: str = HELIUS_API_KEY,
    check_interval: int = 30
):
    """Lance le moniteur par polling."""
    monitor = PollingWatchlist(helius_api_key, check_interval=check_interval)
    monitor.start()


# Main
if __name__ == "__main__":
    import sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "polling"

    if mode == "realtime":
        print("Starting REALTIME monitor (WebSocket)...")
        run_realtime_monitor()
    else:
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 30
        print(f"Starting POLLING monitor (interval: {interval}s)...")
        run_polling_monitor(check_interval=interval)
