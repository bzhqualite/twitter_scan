#!/usr/bin/env python3
"""
Realtime Token Listener - Détection temps réel des nouveaux tokens
- WebSocket logsSubscribe pour pump.fun
- Détection instantanée des créations de tokens
- Callbacks pour intégration avec le reste du système

Inspiré de: https://github.com/chainstacklabs/pumpfun-bonkfun-bot
"""

import asyncio
import json
import base64
import struct
from datetime import datetime
from typing import Callable, Optional
from dataclasses import dataclass
import websockets
import aiohttp


# Constantes pump.fun
PUMP_FUN_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMP_FUN_MINT_AUTHORITY = "TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM"

# Instructions pump.fun (discriminateurs)
PUMP_INSTRUCTIONS = {
    "create": bytes([24, 30, 200, 40, 5, 28, 7, 119]),      # Création de token
    "buy": bytes([102, 6, 61, 18, 1, 218, 235, 234]),       # Achat
    "sell": bytes([51, 230, 133, 164, 1, 127, 131, 173]),   # Vente
}


@dataclass
class NewToken:
    """Informations sur un nouveau token détecté."""
    mint: str
    name: str
    symbol: str
    uri: str
    creator: str
    bonding_curve: str
    timestamp: datetime
    signature: str

    def to_dict(self) -> dict:
        return {
            "mint": self.mint,
            "name": self.name,
            "symbol": self.symbol,
            "uri": self.uri,
            "creator": self.creator,
            "bonding_curve": self.bonding_curve,
            "timestamp": self.timestamp.isoformat(),
            "signature": self.signature
        }


@dataclass
class TokenTrade:
    """Informations sur un trade détecté."""
    mint: str
    trader: str
    is_buy: bool
    sol_amount: float
    token_amount: float
    timestamp: datetime
    signature: str


