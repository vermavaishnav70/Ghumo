from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import httpx

from app.core.logging import get_logger, log_event

logger = get_logger("wanderlust.cache")

TTL_TAVILY = 86_400  # 24 hours
TTL_WEATHER_GEOCODE = 2_592_000  # 30 days
TTL_WEATHER_FORECAST = 21_600  # 6 hours
TTL_FX_RATES = 86_400  # 24 hours
TTL_OVERPASS_POIS = 604_800  # 7 days
TTL_DUFFEL_OFFERS = 900  # 15 minutes
TTL_PLAN_RESPONSE = 3_600  # 1 hour

_MAX_MEMORY_FALLBACK_ENTRIES = 512
_REDIS_BACKOFF_SECONDS = 30.0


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
    """Thread-safe TTL cache supporting Upstash Redis REST, SQLite, and in-memory storage.

    Backend priority:
      1. Upstash Redis REST (when both `upstash_url` and `upstash_token` are set),
         with bounded in-memory mirror and fail-open circuit breaker on outages.
      2. SQLite (when `db_path` is provided).
      3. In-memory dictionary.
    """

    def __init__(
        self,
        db_path: str | None = None,
        *,
        upstash_url: str | None = None,
        upstash_token: str | None = None,
        key_prefix: str = "wanderlust:",
        redis_timeout_s: float = 2.0,
        redis_backoff_s: float = _REDIS_BACKOFF_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._db_path = db_path
        self._upstash_url = (upstash_url or "").strip().rstrip("/") or None
        self._upstash_token = (upstash_token or "").strip() or None
        self._key_prefix = (key_prefix or "").strip()
        self._redis_backoff_s = max(float(redis_backoff_s), 0.0)

        self._lock = threading.Lock()
        self._memory: dict[str, _CacheEntry] = {}
        self._hits = 0
        self._misses = 0
        self._redis_errors = 0
        self._redis_backoff_until = 0.0
        self._conn: sqlite3.Connection | None = None
        self._redis_client: httpx.Client | None = None

        if self._upstash_url and self._upstash_token:
            client_kwargs: dict[str, Any] = {
                "timeout": max(float(redis_timeout_s), 0.2),
                "headers": {
                    "Authorization": f"Bearer {self._upstash_token}",
                    "Content-Type": "application/json",
                },
            }
            if transport is not None:
                client_kwargs["transport"] = transport
            self._redis_client = httpx.Client(**client_kwargs)
        elif db_path:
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

    @property
    def backend_name(self) -> str:
        if self._redis_client is not None:
            return "upstash_redis"
        if self._conn is not None:
            return "sqlite"
        return "memory"

    def _prefixed(self, key: str) -> str:
        return f"{self._key_prefix}{key}" if self._key_prefix else key

    def _memory_set_locked(self, key: str, value_json: str, expires_at: float) -> None:
        if len(self._memory) >= _MAX_MEMORY_FALLBACK_ENTRIES and key not in self._memory:
            now = time.time()
            expired = [k for k, v in self._memory.items() if v.expires_at <= now]
            for k in expired:
                self._memory.pop(k, None)
            if len(self._memory) >= _MAX_MEMORY_FALLBACK_ENTRIES:
                oldest_key = next(iter(self._memory))
                self._memory.pop(oldest_key, None)
        self._memory[key] = _CacheEntry(value_json=value_json, expires_at=expires_at)

    def _memory_get_locked(self, key: str, now: float) -> Any | None:
        entry = self._memory.get(key)
        if entry is None:
            return None
        if entry.expires_at <= now:
            self._memory.pop(key, None)
            return None
        return json.loads(entry.value_json)

    def _redis_command(self, command: list[Any]) -> tuple[bool, Any]:
        """Execute a single Upstash REST Redis command. Never raises."""
        assert self._redis_client is not None and self._upstash_url is not None
        now = time.time()
        with self._lock:
            if self._redis_backoff_until > now:
                return False, None

        try:
            response = self._redis_client.post(self._upstash_url, json=command)
            if response.status_code != 200:
                raise RuntimeError(f"Upstash HTTP {response.status_code}")
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("error"):
                raise RuntimeError(str(payload.get("error") if isinstance(payload, dict) else "Invalid Upstash payload"))
            with self._lock:
                self._redis_backoff_until = 0.0
            return True, payload.get("result")
        except Exception as error:  # noqa: BLE001
            with self._lock:
                self._redis_errors += 1
                self._redis_backoff_until = time.time() + self._redis_backoff_s
                err_count = self._redis_errors
            log_event(
                logger,
                "warning",
                "upstash_redis_error",
                command=str(command[0]) if command else "UNKNOWN",
                error_count=err_count,
                backoff_seconds=self._redis_backoff_s,
                detail=str(error)[:240],
            )
            return False, None

    def get(self, key: str) -> Any | None:
        now = time.time()
        if self._redis_client is not None:
            ok, raw_result = self._redis_command(["GET", self._prefixed(key)])
            if ok:
                if raw_result is None:
                    with self._lock:
                        self._misses += 1
                    return None
                try:
                    parsed = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
                except ValueError:
                    with self._lock:
                        self._misses += 1
                    return None
                with self._lock:
                    self._hits += 1
                return parsed

            # Fail open to local in-memory mirror when Upstash is unavailable
            with self._lock:
                fallback_val = self._memory_get_locked(key, now)
                if fallback_val is not None:
                    self._hits += 1
                    return fallback_val
                self._misses += 1
                return None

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

            val = self._memory_get_locked(key, now)
            if val is None:
                self._misses += 1
                return None
            self._hits += 1
            return val

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        expires_at = time.time() + float(ttl_seconds)
        value_json = json.dumps(value, sort_keys=True, default=str)

        if self._redis_client is not None:
            with self._lock:
                self._memory_set_locked(key, value_json, expires_at)
            self._redis_command(
                ["SET", self._prefixed(key), value_json, "EX", max(int(ttl_seconds), 1)]
            )
            return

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
                self._memory_set_locked(key, value_json, expires_at)

    def delete(self, key: str) -> None:
        if self._redis_client is not None:
            with self._lock:
                self._memory.pop(key, None)
            self._redis_command(["DEL", self._prefixed(key)])
            return

        with self._lock:
            if self._conn is not None:
                self._conn.execute("DELETE FROM ttl_cache WHERE cache_key = ?", (key,))
                self._conn.commit()
            else:
                self._memory.pop(key, None)

    def clear(self) -> None:
        if self._redis_client is not None:
            with self._lock:
                self._hits = 0
                self._misses = 0
                self._memory.clear()
            # Production-safe clear: only scan & delete keys belonging to our prefix (never FLUSHDB)
            if self._key_prefix:
                cursor = "0"
                for _ in range(25):
                    ok, res = self._redis_command(
                        ["SCAN", cursor, "MATCH", f"{self._key_prefix}*", "COUNT", 200]
                    )
                    if not ok or not isinstance(res, list) or len(res) < 2:
                        break
                    cursor = str(res[0])
                    keys = [str(k) for k in (res[1] or [])]
                    if keys:
                        self._redis_command(["DEL", *keys])
                    if cursor == "0":
                        break
            return

        with self._lock:
            self._hits = 0
            self._misses = 0
            if self._conn is not None:
                self._conn.execute("DELETE FROM ttl_cache")
                self._conn.commit()
            else:
                self._memory.clear()

    def stats(self) -> dict[str, Any]:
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
                "backend": self.backend_name,
                "degraded": bool(
                    self._redis_client is not None and self._redis_backoff_until > now
                ),
                "hits": self._hits,
                "misses": self._misses,
                "entries": entries,
                "redis_errors": self._redis_errors,
            }


