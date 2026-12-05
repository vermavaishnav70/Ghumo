from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
import re
import time
from typing import Any

import httpx

from app.core.logging import get_logger, log_event

logger = get_logger("wanderlust.geocode_service")

USER_AGENT = "WanderlustTripPlanner/1.0 (https://wanderlust.local; moodboard-route-map)"
DEFAULT_CACHE_PATH = Path("/tmp/wanderlust_geocode_cache.json")
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OPEN_METEO_GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
DEFAULT_VIEWBOX_KM = 60.0

_MEM_CACHE: dict[str, dict[str, Any] | None] = {}
_DISK_LOADED: set[str] = set()
_LAST_REQUEST_TS: float = 0.0
_LOOP_LOCKS: dict[int, asyncio.Lock] = {}

_COMPOUND_SPLIT_RE = re.compile(r"\s*(?:&|/|–|—|\s-\s|\band\b|\()\s*", re.IGNORECASE)


def _get_politeness_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    lock = _LOOP_LOCKS.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_LOCKS[loop_id] = lock
    return lock


def clear_geocode_cache() -> None:
    """Clear in-memory geocode cache and rate-limit timestamp (used in tests)."""
    global _LAST_REQUEST_TS
    _MEM_CACHE.clear()
    _DISK_LOADED.clear()
    _LAST_REQUEST_TS = 0.0


def _load_disk_cache(cache_path: Path) -> None:
    key = str(cache_path)
    if key in _DISK_LOADED:
        return
    _DISK_LOADED.add(key)
    try:
        if cache_path.exists():
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k not in _MEM_CACHE:
                        _MEM_CACHE[k] = v
    except Exception:  # noqa: BLE001
        pass


def _save_disk_cache(cache_path: Path) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        items = list(_MEM_CACHE.items())[-1500:]
        cache_path.write_text(json.dumps(dict(items)), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _compute_viewbox(lat: float, lon: float, radius_km: float = DEFAULT_VIEWBOX_KM) -> str:
    delta_lat = radius_km / 111.0
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    delta_lon = radius_km / (111.0 * cos_lat)
    left = max(-180.0, lon - delta_lon)
    right = min(180.0, lon + delta_lon)
    top = min(90.0, lat + delta_lat)
    bottom = max(-90.0, lat - delta_lat)
    return f"{left:.5f},{top:.5f},{right:.5f},{bottom:.5f}"


def _extract_area(hit: dict[str, Any]) -> str | None:
    address = hit.get("address") or {}
    for key in ("neighbourhood", "suburb", "city_district", "quarter", "city", "town", "village"):
        val = address.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:120]
    display_name = str(hit.get("display_name") or "")
    parts = [p.strip() for p in display_name.split(",") if p.strip()]
    if len(parts) >= 2:
        return parts[1][:120]
    return None


def _candidate_variants(clean_q: str) -> list[str]:
    """Generate fallback landmark names for compound titles like 'Nanzen-ji & Philosopher's Path'."""
    variants = [clean_q]
    parts = [p.strip(" ,.-)") for p in _COMPOUND_SPLIT_RE.split(clean_q) if p and len(p.strip()) >= 3]
    for part in parts[:2]:
        if part.lower() != clean_q.lower() and part not in variants:
            variants.append(part)
    return variants