class PumpFunListener:
    """Listener temps réel pour les événements pump.fun."""

    def __init__(
        self,
        rpc_ws_url: str = "wss://api.mainnet-beta.solana.com",
        helius_api_key: str = None
    ):
        """
        Initialise le listener.

        Args:
            rpc_ws_url: URL WebSocket du RPC Solana
            helius_api_key: Clé API Helius (pour utiliser leur WebSocket)
        """
        if helius_api_key:
            self.ws_url = f"wss://mainnet.helius-rpc.com/?api-key={helius_api_key}"
        else:
            self.ws_url = rpc_ws_url

        self.helius_api_key = helius_api_key
        self.running = False
        self.ws = None
        self.http_session: Optional[aiohttp.ClientSession] = None

        # Callbacks
        self.on_new_token: Optional[Callable[[NewToken], None]] = None
        self.on_trade: Optional[Callable[[TokenTrade], None]] = None
        self.on_error: Optional[Callable[[Exception], None]] = None

    async def start(self):
        """Démarre l'écoute des événements pump.fun."""
        self.running = True
        print(f"\n{'='*60}")
        print("PUMP.FUN REALTIME LISTENER")
        print(f"{'='*60}")
        print(f"WebSocket: {self.ws_url[:50]}...")
        print(f"Listening for: {PUMP_FUN_PROGRAM}")
        print(f"Press Ctrl+C to stop\n")

        # Créer la session HTTP async
        self.http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10),
            headers={'Content-Type': 'application/json'}
        )

        try:
            while self.running:
                try:
                    async with websockets.connect(
                        self.ws_url,
                        ping_interval=30,
                        ping_timeout=10,
                        close_timeout=10
                    ) as ws:
                        self.ws = ws
                        print(f"[{self._now()}] Connected to WebSocket")

                        # S'abonner aux logs du programme pump.fun
                        await self._subscribe_logs(ws)

                        # Écouter les messages
                        async for message in ws:
                            try:
                                await self._handle_message(message)
                            except Exception as e:
                                print(f"[{self._now()}] Error handling message: {e}")
                                if self.on_error:
                                    self.on_error(e)

                except websockets.exceptions.ConnectionClosed as e:
                    print(f"[{self._now()}] Connection closed: {e}")
                    if self.running:
                        print(f"[{self._now()}] Reconnecting in 5s...")
                        await asyncio.sleep(5)

                except Exception as e:
                    print(f"[{self._now()}] WebSocket error: {e}")
                    if self.on_error:
                        self.on_error(e)
                    if self.running:
                        await asyncio.sleep(5)
        finally:
            # Fermer la session HTTP
            if self.http_session:
                await self.http_session.close()

    async def stop(self):
        """Arrête l'écoute."""
        self.running = False
        if self.ws:
            await self.ws.close()

    async def _subscribe_logs(self, ws):
        """S'abonne aux logs du programme pump.fun."""
        subscribe_msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "logsSubscribe",
            "params": [
                {"mentions": [PUMP_FUN_PROGRAM]},
                {"commitment": "confirmed"}
            ]
        }

        await ws.send(json.dumps(subscribe_msg))
        print(f"[{self._now()}] Subscribed to pump.fun logs")

    async def _handle_message(self, message: str):
        """Traite un message WebSocket."""
        data = json.loads(message)

        # Confirmation d'abonnement
        if "result" in data and isinstance(data["result"], int):
            print(f"[{self._now()}] Subscription confirmed (id: {data['result']})")
            return

        # Notification de log
        if "method" in data and data["method"] == "logsNotification":
            await self._process_log(data["params"]["result"]["value"])

    async def _process_log(self, log_data: dict):
        """Traite un log pump.fun."""
        signature = log_data.get("signature", "")
        logs = log_data.get("logs", [])

        # Chercher les instructions pump.fun dans les logs
        for log in logs:
            if "Program log: Instruction: Create" in log:
                print(f"[{self._now()}] NEW TOKEN DETECTED!")
                print(f"   Signature: {signature[:20]}...")

                # Récupérer les détails via l'API
                token_info = await self._fetch_token_details(signature)
                if token_info and self.on_new_token:
                    self.on_new_token(token_info)

            elif "Program log: Instruction: Buy" in log:
                if self.on_trade:
                    trade = await self._fetch_trade_details(signature, is_buy=True)
                    if trade:
                        self.on_trade(trade)

            elif "Program log: Instruction: Sell" in log:
                if self.on_trade:
                    trade = await self._fetch_trade_details(signature, is_buy=False)
                    if trade:
                        self.on_trade(trade)

    async def _fetch_token_details(self, signature: str) -> Optional[NewToken]:
        """Récupère les détails d'un nouveau token via l'API Helius (async)."""
        if not self.helius_api_key or not self.http_session:
            return None

        try:
            url = f"https://api.helius.xyz/v0/transactions?api-key={self.helius_api_key}"
            async with self.http_session.post(url, json={
                "transactions": [signature]
            }) as response:
                if response.status != 200:
                    return None

                txs = await response.json()
                if not txs:
                    return None

                tx = txs[0]

                # Extraire les infos du token
                token_transfers = tx.get("tokenTransfers", [])
                account_data = tx.get("accountData", [])

                mint = None
                creator = tx.get("feePayer", "")

                for transfer in token_transfers:
                    mint_addr = transfer.get("mint", "")
                    if mint_addr and not mint_addr.startswith("So1111111"):
                        mint = mint_addr
                        break

                if not mint:
                    # Chercher dans les comptes créés
                    for account in account_data:
                        if account.get("tokenProgramIndex") is not None:
                            mint = account.get("account", "")
                            break

                if mint:
                    # Récupérer les metadata du token
                    meta = await self._fetch_token_metadata(mint)

                    return NewToken(
                        mint=mint,
                        name=meta.get("name", "Unknown"),
                        symbol=meta.get("symbol", "???"),
                        uri=meta.get("uri", ""),
                        creator=creator,
                        bonding_curve="",  # TODO: calculer la PDA
                        timestamp=datetime.now(),
                        signature=signature
                    )

        except Exception as e:
            print(f"[{self._now()}] Error fetching token details: {e}")

        return None

    async def _fetch_token_metadata(self, mint: str) -> dict:
        """Récupère les metadata d'un token (async)."""
        if not self.helius_api_key or not self.http_session:
            return {}

        try:
            url = f"https://api.helius.xyz/v0/token-metadata?api-key={self.helius_api_key}"
            async with self.http_session.post(url, json={
                "mintAccounts": [mint]
            }) as response:
                if response.status == 200:
                    data = await response.json()
                    if data and len(data) > 0:
                        meta = data[0]
                        onchain = meta.get("onChainMetadata", {})
                        onchain_data = onchain.get("metadata", {}).get("data", {}) if onchain else {}
                        offchain = meta.get("offChainMetadata", {}).get("metadata", {}) or {}

                        return {
                            "name": onchain_data.get("name") or offchain.get("name", "Unknown"),
                            "symbol": onchain_data.get("symbol") or offchain.get("symbol", "???"),
                            "uri": onchain_data.get("uri", "")
                        }
        except Exception as e:
            print(f"[{self._now()}] Error fetching metadata: {e}")

        return {}

    async def _fetch_trade_details(self, signature: str, is_buy: bool) -> Optional[TokenTrade]:
        """Récupère les détails d'un trade."""
        # Simplifié pour l'instant
        return None

    def _now(self) -> str:
        """Retourne l'heure actuelle formatée."""
        return datetime.now().strftime("%H:%M:%S")


