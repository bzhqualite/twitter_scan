#!/usr/bin/env python3
"""
Helius API Client - Version améliorée
- Retry avec exponential backoff
- Récupération du prix live
- Support multi-pool
- Traitement parallèle
"""

import requests
import time
import random
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps

# Import cache (optionnel)
try:
    from cache import CacheManager, get_cache
    CACHE_AVAILABLE = True
except ImportError:
    CACHE_AVAILABLE = False


def retry_with_backoff(max_retries: int = 3, base_delay: float = 1.0):
    """Decorator pour retry avec exponential backoff."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except requests.exceptions.RequestException as e:
                    last_exception = e
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt) + random.uniform(0, 1)
                        print(f"   ⚠️  Retry {attempt + 1}/{max_retries} après {delay:.1f}s...")
                        time.sleep(delay)
            raise last_exception
        return wrapper
    return decorator


class HeliusAPI:
    """Client pour l'API Helius avec retry et rate limiting intelligent."""

    # Pools connues des DEX majeurs
    KNOWN_POOLS = {
        # Pump.fun
        "BMABLBrnycGWBpGxMTKsKp75C7LgtCFpVkMhKZ84q5nw",
        # Raydium AMM
        "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
        "5quBtoiQqxF9Jv6KYKctB59NT3gtJD2Y65kdnB1Uev3h",
        # Orca
        "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
        "9W959DqEETiGZocYWCQPaJ6sBmUzgfxXfqGeTEdp3aQP",
        # Meteora
        "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
        # Jupiter Aggregator
        "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
        "JUP4Fb2cqiRUcaTHdrPC8h2gNsA2ETXiPDD33WcGuJB",
    }

    # Wrapped SOL mint
    WSOL_MINT = "So11111111111111111111111111111111111111112"

    def __init__(self, api_key: str, cache: 'CacheManager' = None):
        self.api_key = api_key
        self.base_url = f"https://mainnet.helius-rpc.com/?api-key={api_key}"
        self.api_url = f"https://api.helius.xyz/v0"
        self.session = requests.Session()
        self.session.headers.update({
            'Content-Type': 'application/json',
            'User-Agent': 'SolscanAnalyzer/3.0'
        })
        # Rate limiting adaptatif
        self.last_request_time = 0
        self.min_delay = 0.1  # 100ms minimum entre requêtes

        # Cache (optionnel)
        if cache:
            self.cache = cache
        elif CACHE_AVAILABLE:
            self.cache = get_cache()
        else:
            self.cache = None

    def _rate_limit(self):
        """Applique le rate limiting."""
        elapsed = time.time() - self.last_request_time
        if elapsed < self.min_delay:
            time.sleep(self.min_delay - elapsed)
        self.last_request_time = time.time()

    @retry_with_backoff(max_retries=3, base_delay=1.0)
    def get_token_metadata(self, token_address: str) -> Optional[dict]:
        """Récupère les métadonnées d'un token."""
        self._rate_limit()
        url = f"{self.api_url}/token-metadata?api-key={self.api_key}"
        response = self.session.post(url, json={
            "mintAccounts": [token_address]
        }, timeout=30)
        response.raise_for_status()
        data = response.json()
        if data and len(data) > 0:
            return data[0]
        return None

    @retry_with_backoff(max_retries=3, base_delay=1.0)
    def get_asset(self, token_address: str) -> Optional[dict]:
        """Récupère les métadonnées via DAS API getAsset (meilleur pour pump.fun)."""
        self._rate_limit()
        url = self.base_url
        response = self.session.post(url, json={
            "jsonrpc": "2.0",
            "id": "helius-das",
            "method": "getAsset",
            "params": {
                "id": token_address
            }
        }, timeout=30)
        response.raise_for_status()
        data = response.json()
        return data.get("result")

    @retry_with_backoff(max_retries=3, base_delay=1.0)
    def get_token_price(self, token_address: str) -> Optional[dict]:
        """Récupère le prix actuel d'un token via Jupiter Price API (avec cache 30s)."""
        cache_key = f"token_price:{token_address}"

        # Vérifier le cache
        if self.cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached

        self._rate_limit()
        try:
            url = f"https://price.jup.ag/v6/price?ids={token_address}"
            response = self.session.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            if data.get("data", {}).get(token_address):
                price_data = data["data"][token_address]
                result = {
                    "price_usd": price_data.get("price", 0),
                    "price_sol": price_data.get("price", 0) / self.get_sol_price(),
                }
                # Mettre en cache (30 secondes)
                if self.cache:
                    self.cache.set(cache_key, result, ttl=30)
                return result
        except Exception as e:
            print(f"   ⚠️  Prix non disponible: {e}")
        return None

    def get_sol_price(self) -> float:
        """Récupère le prix du SOL en USD (avec cache 60s)."""
        cache_key = "sol_price"

        # Vérifier le cache
        if self.cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached

        try:
            url = "https://price.jup.ag/v6/price?ids=So11111111111111111111111111111111111111112"
            response = self.session.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            price = data.get("data", {}).get(self.WSOL_MINT, {}).get("price", 200)

            # Mettre en cache (60 secondes)
            if self.cache:
                self.cache.set(cache_key, price, ttl=60)

            return price
        except:
            return 200  # Fallback

    @retry_with_backoff(max_retries=3, base_delay=1.0)
    def get_token_holders(self, token_address: str, limit: int = 100) -> list[dict]:
        """Récupère les holders d'un token via DAS API."""
        self._rate_limit()
        url = self.base_url
        response = self.session.post(url, json={
            "jsonrpc": "2.0",
            "id": "helius-test",
            "method": "getTokenAccounts",
            "params": {
                "mint": token_address,
                "limit": limit
            }
        }, timeout=30)
        response.raise_for_status()
        data = response.json()
        return data.get("result", {}).get("token_accounts", [])

    @retry_with_backoff(max_retries=3, base_delay=1.0)
    def get_signatures_for_address(
        self,
        address: str,
        limit: int = 1000,
        before: str = None
    ) -> list[dict]:
        """Récupère les signatures de transactions pour une adresse."""
        self._rate_limit()
        url = self.base_url
        params = {
            "limit": min(limit, 1000)
        }
        if before:
            params["before"] = before

        response = self.session.post(url, json={
            "jsonrpc": "2.0",
            "id": "helius",
            "method": "getSignaturesForAddress",
            "params": [address, params]
        }, timeout=30)
        response.raise_for_status()
        data = response.json()
        return data.get("result", [])

    @retry_with_backoff(max_retries=3, base_delay=2.0)
    def parse_transactions(self, signatures: list[str]) -> list[dict]:
        """Parse les transactions avec l'API Helius Enhanced Transactions (avec cache)."""
        if not signatures:
            return []

        results = []
        uncached_sigs = []

        # Vérifier le cache pour chaque signature
        if self.cache:
            for sig in signatures[:100]:
                cache_key = f"parsed_tx:{sig}"
                cached = self.cache.get(cache_key)
                if cached is not None:
                    results.append(cached)
                else:
                    uncached_sigs.append(sig)
        else:
            uncached_sigs = signatures[:100]

        # Fetch les signatures non-cachées
        if uncached_sigs:
            self._rate_limit()
            url = f"{self.api_url}/transactions?api-key={self.api_key}"
            response = self.session.post(url, json={
                "transactions": uncached_sigs
            }, timeout=60)
            response.raise_for_status()
            new_results = response.json()

            # Cacher chaque transaction (permanent - les tx sont immutables)
            if self.cache:
                for tx in new_results:
                    sig = tx.get("signature")
                    if sig:
                        self.cache.set(f"parsed_tx:{sig}", tx, ttl=0)  # Permanent

            results.extend(new_results)

        return results

    def parse_transactions_parallel(self, signatures: list[str], max_workers: int = 3) -> list[dict]:
        """Parse les transactions en parallèle."""
        if not signatures:
            return []

        all_results = []
        batches = [signatures[i:i+100] for i in range(0, len(signatures), 100)]

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(self.parse_transactions, batch): i
                      for i, batch in enumerate(batches)}

            for future in as_completed(futures):
                try:
                    results = future.result()
                    all_results.extend(results)
                except Exception as e:
                    print(f"   ⚠️  Erreur batch: {e}")

        return all_results

    def get_all_signatures(
        self,
        address: str,
        max_signatures: int = 20000,
        progress_callback=None
    ) -> list[dict]:
        """Récupère toutes les signatures avec pagination."""
        all_signatures = []
        before = None
        iteration = 0

        while len(all_signatures) < max_signatures:
            iteration += 1
            sigs = self.get_signatures_for_address(address, limit=1000, before=before)

            if not sigs:
                break

            all_signatures.extend(sigs)

            if progress_callback:
                progress_callback(len(all_signatures))

            if len(sigs) < 1000:
                break

            before = sigs[-1]["signature"]
            time.sleep(0.15)  # Rate limiting

        return all_signatures

    def detect_pools_in_transactions(self, transactions: list[dict], token_address: str) -> set:
        """Détecte automatiquement les pools utilisées pour un token."""
        pool_candidates = {}

        for tx in transactions:
            if tx.get("type") not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                continue

            token_transfers = tx.get("tokenTransfers", [])
            for transfer in token_transfers:
                if transfer.get("mint") == token_address:
                    from_addr = transfer.get("fromUserAccount", "")
                    to_addr = transfer.get("toUserAccount", "")

                    # Les pools sont souvent from ou to dans les swaps
                    for addr in [from_addr, to_addr]:
                        if addr and len(addr) > 30:
                            pool_candidates[addr] = pool_candidates.get(addr, 0) + 1

        # Les vraies pools apparaissent dans beaucoup de transactions
        threshold = len(transactions) * 0.1  # Au moins 10% des tx
        detected_pools = {addr for addr, count in pool_candidates.items() if count > threshold}

        return detected_pools | self.KNOWN_POOLS

    def get_token_info(self, token_address: str) -> dict:
        """Récupère toutes les infos d'un token."""
        info = {
            "address": token_address,
            "name": "",
            "symbol": "",
            "decimals": 6,
            "price_usd": 0,
            "price_sol": 0,
            "holders": 0,
        }

        # Méthode 1: Essayer le token-metadata standard
        try:
            meta = self.get_token_metadata(token_address)
            if meta:
                onchain_meta = meta.get("onChainMetadata") or {}
                onchain_data = (onchain_meta.get("metadata") or {}).get("data") or {}
                offchain = (meta.get("offChainMetadata") or {}).get("metadata") or {}
                info["name"] = onchain_data.get("name") or offchain.get("name") or ""
                info["symbol"] = onchain_data.get("symbol") or offchain.get("symbol") or ""
        except Exception as e:
            print(f"   ⚠️  Erreur metadata standard: {e}")

        # Méthode 2: Si pas de metadata, essayer DAS API (meilleur pour pump.fun)
        if not info["name"] and not info["symbol"]:
            try:
                asset = self.get_asset(token_address)
                if asset:
                    content = asset.get("content") or {}
                    metadata = content.get("metadata") or {}
                    info["name"] = metadata.get("name") or asset.get("name") or ""
                    info["symbol"] = metadata.get("symbol") or asset.get("symbol") or ""

                    # Fallback sur les champs de premier niveau
                    if not info["name"]:
                        info["name"] = asset.get("name", "")
                    if not info["symbol"]:
                        info["symbol"] = asset.get("symbol", "")
            except Exception as e:
                print(f"   ⚠️  Erreur DAS API: {e}")

        # Prix
        try:
            price = self.get_token_price(token_address)
            if price:
                info["price_usd"] = price.get("price_usd", 0)
                info["price_sol"] = price.get("price_sol", 0)
        except Exception as e:
            print(f"   ⚠️  Erreur prix: {e}")

        # Holders
        try:
            holders = self.get_token_holders(token_address, limit=1)
            info["holders"] = len(holders)
        except:
            pass

        return info