async def _nominatim_query(
    client: httpx.AsyncClient,
    params: dict[str, Any],
    *,
    min_interval_s: float = 1.0,
) -> list[dict[str, Any]]:
    global _LAST_REQUEST_TS
    lock = _get_politeness_lock()
    async with lock:
        if min_interval_s > 0 and _LAST_REQUEST_TS > 0:
            elapsed = time.monotonic() - _LAST_REQUEST_TS
            remaining = min_interval_s - elapsed
            if remaining > 0:
                await asyncio.sleep(remaining)
        _LAST_REQUEST_TS = time.monotonic()
        res = await client.get(
            NOMINATIM_URL,
            params=params,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
    if res.status_code != 200:
        return []
    data = res.json()
    return data if isinstance(data, list) else []


async def _open_meteo_city_fallback(
    client: httpx.AsyncClient,
    query: str,
) -> dict[str, Any] | None:
    try:
        res = await client.get(
            OPEN_METEO_GEO_URL,
            params={"name": query, "count": 1, "language": "en", "format": "json"},
            headers={"User-Agent": USER_AGENT},
        )
        if res.status_code != 200:
            return None
        results = (res.json() or {}).get("results") or []
        if not results:
            return None
        top = results[0]
        return {
            "name": query,
            "lat": round(float(top["latitude"]), 6),
            "lon": round(float(top["longitude"]), 6),
            "area": str(top.get("admin1") or top.get("country") or "")[:120] or None,
        }
    except Exception:  # noqa: BLE001
        return None


async def _resolve_single(
    client: httpx.AsyncClient,
    query: str,
    *,
    near: str | None = None,
    viewbox: str | None = None,
    min_interval_s: float = 1.0,
    cache_path: Path = DEFAULT_CACHE_PATH,
    use_cache: bool = True,
    allow_city_fallback: bool = False,
) -> dict[str, Any] | None:
    clean_q = " ".join(str(query or "").split()).strip()
    if not clean_q:
        return None
    cache_key = f"{clean_q.lower()}|{(near or '').strip().lower()}"
    if use_cache and cache_key in _MEM_CACHE:
        return _MEM_CACHE[cache_key]

    hits: list[dict[str, Any]] = []
    variants = _candidate_variants(clean_q)
    try:
        for variant in variants:
            if viewbox:
                hits = await _nominatim_query(
                    client,
                    {
                        "q": variant,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "limit": 1,
                        "viewbox": viewbox,
                        "bounded": 1,
                    },
                    min_interval_s=min_interval_s,
                )
            if not hits:
                fallback_q = (
                    f"{variant}, {near}"
                    if near and near.lower() not in variant.lower()
                    else variant
                )
                hits = await _nominatim_query(
                    client,
                    {
                        "q": fallback_q,
                        "format": "jsonv2",
                        "addressdetails": 1,
                        "limit": 1,
                    },
                    min_interval_s=min_interval_s,
                )
            if hits:
                break
    except Exception as error:  # noqa: BLE001
        log_event(
            logger,
            "warning",
            "nominatim_lookup_failed",
            query=clean_q[:80],
            detail=str(error)[:160],
        )

    if not hits:
        if allow_city_fallback:
            om_pt = await _open_meteo_city_fallback(client, clean_q)
            if om_pt is not None:
                if use_cache:
                    _MEM_CACHE[cache_key] = om_pt
                    _save_disk_cache(cache_path)
                return om_pt
        return None

    top = hits[0]
    try:
        point = {
            "name": clean_q,
            "lat": round(float(top["lat"]), 6),
            "lon": round(float(top["lon"]), 6),
            "area": _extract_area(top),
        }
    except (KeyError, TypeError, ValueError):
        return None

    if use_cache:
        _MEM_CACHE[cache_key] = point
        _save_disk_cache(cache_path)
    return point


async def geocode_places(
    names: list[str],
    near: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    min_interval_s: float = 1.0,
    timeout_s: float = 6.0,
    cache_path: Path | None = None,
    use_cache: bool = True,
) -> list[dict[str, Any]]:
    """Geocode a list of place names via OpenStreetMap Nominatim with bounded city viewbox."""
    effective_cache = cache_path or DEFAULT_CACHE_PATH
    if use_cache:
        _load_disk_cache(effective_cache)

    cleaned_names: list[str] = []
    seen: set[str] = set()
    for raw in names[:15]:
        clean = " ".join(str(raw or "").split()).strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            cleaned_names.append(clean)

    if not cleaned_names:
        return []

    clean_near = " ".join(str(near or "").split()).strip() or None
    client_kwargs: dict[str, Any] = {"timeout": timeout_s, "follow_redirects": True}
    if transport is not None:
        client_kwargs["transport"] = transport

    points: list[dict[str, Any]] = []
    async with httpx.AsyncClient(**client_kwargs) as client:
        viewbox: str | None = None
        if clean_near:
            anchor = await _resolve_single(
                client,
                clean_near,
                near=None,
                viewbox=None,
                min_interval_s=min_interval_s,
                cache_path=effective_cache,
                use_cache=use_cache,
                allow_city_fallback=True,
            )
            if anchor is not None:
                viewbox = _compute_viewbox(anchor["lat"], anchor["lon"], DEFAULT_VIEWBOX_KM)

        for name in cleaned_names:
            pt = await _resolve_single(
                client,
                name,
                near=clean_near,
                viewbox=viewbox,
                min_interval_s=min_interval_s,
                cache_path=effective_cache,
                use_cache=use_cache,
                allow_city_fallback=(clean_near is None),
            )
            if pt is not None:
                points.append(
                    {
                        "name": name,
                        "lat": pt["lat"],
                        "lon": pt["lon"],
                        "area": pt.get("area"),
                    }
                )

    return points