class MultiTokenListener:
    """Listener pour surveiller plusieurs tokens spécifiques."""

    def __init__(self, helius_api_key: str, tokens: list[str] = None):
        self.helius_api_key = helius_api_key
        self.tokens = tokens or []
        self.ws_url = f"wss://mainnet.helius-rpc.com/?api-key={helius_api_key}"
        self.running = False

        # Callbacks
        self.on_trade: Optional[Callable[[str, dict], None]] = None

    def add_token(self, token_address: str):
        """Ajoute un token à surveiller."""
        if token_address not in self.tokens:
            self.tokens.append(token_address)

    def remove_token(self, token_address: str):
        """Retire un token de la surveillance."""
        if token_address in self.tokens:
            self.tokens.remove(token_address)

    async def start(self):
        """Démarre la surveillance."""
        self.running = True

        while self.running:
            try:
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=30,
                    ping_timeout=10
                ) as ws:
                    print(f"[{self._now()}] Connected - Watching {len(self.tokens)} tokens")

                    # S'abonner à chaque token
                    for i, token in enumerate(self.tokens):
                        await ws.send(json.dumps({
                            "jsonrpc": "2.0",
                            "id": i + 1,
                            "method": "logsSubscribe",
                            "params": [
                                {"mentions": [token]},
                                {"commitment": "confirmed"}
                            ]
                        }))

                    async for message in ws:
                        data = json.loads(message)
                        if "method" in data and data["method"] == "logsNotification":
                            await self._handle_log(data["params"]["result"]["value"])

            except Exception as e:
                print(f"[{self._now()}] Error: {e}")
                if self.running:
                    await asyncio.sleep(5)

    async def _handle_log(self, log_data: dict):
        """Traite un log de transaction."""
        signature = log_data.get("signature", "")
        logs = log_data.get("logs", [])

        # Détecter les swaps
        for log in logs:
            if any(x in log for x in ["Instruction: Buy", "Instruction: Sell", "swap"]):
                print(f"[{self._now()}] Trade detected: {signature[:20]}...")
                if self.on_trade:
                    self.on_trade(signature, log_data)

    def _now(self) -> str:
        return datetime.now().strftime("%H:%M:%S")


# Fonctions utilitaires
def run_pump_listener(
    helius_api_key: str,
    on_new_token: Callable[[NewToken], None] = None,
    on_trade: Callable[[TokenTrade], None] = None
):
    """
    Lance le listener pump.fun de manière bloquante.

    Args:
        helius_api_key: Clé API Helius
        on_new_token: Callback appelé quand un nouveau token est créé
        on_trade: Callback appelé quand un trade est détecté
    """
    listener = PumpFunListener(helius_api_key=helius_api_key)
    listener.on_new_token = on_new_token
    listener.on_trade = on_trade

    try:
        asyncio.run(listener.start())
    except KeyboardInterrupt:
        print("\nStopping listener...")


# Main
if __name__ == "__main__":
    import sys

    HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

    def on_new_token(token: NewToken):
        """Callback pour les nouveaux tokens."""
        print(f"\n{'='*60}")
        print(f"NEW TOKEN CREATED!")
        print(f"{'='*60}")
        print(f"  Mint: {token.mint}")
        print(f"  Name: {token.name}")
        print(f"  Symbol: {token.symbol}")
        print(f"  Creator: {token.creator}")
        print(f"  Time: {token.timestamp}")
        print(f"  Tx: {token.signature}")
        print(f"{'='*60}\n")

    def on_trade(trade: TokenTrade):
        """Callback pour les trades."""
        action = "BUY" if trade.is_buy else "SELL"
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {action}: {trade.mint[:12]}... by {trade.trader[:12]}...")

    print("Starting Pump.fun Realtime Listener...")
    print("Watching for new token creations...\n")

    run_pump_listener(
        helius_api_key=HELIUS_API_KEY,
        on_new_token=on_new_token,
        on_trade=on_trade
    )