def test_api(api_key: str, token_address: str):
    """Teste l'API Helius."""
    api = HeliusAPI(api_key)

    print("=" * 60)
    print("TEST API HELIUS v3.0 (avec cache)")
    print("=" * 60)

    # Test metadata
    print("\n📊 Infos du token...")
    info = api.get_token_info(token_address)
    print(f"   Name: {info['name']}")
    print(f"   Symbol: {info['symbol']}")
    print(f"   Prix: ${info['price_usd']:.6f} ({info['price_sol']:.8f} SOL)")

    # Test signatures avec retry
    print("\n📝 Test récupération signatures...")
    sigs = api.get_signatures_for_address(token_address, limit=10)
    print(f"   {len(sigs)} signatures récupérées")

    # Test parsing
    if sigs:
        print("\n🔍 Test parsing parallèle...")
        parsed = api.parse_transactions([s["signature"] for s in sigs[:5]])
        print(f"   {len(parsed)} transactions parsées")

        # Détection des pools
        print("\n🏊 Détection des pools...")
        pools = api.detect_pools_in_transactions(parsed, token_address)
        for pool in list(pools)[:3]:
            print(f"   - {pool[:20]}...")

    # Stats cache
    if api.cache:
        print("\n📊 Statistiques cache...")
        stats = api.cache.stats()
        print(f"   Hits: {stats['hits']}")
        print(f"   Misses: {stats['misses']}")
        print(f"   Hit rate: {stats['hit_rate']}")


if __name__ == "__main__":
    import sys

    API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

    if len(sys.argv) < 2:
        token = "DzvTt6hb9AGTsov7Tz2Fk9DfiKN1AfSMZgJMPYMnpump"
    else:
        token = sys.argv[1]

    test_api(API_KEY, token)
