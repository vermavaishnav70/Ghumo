from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any

import httpx

from app.services.cache import (
    TTL_FX_RATES,
    TTL_OVERPASS_POIS,
    TTL_WEATHER_GEOCODE,
    TTLCache,
    make_cache_key,
)


DESTINATION_CURRENCY_MAP: dict[str, str] = {
    "india": "INR",
    "goa": "INR",
    "mumbai": "INR",
    "delhi": "INR",
    "new delhi": "INR",
    "bengaluru": "INR",
    "bangalore": "INR",
    "jaipur": "INR",
    "banaras": "INR",
    "varanasi": "INR",
    "kashi": "INR",
    "shillong": "INR",
    "manali": "INR",
    "kerala": "INR",
    "udaipur": "INR",
    "rishikesh": "INR",
    "agra": "INR",
    "ladakh": "INR",
    "chennai": "INR",
    "kolkata": "INR",
    "hyderabad": "INR",
    "pune": "INR",
    "ahmedabad": "INR",
    "kochi": "INR",
    "chandigarh": "INR",
    "lucknow": "INR",
    "patna": "INR",
    "indore": "INR",
    "surat": "INR",
    "nagpur": "INR",
    "bhopal": "INR",
    "guwahati": "INR",
    "dehradun": "INR",
    "amritsar": "INR",
    "usa": "USD",
    "united states": "USD",
    "new york": "USD",
    "san francisco": "USD",
    "los angeles": "USD",
    "chicago": "USD",
    "boston": "USD",
    "seattle": "USD",
    "miami": "USD",
    "dallas": "USD",
    "atlanta": "USD",
    "japan": "JPY",
    "kyoto": "JPY",
    "tokyo": "JPY",
    "osaka": "JPY",
    "sapporo": "JPY",
    "nara": "JPY",
    "hakone": "JPY",
    "portugal": "EUR",
    "lisbon": "EUR",
    "porto": "EUR",
    "france": "EUR",
    "paris": "EUR",
    "nice": "EUR",
    "italy": "EUR",
    "rome": "EUR",
    "venice": "EUR",
    "florence": "EUR",
    "milan": "EUR",
    "spain": "EUR",
    "barcelona": "EUR",
    "madrid": "EUR",
    "seville": "EUR",
    "netherlands": "EUR",
    "amsterdam": "EUR",
    "germany": "EUR",
    "berlin": "EUR",
    "munich": "EUR",
    "austria": "EUR",
    "vienna": "EUR",
    "greece": "EUR",
    "athens": "EUR",
    "santorini": "EUR",
    "ireland": "EUR",
    "dublin": "EUR",
    "belgium": "EUR",
    "brussels": "EUR",
    "uk": "GBP",
    "united kingdom": "GBP",
    "london": "GBP",
    "edinburgh": "GBP",
    "manchester": "GBP",
    "scotland": "GBP",
    "turkey": "TRY",
    "istanbul": "TRY",
    "cappadocia": "TRY",
    "antalya": "TRY",
    "switzerland": "CHF",
    "zurich": "CHF",
    "zermatt": "CHF",
    "geneva": "CHF",
    "lucerne": "CHF",
    "prague": "CZK",
    "thailand": "THB",
    "bangkok": "THB",
    "phuket": "THB",
    "chiang mai": "THB",
    "singapore": "SGD",
    "dubai": "AED",
    "abu dhabi": "AED",
    "uae": "AED",
    "peru": "PEN",
    "cusco": "PEN",
    "lima": "PEN",
    "machu picchu": "PEN",
    "bali": "IDR",
    "ubud": "IDR",
    "indonesia": "IDR",
    "hanoi": "VND",
    "ho chi minh": "VND",
    "vietnam": "VND",
    "seoul": "KRW",
    "busan": "KRW",
    "korea": "KRW",
    "sydney": "AUD",
    "melbourne": "AUD",
    "australia": "AUD",
    "toronto": "CAD",
    "vancouver": "CAD",
    "montreal": "CAD",
    "canada": "CAD",
    "marrakech": "MAD",
    "casablanca": "MAD",
    "morocco": "MAD",
    "cairo": "EGP",
    "egypt": "EGP",
    "reykjavik": "ISK",
    "iceland": "ISK",
    "oslo": "NOK",
    "stockholm": "SEK",
    "copenhagen": "DKK",
}


INDICATIVE_USD_FX_RATES: dict[str, float] = {
    "USD": 1.0,
    "INR": 85.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "JPY": 152.0,
    "TRY": 35.0,
    "CHF": 0.88,
    "CZK": 23.5,
    "THB": 34.5,
    "SGD": 1.34,
    "AED": 3.67,
    "PEN": 3.75,
    "IDR": 15900.0,
    "VND": 25400.0,
    "KRW": 1390.0,
    "AUD": 1.54,
    "CAD": 1.39,
    "MAD": 10.0,
    "EGP": 49.5,
    "ISK": 138.0,
    "NOK": 11.0,
    "SEK": 10.9,
    "DKK": 6.9,
}