_APP_CACHE_LOCK = threading.Lock()
_APP_CACHE_INSTANCE: TTLCache | None = None
_APP_CACHE_CONFIG_SIG: tuple[str | None, str | None, str | None, str, float] | None = None


def get_app_cache(
    db_path: str | None = None,
    *,
    upstash_url: str | None = None,
    upstash_token: str | None = None,
    key_prefix: str = "wanderlust:",
    redis_timeout_s: float = 2.0,
) -> TTLCache:
    """Return shared TTLCache instance, reinitializing if backend configuration changes."""
    global _APP_CACHE_INSTANCE, _APP_CACHE_CONFIG_SIG
    sig = (
        db_path,
        (upstash_url or "").strip().rstrip("/") or None,
        (upstash_token or "").strip() or None,
        (key_prefix or "").strip(),
        float(redis_timeout_s),
    )
    with _APP_CACHE_LOCK:
        if _APP_CACHE_INSTANCE is None or sig != _APP_CACHE_CONFIG_SIG:
            _APP_CACHE_CONFIG_SIG = sig
            _APP_CACHE_INSTANCE = TTLCache(
                db_path=db_path,
                upstash_url=upstash_url,
                upstash_token=upstash_token,
                key_prefix=key_prefix,
                redis_timeout_s=redis_timeout_s,
            )
        return _APP_CACHE_INSTANCE


def reset_app_cache(
    db_path: str | None = None,
    *,
    upstash_url: str | None = None,
    upstash_token: str | None = None,
    key_prefix: str = "wanderlust:",
    redis_timeout_s: float = 2.0,
) -> TTLCache:
    """Reset the shared TTLCache (useful in tests and CLI evals)."""
    global _APP_CACHE_INSTANCE, _APP_CACHE_CONFIG_SIG
    sig = (
        db_path,
        (upstash_url or "").strip().rstrip("/") or None,
        (upstash_token or "").strip() or None,
        (key_prefix or "").strip(),
        float(redis_timeout_s),
    )
    with _APP_CACHE_LOCK:
        _APP_CACHE_CONFIG_SIG = sig
        _APP_CACHE_INSTANCE = TTLCache(
            db_path=db_path,
            upstash_url=upstash_url,
            upstash_token=upstash_token,
            key_prefix=key_prefix,
            redis_timeout_s=redis_timeout_s,
        )
        return _APP_CACHE_INSTANCE
