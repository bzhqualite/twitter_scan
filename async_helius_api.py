#!/usr/bin/env python3
"""
Async Helius API Client - Version haute performance
- Utilise aiohttp pour les requêtes non-bloquantes
- Cache intégré multi-niveau
- Semaphore pour limiter la concurrence
- Retry avec exponential backoff
"""

import asyncio
import aiohttp
import random
from typing import Optional, Any
from functools import wraps

from cache import CacheManager, get_cache, async_cached


def async_retry(max_retries: int = 3, base_delay: float = 1.0):
    """Décorateur async pour retry avec exponential backoff."""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    last_exception = e
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt) + random.uniform(0, 1)
                        print(f"   [Retry {attempt + 1}/{max_retries}] après {delay:.1f}s...")
                        await asyncio.sleep(delay)
            raise last_exception
        return wrapper
    return decorator


class AsyncHeliusAPI:
    """Client async pour l'API Helius avec cache et rate limiting."""

    KNOWN_POOLS = {
        "BMABLBrnycGWBpGxMTKsKp75C7LgtCFpVkMhKZ84q5nw",
        "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
        "5quBtoiQqxF9Jv6KYKctB59NT3gtJD2Y65kdnB1Uev3h",
        "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
        "9W959DqEETiGZocYWCQPaJ6sBmUzgfxXfqGeTEdp3aQP",
        "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
        "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
        "JUP4Fb2cqiRUcaTHdrPC8h2gNsA2ETXiPDD33WcGuJB",
    }

    WSOL_MINT = "So11111111111111111111111111111111111111112"

    def __init__(
        self,
        api_key: str,
        cache: CacheManager = None,
        max_concurrent: int = 10,
        timeout: int = 30
    ):
        self.api_key = api_key
        self.base_url = f"https://mainnet.helius-rpc.com/?api-key={api_key}"
        self.api_url = "https://api.helius.xyz/v0"
        self.cache = cache or get_cache()
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self):
        """Context manager entry - crée la session HTTP."""
        self.session = aiohttp.ClientSession(
            timeout=self.timeout,
            headers={
                'Content-Type': 'application/json',
                'User-Agent': 'SolscanAnalyzer/3.0-async'
            }
        )
        return self

    async def __aexit__(self, *args):
        """Context manager exit - ferme la session HTTP."""
        if self.session:
            await self.session.close()

    async def _ensure_session(self):
        """Crée la session si elle n'existe pas."""
        if self.session is None:
            self.session = aiohttp.ClientSession(
                timeout=self.timeout,
                headers={
                    'Content-Type': 'application/json',
                    'User-Agent': 'SolscanAnalyzer/3.0-async'
                }
            )

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_sol_price(self) -> float:
        """Récupère le prix du SOL en USD (avec cache)."""
        cache_key = "sol_price"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        await self._ensure_session()
        async with self.semaphore:
            url = f"https://price.jup.ag/v6/price?ids={self.WSOL_MINT}"
            async with self.session.get(url) as response:
                data = await response.json()
                price = data.get("data", {}).get(self.WSOL_MINT, {}).get("price", 200)
                self.cache.set(cache_key, price, ttl=60)
                return price

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_token_price(self, token_address: str) -> Optional[dict]:
        """Récupère le prix d'un token (avec cache)."""
        cache_key = f"token_price:{token_address}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        await self._ensure_session()
        async with self.semaphore:
            try:
                url = f"https://price.jup.ag/v6/price?ids={token_address}"
                async with self.session.get(url) as response:
                    data = await response.json()
                    if data.get("data", {}).get(token_address):
                        price_data = data["data"][token_address]
                        sol_price = await self.get_sol_price()
                        result = {
                            "price_usd": price_data.get("price", 0),
                            "price_sol": price_data.get("price", 0) / sol_price if sol_price else 0,
                        }
                        self.cache.set(cache_key, result, ttl=30)
                        return result
            except Exception as e:
                print(f"   [Prix] Non disponible: {e}")
            return None

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_token_metadata(self, token_address: str) -> Optional[dict]:
        """Récupère les métadonnées d'un token (avec cache 24h)."""
        cache_key = f"token_metadata:{token_address}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        await self._ensure_session()
        async with self.semaphore:
            url = f"{self.api_url}/token-metadata?api-key={self.api_key}"
            async with self.session.post(url, json={"mintAccounts": [token_address]}) as response:
                response.raise_for_status()
                data = await response.json()
                if data and len(data) > 0:
                    self.cache.set(cache_key, data[0], ttl=86400)
                    return data[0]
                return None

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_asset(self, token_address: str) -> Optional[dict]:
        """Récupère les métadonnées via DAS API (meilleur pour pump.fun)."""
        cache_key = f"das_asset:{token_address}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        await self._ensure_session()
        async with self.semaphore:
            async with self.session.post(self.base_url, json={
                "jsonrpc": "2.0",
                "id": "helius-das",
                "method": "getAsset",
                "params": {"id": token_address}
            }) as response:
                response.raise_for_status()
                data = await response.json()
                result = data.get("result")
                if result:
                    self.cache.set(cache_key, result, ttl=86400)
                return result

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_token_holders(self, token_address: str, limit: int = 100) -> list[dict]:
        """Récupère les holders d'un token."""
        await self._ensure_session()
        async with self.semaphore:
            async with self.session.post(self.base_url, json={
                "jsonrpc": "2.0",
                "id": "helius-holders",
                "method": "getTokenAccounts",
                "params": {"mint": token_address, "limit": limit}
            }) as response:
                response.raise_for_status()
                data = await response.json()
                return data.get("result", {}).get("token_accounts", [])

    @async_retry(max_retries=3, base_delay=1.0)
    async def get_signatures_for_address(
        self,
        address: str,
        limit: int = 1000,
        before: str = None
    ) -> list[dict]:
        """Récupère les signatures de transactions pour une adresse."""
        await self._ensure_session()
        async with self.semaphore:
            params = {"limit": min(limit, 1000)}
            if before:
                params["before"] = before

            async with self.session.post(self.base_url, json={
                "jsonrpc": "2.0",
                "id": "helius",
                "method": "getSignaturesForAddress",
                "params": [address, params]
            }) as response:
                response.raise_for_status()
                data = await response.json()
                return data.get("result", [])

    @async_retry(max_retries=3, base_delay=2.0)
    async def parse_transactions(self, signatures: list[str]) -> list[dict]:
        """Parse les transactions (avec cache permanent pour les tx)."""
        if not signatures:
            return []

        # Vérifier le cache pour chaque signature
        results = []
        uncached_sigs = []

        for sig in signatures[:100]:
            cache_key = f"parsed_tx:{sig}"
            cached = self.cache.get(cache_key)
            if cached is not None:
                results.append(cached)
            else:
                uncached_sigs.append(sig)

        # Fetch les signatures non-cachées
        if uncached_sigs:
            await self._ensure_session()
            async with self.semaphore:
                url = f"{self.api_url}/transactions?api-key={self.api_key}"
                async with self.session.post(url, json={
                    "transactions": uncached_sigs
                }) as response:
                    response.raise_for_status()
                    new_results = await response.json()

                    # Cacher chaque transaction individuellement (permanent)
                    for tx in new_results:
                        sig = tx.get("signature")
                        if sig:
                            self.cache.set(f"parsed_tx:{sig}", tx, ttl=0)
                        results.append(tx)

        return results

    async def parse_transactions_parallel(
        self,
        signatures: list[str],
        batch_size: int = 100
    ) -> list[dict]:
        """Parse les transactions en parallèle avec asyncio.gather."""
        if not signatures:
            return []

        batches = [signatures[i:i+batch_size] for i in range(0, len(signatures), batch_size)]
        tasks = [self.parse_transactions(batch) for batch in batches]

        # Exécuter tous les batches en parallèle
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Combiner les résultats (ignorer les erreurs)
        all_results = []
        for batch_result in results:
            if isinstance(batch_result, Exception):
                print(f"   [Erreur batch] {batch_result}")
            else:
                all_results.extend(batch_result)

        return all_results

    async def get_all_signatures(
        self,
        address: str,
        max_signatures: int = 20000,
        progress_callback=None
    ) -> list[dict]:
        """Récupère toutes les signatures avec pagination async."""
        all_signatures = []
        before = None

        while len(all_signatures) < max_signatures:
            sigs = await self.get_signatures_for_address(address, limit=1000, before=before)

            if not sigs:
                break

            all_signatures.extend(sigs)

            if progress_callback:
                progress_callback(len(all_signatures))

            if len(sigs) < 1000:
                break

            before = sigs[-1]["signature"]
            await asyncio.sleep(0.1)  # Rate limiting léger

        return all_signatures

    async def get_token_info(self, token_address: str) -> dict:
        """Récupère toutes les infos d'un token en parallèle."""
        info = {
            "address": token_address,
            "name": "",
            "symbol": "",
            "decimals": 6,
            "price_usd": 0,
            "price_sol": 0,
            "holders": 0,
        }

        # Lancer les requêtes en parallèle
        tasks = [
            self.get_token_metadata(token_address),
            self.get_asset(token_address),
            self.get_token_price(token_address),
            self.get_token_holders(token_address, limit=1),
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)
        metadata, asset, price, holders = results

        # Traiter metadata
        if not isinstance(metadata, Exception) and metadata:
            onchain_meta = metadata.get("onChainMetadata") or {}
            onchain_data = (onchain_meta.get("metadata") or {}).get("data") or {}
            offchain = (metadata.get("offChainMetadata") or {}).get("metadata") or {}
            info["name"] = onchain_data.get("name") or offchain.get("name") or ""
            info["symbol"] = onchain_data.get("symbol") or offchain.get("symbol") or ""

        # Fallback sur DAS API
        if not info["name"] and not info["symbol"]:
            if not isinstance(asset, Exception) and asset:
                content = asset.get("content") or {}
                am = content.get("metadata") or {}
                info["name"] = am.get("name") or asset.get("name", "")
                info["symbol"] = am.get("symbol") or asset.get("symbol", "")

        # Prix
        if not isinstance(price, Exception) and price:
            info["price_usd"] = price.get("price_usd", 0)
            info["price_sol"] = price.get("price_sol", 0)

        # Holders
        if not isinstance(holders, Exception) and holders:
            info["holders"] = len(holders)

        return info

    def detect_pools_in_transactions(self, transactions: list[dict], token_address: str) -> set:
        """Détecte les pools utilisées pour un token."""
        pool_candidates = {}

        for tx in transactions:
            if tx.get("type") not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                continue

            token_transfers = tx.get("tokenTransfers", [])
            for transfer in token_transfers:
                if transfer.get("mint") == token_address:
                    from_addr = transfer.get("fromUserAccount", "")
                    to_addr = transfer.get("toUserAccount", "")

                    for addr in [from_addr, to_addr]:
                        if addr and len(addr) > 30:
                            pool_candidates[addr] = pool_candidates.get(addr, 0) + 1

        threshold = len(transactions) * 0.1
        detected_pools = {addr for addr, count in pool_candidates.items() if count > threshold}

        return detected_pools | self.KNOWN_POOLS


