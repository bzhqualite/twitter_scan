#!/usr/bin/env python3
"""
Solscan Pro API Client
Récupère les données de tokens directement depuis l'API Solscan.
"""

import requests
import time
from typing import Optional
from dataclasses import dataclass


@dataclass
class TokenMeta:
    """Métadonnées d'un token."""
    address: str
    name: str
    symbol: str
    decimals: int
    supply: float
    holder_count: int
    price: float
    market_cap: float
    volume_24h: float
    price_change_24h: float
    creator: Optional[str] = None
    created_time: Optional[int] = None


class SolscanAPI:
    """Client pour l'API Solscan Pro v2."""

    BASE_URL = "https://pro-api.solscan.io/v2.0"

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        # Solscan Pro API uses different auth headers - try multiple
        self.session.headers.update({
            "Authorization": f"Bearer {api_key}",
            "token": api_key,
            "x-api-key": api_key,
            "Accept": "application/json"
        })

    def _request(self, endpoint: str, params: dict = None) -> dict:
        """Effectue une requête à l'API."""
        url = f"{self.BASE_URL}{endpoint}"
        try:
            response = self.session.get(url, params=params, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            print(f"Erreur API: {e}")
            return None

    def get_token_meta(self, token_address: str) -> Optional[TokenMeta]:
        """Récupère les métadonnées d'un token."""
        data = self._request("/token/meta", {"address": token_address})

        if not data or not data.get("success"):
            return None

        d = data.get("data", {})
        return TokenMeta(
            address=d.get("address", token_address),
            name=d.get("name", "Unknown"),
            symbol=d.get("symbol", "???"),
            decimals=d.get("decimals", 6),
            supply=float(d.get("supply", 0)),
            holder_count=d.get("holder", 0),
            price=float(d.get("price", 0)),
            market_cap=float(d.get("market_cap", 0)),
            volume_24h=float(d.get("volume_24h", 0)),
            price_change_24h=float(d.get("price_change_24h", 0)),
            creator=d.get("creator"),
            created_time=d.get("created_time")
        )

    def get_token_transfers(
        self,
        token_address: str,
        page: int = 1,
        page_size: int = 100,
        sort_by: str = "block_time",
        sort_order: str = "desc"
    ) -> list[dict]:
        """
        Récupère les transferts d'un token.

        Retourne une liste de transactions avec:
        - block_time, trans_id, from_address, to_address, amount, value, etc.
        """
        data = self._request("/token/transfer", {
            "address": token_address,
            "page": page,
            "page_size": page_size,
            "sort_by": sort_by,
            "sort_order": sort_order
        })

        if not data or not data.get("success"):
            return []

        return data.get("data", [])

    def get_all_token_transfers(
        self,
        token_address: str,
        max_transfers: int = 10000,
        progress_callback=None
    ) -> list[dict]:
        """
        Récupère TOUS les transferts d'un token (pagination automatique).

        Args:
            token_address: Adresse du token
            max_transfers: Limite max de transferts à récupérer
            progress_callback: Fonction appelée avec (current, total) pour afficher la progression
        """
        all_transfers = []
        page = 1
        page_size = 100  # Max autorisé par l'API

        while len(all_transfers) < max_transfers:
            transfers = self.get_token_transfers(
                token_address,
                page=page,
                page_size=page_size,
                sort_order="asc"  # Du plus ancien au plus récent
            )

            if not transfers:
                break

            all_transfers.extend(transfers)

            if progress_callback:
                progress_callback(len(all_transfers), max_transfers)

            if len(transfers) < page_size:
                # Plus de données disponibles
                break

            page += 1
            time.sleep(0.2)  # Rate limiting

        return all_transfers[:max_transfers]

    def get_token_holders(
        self,
        token_address: str,
        page: int = 1,
        page_size: int = 100
    ) -> list[dict]:
        """Récupère les holders d'un token."""
        data = self._request("/token/holders", {
            "address": token_address,
            "page": page,
            "page_size": page_size
        })

        if not data or not data.get("success"):
            return []

        return data.get("data", [])

    def get_account_transfers(
        self,
        account_address: str,
        token_address: str = None,
        page: int = 1,
        page_size: int = 100
    ) -> list[dict]:
        """
        Récupère les transferts d'un compte/wallet.
        Utile pour tracker un trader spécifique.
        """
        params = {
            "address": account_address,
            "page": page,
            "page_size": page_size
        }
        if token_address:
            params["token"] = token_address

        data = self._request("/account/transfer", params)

        if not data or not data.get("success"):
            return []

        return data.get("data", [])


def test_api(api_key: str, token_address: str):
    """Teste l'API avec un token."""
    api = SolscanAPI(api_key)

    print("=" * 60)
    print("TEST API SOLSCAN PRO")
    print("=" * 60)

    # Test token meta
    print("\n📊 Métadonnées du token...")
    meta = api.get_token_meta(token_address)
    if meta:
        print(f"   Nom: {meta.name} ({meta.symbol})")
        print(f"   Prix: ${meta.price:.6f}")
        print(f"   Market Cap: ${meta.market_cap:,.2f}")
        print(f"   Holders: {meta.holder_count:,}")
        print(f"   Volume 24h: ${meta.volume_24h:,.2f}")
        print(f"   Variation 24h: {meta.price_change_24h:+.2f}%")
    else:
        print("   ❌ Erreur lors de la récupération des métadonnées")

    # Test transfers
    print("\n📤 Derniers transferts...")
    transfers = api.get_token_transfers(token_address, page_size=5)
    if transfers:
        for tx in transfers[:5]:
            from_addr = tx.get("from_address", "")[:8]
            to_addr = tx.get("to_address", "")[:8]
            amount = float(tx.get("amount", 0))
            print(f"   {from_addr}... → {to_addr}... : {amount:,.2f} tokens")
    else:
        print("   ❌ Erreur lors de la récupération des transferts")

    # Test holders
    print("\n👥 Top holders...")
    holders = api.get_token_holders(token_address, page_size=5)
    if holders:
        for h in holders[:5]:
            addr = h.get("address", "")[:8]
            amount = float(h.get("amount", 0))
            print(f"   {addr}... : {amount:,.2f} tokens")
    else:
        print("   ❌ Erreur lors de la récupération des holders")


if __name__ == "__main__":
    import sys

    API_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJjcmVhdGVkQXQiOjE3NjMyMzc2ODM0OTksImVtYWlsIjoiYnpocXVhbGl0ZUBnbWFpbC5jb20iLCJhY3Rpb24iOiJ0b2tlbi1hcGkiLCJhcGlWZXJzaW9uIjoidjIiLCJpYXQiOjE3NjMyMzc2ODN9.8i1BN6BOa_CszP9bjgMkYmR4mUMbHVTE0W9SOS4wPVw"

    if len(sys.argv) < 2:
        # Token par défaut pour le test
        token = "DzvTt6hb9AGTsov7Tz2Fk9DfiKN1AfSMZgJMPYMnpump"
    else:
        token = sys.argv[1]

    test_api(API_KEY, token)
