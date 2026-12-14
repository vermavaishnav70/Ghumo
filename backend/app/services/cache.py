from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

TTL_TAVILY = 86_400  # 24 hours
TTL_WEATHER_GEOCODE = 2_592_000  # 30 days
TTL_WEATHER_FORECAST = 21_600  # 6 hours
TTL_FX_RATES = 86_400  # 24 hours
TTL_OVERPASS_POIS = 604_800  # 7 days
TTL_DUFFEL_OFFERS = 900  # 15 minutes
TTL_PLAN_RESPONSE = 3_600  # 1 hour


def make_cache_key(namespace: str, payload: Any) -> str:
    """Create a deterministic SHA-256 cache key across dicts/lists/primitives."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(f"{namespace}:{serialized}".encode("utf-8")).hexdigest()
    return f"{namespace}:{digest[:32]}"


@dataclass
class _CacheEntry:
    value_json: str
    expires_at: float


class TTLCache:
    """Thread-safe TTL cache supporting in-memory storage and optional SQLite backing."""

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._memory: dict[str, _CacheEntry] = {}
        self._hits = 0
        self._misses = 0
        self._conn: sqlite3.Connection | None = None

        if db_path:
            if db_path != ":memory:":
                Path(db_path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ttl_cache (
                    cache_key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def get(self, key: str) -> Any | None:
        now = time.time()
        with self._lock:
            if self._conn is not None:
                row = self._conn.execute(
                    "SELECT value_json, expires_at FROM ttl_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    self._misses += 1
                    return None
                value_json, expires_at = row
                if expires_at <= now:
                    self._conn.execute("DELETE FROM ttl_cache WHERE cache_key = ?", (key,))
                    self._conn.commit()
                    self._misses += 1
                    return None
                self._hits += 1
                return json.loads(value_json)

            entry = self._memory.get(key)
            if entry is None:
                self._misses += 1
                return None
            if entry.expires_at <= now:
                self._memory.pop(key, None)
                self._misses += 1
                return None
            self._hits += 1
            return json.loads(entry.value_json)

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        expires_at = time.time() + float(ttl_seconds)
        value_json = json.dumps(value, sort_keys=True, default=str)
        with self._lock:
            if self._conn is not None:
                self._conn.execute(
                    """
                    INSERT INTO ttl_cache (cache_key, value_json, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        value_json = excluded.value_json,
                        expires_at = excluded.expires_at
                    """,
                    (key, value_json, expires_at),
                )
                self._conn.commit()
            else:
                self._memory[key] = _CacheEntry(value_json=value_json, expires_at=expires_at)

    def delete(self, key: str) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.execute("DELETE FROM ttl_cache WHERE cache_key = ?", (key,))
                self._conn.commit()
            else:
                self._memory.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._hits = 0
            self._misses = 0
            if self._conn is not None:
                self._conn.execute("DELETE FROM ttl_cache")
                self._conn.commit()
            else:
                self._memory.clear()

    def stats(self) -> dict[str, int]:
        now = time.time()
        with self._lock:
            if self._conn is not None:
                self._conn.execute("DELETE FROM ttl_cache WHERE expires_at <= ?", (now,))
                self._conn.commit()
                count_row = self._conn.execute("SELECT COUNT(*) FROM ttl_cache").fetchone()
                entries = int(count_row[0]) if count_row else 0
            else:
                expired = [k for k, v in self._memory.items() if v.expires_at <= now]
                for k in expired:
                    self._memory.pop(k, None)
                entries = len(self._memory)
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": entries,
            }


_APP_CACHE_LOCK = threading.Lock()
_APP_CACHE_INSTANCE: TTLCache | None = None
_APP_CACHE_PATH: str | None = None


def get_app_cache(db_path: str | None = None) -> TTLCache:
    """Return shared TTLCache instance, reinitializing if db_path changes."""
    global _APP_CACHE_INSTANCE, _APP_CACHE_PATH
    with _APP_CACHE_LOCK:
        if _APP_CACHE_INSTANCE is None or (db_path is not None and db_path != _APP_CACHE_PATH):
            _APP_CACHE_PATH = db_path
            _APP_CACHE_INSTANCE = TTLCache(db_path=db_path)
        return _APP_CACHE_INSTANCE


def reset_app_cache(db_path: str | None = None) -> TTLCache:
    """Reset the shared TTLCache (useful in tests and CLI evals)."""
    global _APP_CACHE_INSTANCE, _APP_CACHE_PATH
    with _APP_CACHE_LOCK:
        _APP_CACHE_PATH = db_path
        _APP_CACHE_INSTANCE = TTLCache(db_path=db_path)
        return _APP_CACHE_INSTANCE