async def test_async_api(api_key: str, token_address: str):
    """Teste l'API async."""
    print("=" * 60)
    print("TEST ASYNC HELIUS API v3.0")
    print("=" * 60)

    async with AsyncHeliusAPI(api_key) as api:
        # Test prix SOL
        print("\n1. Prix SOL...")
        sol_price = await api.get_sol_price()
        print(f"   SOL = ${sol_price:.2f}")

        # Test infos token
        print("\n2. Infos token (requêtes parallèles)...")
        info = await api.get_token_info(token_address)
        print(f"   Name: {info['name']}")
        print(f"   Symbol: {info['symbol']}")
        print(f"   Prix: ${info['price_usd']:.6f}")

        # Test signatures
        print("\n3. Récupération signatures...")
        sigs = await api.get_signatures_for_address(token_address, limit=10)
        print(f"   {len(sigs)} signatures récupérées")

        # Test parsing parallèle
        if sigs:
            print("\n4. Parsing parallèle...")
            parsed = await api.parse_transactions_parallel([s["signature"] for s in sigs])
            print(f"   {len(parsed)} transactions parsées")

        # Stats cache
        print("\n5. Statistiques cache...")
        print(f"   {api.cache.stats()}")


if __name__ == "__main__":
    import sys

    API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

    if len(sys.argv) < 2:
        token = "DzvTt6hb9AGTsov7Tz2Fk9DfiKN1AfSMZgJMPYMnpump"
    else:
        token = sys.argv[1]

    asyncio.run(test_async_api(API_KEY, token))
