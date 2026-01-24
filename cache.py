#!/usr/bin/env python3
"""
Cache Manager - Système de cache multi-niveau pour Solscan
- Niveau 1: In-memory LRU (rapide, limité)
- Niveau 2: Redis (persistant, partagé) - optionnel
"""

import json
import time
import hashlib
from typing import Any, Optional, Callable
from functools import wraps
from collections import OrderedDict
from threading import Lock

try:
    import redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False


class LRUCache:
    """Cache LRU thread-safe en mémoire."""

    def __init__(self, max_size: int = 1000):
        self.max_size = max_size
        self.cache: OrderedDict = OrderedDict()
        self.ttl: dict[str, float] = {}
        self.lock = Lock()

    def get(self, key: str) -> Optional[Any]:
        """Récupère une valeur du cache."""
        with self.lock:
            if key not in self.cache:
                return None

            # Vérifier TTL
            if key in self.ttl and time.time() > self.ttl[key]:
                del self.cache[key]
                del self.ttl[key]
                return None

            # Déplacer en fin (récemment utilisé)
            self.cache.move_to_end(key)
            return self.cache[key]

    def set(self, key: str, value: Any, ttl: int = 0):
        """Stocke une valeur dans le cache."""
        with self.lock:
            # Supprimer si existe déjà
            if key in self.cache:
                del self.cache[key]

            # Éviction LRU si plein
            while len(self.cache) >= self.max_size:
                oldest_key = next(iter(self.cache))
                del self.cache[oldest_key]
                self.ttl.pop(oldest_key, None)

            self.cache[key] = value
            if ttl > 0:
                self.ttl[key] = time.time() + ttl

    def delete(self, key: str):
        """Supprime une clé du cache."""
        with self.lock:
            self.cache.pop(key, None)
            self.ttl.pop(key, None)

    def clear(self):
        """Vide le cache."""
        with self.lock:
            self.cache.clear()
            self.ttl.clear()

    def stats(self) -> dict:
        """Retourne les statistiques du cache."""
        with self.lock:
            return {
                'size': len(self.cache),
                'max_size': self.max_size,
                'keys': list(self.cache.keys())[:10]  # 10 premières clés
            }


class CacheManager:
    """Gestionnaire de cache multi-niveau."""

    # TTL par défaut par type de données (en secondes)
    DEFAULT_TTL = {
        'sol_price': 60,        # Prix SOL: 1 minute
        'token_price': 30,      # Prix token: 30 secondes
        'token_metadata': 86400,  # Metadata: 24 heures
        'signatures': 300,      # Signatures: 5 minutes
        'parsed_tx': 0,         # Transactions parsées: permanent (immutable)
        'default': 300          # Par défaut: 5 minutes
    }

    def __init__(self, redis_url: str = None, memory_max_size: int = 5000):
        """
        Initialise le cache manager.

        Args:
            redis_url: URL Redis (ex: redis://localhost:6379/0)
            memory_max_size: Taille max du cache mémoire
        """
        # Niveau 1: Cache mémoire
        self.memory = LRUCache(max_size=memory_max_size)

        # Niveau 2: Redis (optionnel)
        self.redis = None
        if redis_url and REDIS_AVAILABLE:
            try:
                self.redis = redis.Redis.from_url(redis_url, decode_responses=True)
                self.redis.ping()
                print(f"   [Cache] Redis connecté: {redis_url}")
            except Exception as e:
                print(f"   [Cache] Redis non disponible: {e}")
                self.redis = None

        # Statistiques
        self.hits = 0
        self.misses = 0

    def _make_key(self, prefix: str, *args, **kwargs) -> str:
        """Génère une clé de cache unique."""
        key_data = f"{prefix}:{args}:{sorted(kwargs.items())}"
        return hashlib.md5(key_data.encode()).hexdigest()

    def get(self, key: str) -> Optional[Any]:
        """Récupère une valeur du cache (mémoire puis Redis)."""
        # Niveau 1: Mémoire
        value = self.memory.get(key)
        if value is not None:
            self.hits += 1
            return value

        # Niveau 2: Redis
        if self.redis:
            try:
                data = self.redis.get(f"solscan:{key}")
                if data:
                    value = json.loads(data)
                    # Populer le cache mémoire
                    self.memory.set(key, value, ttl=60)
                    self.hits += 1
                    return value
            except Exception:
                pass

        self.misses += 1
        return None

    def set(self, key: str, value: Any, ttl: int = 300):
        """Stocke une valeur dans le cache."""
        # Niveau 1: Mémoire
        self.memory.set(key, value, ttl=ttl)

        # Niveau 2: Redis
        if self.redis:
            try:
                data = json.dumps(value)
                if ttl > 0:
                    self.redis.setex(f"solscan:{key}", ttl, data)
                else:
                    self.redis.set(f"solscan:{key}", data)
            except Exception:
                pass

    def delete(self, key: str):
        """Supprime une clé du cache."""
        self.memory.delete(key)
        if self.redis:
            try:
                self.redis.delete(f"solscan:{key}")
            except Exception:
                pass

    def invalidate_pattern(self, pattern: str):
        """Invalide toutes les clés correspondant à un pattern."""
        if self.redis:
            try:
                keys = self.redis.keys(f"solscan:{pattern}")
                if keys:
                    self.redis.delete(*keys)
            except Exception:
                pass
        # Pour le cache mémoire, on vide tout (simplifié)
        self.memory.clear()

    def get_ttl(self, data_type: str) -> int:
        """Retourne le TTL pour un type de données."""
        return self.DEFAULT_TTL.get(data_type, self.DEFAULT_TTL['default'])

    def stats(self) -> dict:
        """Retourne les statistiques du cache."""
        total = self.hits + self.misses
        hit_rate = (self.hits / total * 100) if total > 0 else 0
        return {
            'hits': self.hits,
            'misses': self.misses,
            'hit_rate': f"{hit_rate:.1f}%",
            'memory': self.memory.stats(),
            'redis_connected': self.redis is not None
        }


