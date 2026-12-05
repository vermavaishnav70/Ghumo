from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import threading
import time

import httpx
from supabase import Client, create_client
from supabase.client import ClientOptions
from supabase_auth.errors import (
    AuthApiError,
    AuthInvalidJwtError,
    AuthRetryableError,
    AuthSessionMissingError,
)

from app.core.logging import get_logger, log_event
from app.schemas.auth import AuthenticatedUser

logger = get_logger("wanderlust.auth")

DEFAULT_CACHE_TTL_S = 45.0
MAX_CACHE_ENTRIES = 512


@dataclass(frozen=True)
class AuthServiceError(Exception):
    user_message: str
    status_code: int


def _decode_jwt_exp(token: str) -> float | None:
    """Best-effort read of JWT exp claim strictly to cap in-memory cache TTL."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            return float(exp)
    except Exception:  # noqa: BLE001
        return None
    return None


def _is_transient_auth_error(error: Exception) -> bool:
    if isinstance(error, (AuthRetryableError, httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(error, AuthApiError):
        status_code = getattr(error, "status", None)
        if isinstance(status_code, int) and (status_code >= 500 or status_code == 429):
            return True
    return False


class SupabaseAuthService:
    def __init__(self, supabase_url: str | None, supabase_anon_key: str | None):
        self._supabase_url = (supabase_url or "").strip() or None
        self._supabase_anon_key = (supabase_anon_key or "").strip() or None
        self._client: Client | None = None
        self._lock = threading.Lock()
        self._token_cache: dict[str, tuple[float, AuthenticatedUser]] = {}

    @property
    def is_configured(self) -> bool:
        return bool(self._supabase_url and self._supabase_anon_key)

    def clear_cache(self) -> None:
        with self._lock:
            self._token_cache.clear()

    def _get_cached_user(self, token_hash: str) -> AuthenticatedUser | None:
        now = time.monotonic()
        with self._lock:
            entry = self._token_cache.get(token_hash)
            if entry is None:
                return None
            expires_at, user = entry
            if now >= expires_at:
                self._token_cache.pop(token_hash, None)
                return None
            return user

    def _cache_user(self, token_hash: str, token: str, user: AuthenticatedUser) -> None:
        ttl = DEFAULT_CACHE_TTL_S
        exp = _decode_jwt_exp(token)
        if exp is not None:
            remaining = exp - time.time() - 5.0
            if remaining <= 0:
                return
            ttl = min(DEFAULT_CACHE_TTL_S, remaining)
        with self._lock:
            if len(self._token_cache) >= MAX_CACHE_ENTRIES:
                oldest = next(iter(self._token_cache))
                self._token_cache.pop(oldest, None)
            self._token_cache[token_hash] = (time.monotonic() + ttl, user)

    def get_user_for_token(self, access_token: str) -> AuthenticatedUser:
        if not self.is_configured:
            raise AuthServiceError(
                user_message="Authentication is not configured on the backend.",
                status_code=503,
            )

        clean_token = str(access_token or "").strip()
        if clean_token.lower().startswith("bearer "):
            clean_token = clean_token[7:].strip()
        if not clean_token or clean_token.lower() in ("null", "undefined"):
            raise AuthServiceError(
                user_message="Your session is invalid or has expired.",
                status_code=401,
            )

        token_hash = hashlib.sha256(clean_token.encode("utf-8")).hexdigest()
        cached = self._get_cached_user(token_hash)
        if cached is not None:
            return cached

        last_error: Exception | None = None
        response = None
        for attempt in range(2):
            try:
                client = self._get_client()
                response = client.auth.get_user(clean_token)
                last_error = None
                break
            except (AuthInvalidJwtError, AuthSessionMissingError) as error:
                log_event(
                    logger,
                    "warning",
                    "supabase_auth_invalid_token",
                    error_type=type(error).__name__,
                    detail=str(error)[:200],
                )
                raise AuthServiceError(
                    user_message="Your session is invalid or has expired.",
                    status_code=401,
                ) from error
            except Exception as error:  # noqa: BLE001
                last_error = error
                if _is_transient_auth_error(error):
                    log_event(
                        logger,
                        "warning",
                        "supabase_auth_transient_error",
                        attempt=attempt + 1,
                        error_type=type(error).__name__,
                        status_code=getattr(error, "status", None),
                        detail=str(error)[:200],
                    )
                    if attempt == 0:
                        # Reset client in case of stale pooled connection and retry once
                        with self._lock:
                            self._client = None
                        time.sleep(0.15)
                        continue
                    raise AuthServiceError(
                        user_message="Authentication service is temporarily unavailable. Please try again.",
                        status_code=503,
                    ) from error

                status_code = getattr(error, "status", None)
                log_event(
                    logger,
                    "warning",
                    "supabase_auth_rejected",
                    error_type=type(error).__name__,
                    status_code=status_code,
                    detail=str(error)[:200],
                )
                raise AuthServiceError(
                    user_message="Your session is invalid or has expired.",
                    status_code=401,
                ) from error

        if last_error is not None or response is None:
            raise AuthServiceError(
                user_message="Authentication service is temporarily unavailable. Please try again.",
                status_code=503,
            )

        user = getattr(response, "user", None)
        if not user or not getattr(user, "id", None):
            raise AuthServiceError(
                user_message="Your session is invalid or has expired.",
                status_code=401,
            )

        authenticated = AuthenticatedUser(
            id=str(user.id),
            email=getattr(user, "email", None),
        )
        self._cache_user(token_hash, clean_token, authenticated)
        return authenticated

    def _get_client(self) -> Client:
        with self._lock:
            if self._client is None:
                self._client = self._create_client()
            return self._client

    def _create_client(self) -> Client:
        return create_client(
            self._supabase_url,
            self._supabase_anon_key,
            options=ClientOptions(
                auto_refresh_token=False,
                persist_session=False,
            ),
        )
