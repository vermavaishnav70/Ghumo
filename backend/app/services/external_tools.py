from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from app.services.cache import (
    TTL_FX_RATES,
    TTL_OVERPASS_POIS,
    TTL_WEATHER_GEOCODE,
    TTLCache,
    make_cache_key,
)


@dataclass(frozen=True)
class OSMPlace:
    osm_id: str
    name: str
    category: str
    neighborhood: str | None = None


async def get_fx_rate(
    base: str = "USD",
    target: str = "USD",
    *,
    cache: TTLCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[float, datetime | None, bool]:
    """Fetch live daily FX rate from keyless Frankfurter API (with 24h TTL cache)."""
    base_code = (base or "USD").strip().upper()
    target_code = (target or "USD").strip().upper()
    now = datetime.now(tz=timezone.utc)

    if base_code == target_code:
        return 1.0, now, True

    cache_key = make_cache_key("fx", {"from": base_code, "to": target_code})
    if cache is not None:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and "rate" in cached:
            fetched_at = (
                datetime.fromisoformat(cached["fetched_at"])
                if cached.get("fetched_at")
                else now
            )
            return float(cached["rate"]), fetched_at, True

    client_kwargs: dict[str, Any] = {"timeout": 6.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            response = await client.get(
                "https://api.frankfurter.app/latest",
                params={"from": base_code, "to": target_code},
            )
        if response.status_code == 200:
            payload = response.json() or {}
            rates = payload.get("rates") or {}
            if target_code in rates:
                rate = float(rates[target_code])
                if cache is not None:
                    cache.set(
                        cache_key,
                        {"rate": rate, "fetched_at": now.isoformat()},
                        TTL_FX_RATES,
                    )
                return rate, now, True
    except Exception:  # noqa: BLE001
        pass

    return 1.0, None, False


async def discover_osm_places(
    destination: str,
    *,
    cache: TTLCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[OSMPlace]:
    """Query keyless Nominatim + Overpass (OpenStreetMap) for real local stays & POIs (no prices)."""
    dest_clean = destination.strip()
    if not dest_clean:
        return []

    places_key = make_cache_key("overpass_places", {"destination": dest_clean.lower()})
    if cache is not None:
        cached = cache.get(places_key)
        if isinstance(cached, list):
            return [OSMPlace(**item) for item in cached]

    client_kwargs: dict[str, Any] = {
        "timeout": 8.0,
        "headers": {"User-Agent": "WanderlustTripAgent/1.0 (free-tier-student-project)"},
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        geo_key = make_cache_key("nominatim_geo", {"destination": dest_clean.lower()})
        lat_lon: tuple[float, float] | None = None
        if cache is not None:
            cached_geo = cache.get(geo_key)
            if isinstance(cached_geo, dict) and "lat" in cached_geo and "lon" in cached_geo:
                lat_lon = (float(cached_geo["lat"]), float(cached_geo["lon"]))

        async with httpx.AsyncClient(**client_kwargs) as client:
            if lat_lon is None:
                nom_res = await client.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": dest_clean, "format": "json", "limit": 1},
                )
                if nom_res.status_code != 200:
                    return []
                nom_items = nom_res.json() or []
                if not nom_items:
                    return []
                lat_lon = (float(nom_items[0]["lat"]), float(nom_items[0]["lon"]))
                if cache is not None:
                    cache.set(
                        geo_key,
                        {"lat": lat_lon[0], "lon": lat_lon[1]},
                        TTL_WEATHER_GEOCODE,
                    )

            lat, lon = lat_lon
            overpass_query = (
                f"[out:json][timeout:6];"
                f"("
                f'node["tourism"~"^(hotel|hostel|guest_house|apartment)$"]["name"](around:4500,{lat},{lon});'
                f'node["tourism"~"^(attraction|museum)$"]["name"](around:4500,{lat},{lon});'
                f");"
                f"out body 12;"
            )
            op_res = await client.post(
                "https://overpass-api.de/api/interpreter",
                data={"data": overpass_query},
            )
            if op_res.status_code != 200:
                return []
            elements = (op_res.json() or {}).get("elements") or []
    except Exception:  # noqa: BLE001
        return []

    places: list[OSMPlace] = []
    seen_names: set[str] = set()
    for elem in elements:
        tags = elem.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())
        tourism_cat = str(tags.get("tourism") or "place")
        neighborhood = (
            str(tags.get("addr:suburb") or tags.get("addr:district") or tags.get("addr:street") or "").strip()
            or None
        )
        places.append(
            OSMPlace(
                osm_id=f"osm:{elem.get('type', 'node')}/{elem.get('id', '')}",
                name=name[:140],
                category=tourism_cat,
                neighborhood=neighborhood[:100] if neighborhood else None,
            )
        )

    if cache is not None and places:
        cache.set(
            places_key,
            [
                {
                    "osm_id": p.osm_id,
                    "name": p.name,
                    "category": p.category,
                    "neighborhood": p.neighborhood,
                }
                for p in places
            ],
            TTL_OVERPASS_POIS,
        )

    return places