def cached(cache: CacheManager, prefix: str, ttl: int = None, skip_self: bool = True):
    """
    Décorateur pour mettre en cache le résultat d'une fonction.

    Usage:
        @cached(cache_manager, 'sol_price', ttl=60)
        def get_sol_price(self):
            ...

        @cached(cache_manager, 'compute', ttl=60, skip_self=False)
        def compute(x):
            ...
    """
    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Générer la clé de cache
            # Exclure 'self' des args pour la clé (si c'est une méthode)
            if skip_self and args and hasattr(args[0], func.__name__):
                cache_args = args[1:]
            else:
                cache_args = args
            key = cache._make_key(prefix, *cache_args, **kwargs)

            # Vérifier le cache
            result = cache.get(key)
            if result is not None:
                return result

            # Appeler la fonction
            result = func(*args, **kwargs)

            # Stocker dans le cache
            actual_ttl = ttl if ttl is not None else cache.get_ttl(prefix)
            cache.set(key, result, ttl=actual_ttl)

            return result
        return wrapper
    return decorator


def async_cached(cache: CacheManager, prefix: str, ttl: int = None):
    """
    Décorateur async pour mettre en cache le résultat d'une fonction async.

    Usage:
        @async_cached(cache_manager, 'sol_price', ttl=60)
        async def get_sol_price(self):
            ...
    """
    def decorator(func: Callable):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Générer la clé de cache
            cache_args = args[1:] if args and hasattr(args[0], '__class__') else args
            key = cache._make_key(prefix, *cache_args, **kwargs)

            # Vérifier le cache
            result = cache.get(key)
            if result is not None:
                return result

            # Appeler la fonction async
            result = await func(*args, **kwargs)

            # Stocker dans le cache
            actual_ttl = ttl if ttl is not None else cache.get_ttl(prefix)
            cache.set(key, result, ttl=actual_ttl)

            return result
        return wrapper
    return decorator


# Instance globale (singleton)
_cache_instance: Optional[CacheManager] = None


def get_cache(redis_url: str = None) -> CacheManager:
    """Retourne l'instance singleton du cache."""
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = CacheManager(redis_url=redis_url)
    return _cache_instance


if __name__ == "__main__":
    # Test du cache
    print("=" * 60)
    print("TEST CACHE MANAGER")
    print("=" * 60)

    cache = CacheManager()

    # Test set/get
    print("\n1. Test set/get basique...")
    cache.set("test_key", {"value": 123}, ttl=10)
    result = cache.get("test_key")
    print(f"   Set: {{'value': 123}}, Get: {result}")
    assert result == {"value": 123}, "Test basique échoué!"

    # Test TTL
    print("\n2. Test TTL...")
    cache.set("ttl_key", "expire_soon", ttl=1)
    print(f"   Avant expiration: {cache.get('ttl_key')}")
    time.sleep(1.5)
    print(f"   Après expiration: {cache.get('ttl_key')}")

    # Test LRU
    print("\n3. Test LRU eviction...")
    small_cache = LRUCache(max_size=3)
    small_cache.set("a", 1)
    small_cache.set("b", 2)
    small_cache.set("c", 3)
    small_cache.set("d", 4)  # 'a' devrait être évincé
    print(f"   Cache contient: {list(small_cache.cache.keys())}")
    assert "a" not in small_cache.cache, "LRU eviction échouée!"

    # Test stats
    print("\n4. Statistiques...")
    cache.get("test_key")  # Hit
    cache.get("nonexistent")  # Miss
    print(f"   {cache.stats()}")

    # Test décorateur
    print("\n5. Test décorateur @cached...")

    call_count = 0

    @cached(cache, 'test_func', ttl=60, skip_self=False)
    def expensive_function(x):
        global call_count
        call_count += 1
        return x * 2

    result1 = expensive_function(5)
    result2 = expensive_function(5)  # Devrait utiliser le cache
    result3 = expensive_function(10)  # Nouvelle valeur

    print(f"   Appels réels: {call_count}, Résultats: {result1}, {result2}, {result3}")
    assert call_count == 2, "Le cache devrait éviter l'appel répété!"

    print("\n" + "=" * 60)
    print("TOUS LES TESTS PASSÉS!")
    print("=" * 60)