IATA_CURRENCY_MAP: dict[str, str] = {
    "DEL": "INR",
    "BOM": "INR",
    "BLR": "INR",
    "HYD": "INR",
    "MAA": "INR",
    "CCU": "INR",
    "PNQ": "INR",
    "AMD": "INR",
    "COK": "INR",
    "GOI": "INR",
    "VNS": "INR",
    "JAI": "INR",
    "JFK": "USD",
    "EWR": "USD",
    "SFO": "USD",
    "LAX": "USD",
    "ORD": "USD",
    "BOS": "USD",
    "SEA": "USD",
    "MIA": "USD",
    "ATL": "USD",
    "LHR": "GBP",
    "LGW": "GBP",
    "MAN": "GBP",
    "EDI": "GBP",
    "CDG": "EUR",
    "ORY": "EUR",
    "FRA": "EUR",
    "MUC": "EUR",
    "AMS": "EUR",
    "MAD": "EUR",
    "BCN": "EUR",
    "FCO": "EUR",
    "LIS": "EUR",
    "DUB": "EUR",
    "NRT": "JPY",
    "HND": "JPY",
    "KIX": "JPY",
    "DXB": "AED",
    "AUH": "AED",
    "SIN": "SGD",
    "BKK": "THB",
    "IST": "TRY",
    "ZRH": "CHF",
    "SYD": "AUD",
    "MEL": "AUD",
    "YYZ": "CAD",
    "YVR": "CAD",
    "ICN": "KRW",
}


def lookup_place_currency(place: str | None) -> str | None:
    """Return ISO currency code for a known city/country/IATA code, or None if unrecognized."""
    raw_place = (place or "").strip()
    if not raw_place:
        return None
    for code_token in re.findall(r"\b[A-Z]{3}\b", raw_place):
        if code_token in IATA_CURRENCY_MAP:
            return IATA_CURRENCY_MAP[code_token]
    place_lower = raw_place.lower()
    if place_lower in DESTINATION_CURRENCY_MAP:
        return DESTINATION_CURRENCY_MAP[place_lower]
    for key, code in DESTINATION_CURRENCY_MAP.items():
        if re.search(rf"\b{re.escape(key)}\b", place_lower):
            return code
    return None


def resolve_trip_currency(
    *,
    origin: str | None = None,
    destination: str | None = None,
    user_currency: str | None = None,
    prompt: str | None = None,
) -> str:
    """Resolve trip display currency by priority:
    1. Explicit currency mentioned in prompt
    2. Departure city (origin) currency
    3. User's browsing country/locale currency
    4. Destination currency
    5. USD fallback
    """
    prompt_lower = (prompt or "").lower()
    symbol_hints = (
        ("INR", "₹"),
        ("EUR", "€"),
        ("GBP", "£"),
        ("JPY", "¥"),
    )
    for code, symbol in symbol_hints:
        if symbol in prompt_lower:
            return code

    word_hints = (
        ("INR", ("inr", "rupee", "rupees", "rs")),
        ("EUR", ("eur", "euro", "euros")),
        ("GBP", ("gbp", "pound", "pounds")),
        ("JPY", ("jpy", "yen")),
        ("USD", ("usd", "us dollar", "us dollars")),
    )
    for code, words in word_hints:
        if any(re.search(rf"\b{re.escape(w)}\b", prompt_lower) for w in words):
            return code

    origin_currency = lookup_place_currency(origin)
    if origin_currency:
        return origin_currency

    if user_currency:
        clean_user_cur = str(user_currency).strip().upper()
        if len(clean_user_cur) == 3 and clean_user_cur.isalpha():
            return clean_user_cur

    dest_currency = lookup_place_currency(destination)
    if dest_currency:
        return dest_currency

    return "USD"


def infer_destination_currency(
    destination: str | None,
    prompt: str | None = None,
) -> str:
    """Infer local ISO currency from explicit prompt hints or destination city/country."""
    return resolve_trip_currency(destination=destination, prompt=prompt)


@dataclass(frozen=True)
class OSMPlace:
    osm_id: str
    name: str
    category: str
    neighborhood: str | None = None
    lat: float | None = None
    lon: float | None = None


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
            try:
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

            try:
                fallback_res = await client.get(
                    f"https://open.er-api.com/v6/latest/{base_code}",
                )
                if fallback_res.status_code == 200:
                    fb_payload = fallback_res.json() or {}
                    fb_rates = fb_payload.get("rates") or {}
                    if target_code in fb_rates:
                        rate = float(fb_rates[target_code])
                        if cache is not None:
                            cache.set(
                                cache_key,
                                {"rate": rate, "fetched_at": now.isoformat()},
                                TTL_FX_RATES,
                            )
                        return rate, now, True
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    if base_code == "USD" and target_code in INDICATIVE_USD_FX_RATES:
        return INDICATIVE_USD_FX_RATES[target_code], None, False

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
        elem_lat = elem.get("lat")
        elem_lon = elem.get("lon")
        try:
            place_lat = float(elem_lat) if elem_lat is not None else lat
            place_lon = float(elem_lon) if elem_lon is not None else lon
        except (TypeError, ValueError):
            place_lat, place_lon = lat, lon
        places.append(
            OSMPlace(
                osm_id=f"osm:{elem.get('type', 'node')}/{elem.get('id', '')}",
                name=name[:140],
                category=tourism_cat,
                neighborhood=neighborhood[:100] if neighborhood else None,
                lat=place_lat,
                lon=place_lon,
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
                    "lat": p.lat,
                    "lon": p.lon,
                }
                for p in places
            ],
            TTL_OVERPASS_POIS,
        )

    return places
