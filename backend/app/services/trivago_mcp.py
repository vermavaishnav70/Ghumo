from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import re
from typing import Any
from urllib.parse import quote_plus

import httpx

from app.schemas.trips import StayOption, TripPlanRequest
from app.services.cache import TTL_DUFFEL_OFFERS, TTLCache, make_cache_key
from app.services.external_tools import lookup_place_currency

TTL_GEOCODE = 86400
TRIVAGO_MCP_URL = "https://mcp.trivago.com/mcp"
OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

_CURRENCY_TO_COUNTRY_CODE: dict[str, str] = {
    "INR": "IN",
    "JPY": "JP",
    "THB": "TH",
    "IDR": "ID",
    "VND": "VN",
    "SGD": "SG",
    "AED": "AE",
    "GBP": "GB",
    "AUD": "AU",
    "KRW": "KR",
    "CHF": "CH",
    "TRY": "TR",
    "EGP": "EG",
    "MAD": "MA",
    "ISK": "IS",
    "MXN": "MX",
    "BRL": "BR",
    "CAD": "CA",
    "NZD": "NZ",
    "MYR": "MY",
    "PHP": "PH",
    "LKR": "LK",
}

_KNOWN_DESTINATION_COORDS: dict[str, tuple[float, float]] = {
    "goa": (15.4909, 73.8278),
    "bali": (-8.4095, 115.1889),
    "kerala": (9.9312, 76.2673),
    "ladakh": (34.1526, 77.5771),
    "kashmir": (34.0837, 74.7973),
    "sikkim": (27.3389, 88.6065),
    "coorg": (12.3375, 75.8069),
    "andaman": (11.6234, 92.7265),
    "amalfi coast": (40.6333, 14.6029),
    "santorini": (36.3932, 25.4615),
    "maldives": (4.1755, 73.5093),
    "phuket": (7.8804, 98.3923),
}

_PRICE_NUM_RE = re.compile(r"[\d,]+(?:\.\d+)?")


def _parse_usd_int(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, (int, float)):
        return max(0, int(round(raw)))
    match = _PRICE_NUM_RE.search(str(raw))
    if not match:
        return 0
    try:
        return max(0, int(round(float(match.group(0).replace(",", "")))))
    except ValueError:
        return 0


def _parse_rating_out_of_5(raw_review: Any, raw_stars: Any) -> float:
    for val, scale in ((raw_review, 2.0), (raw_stars, 1.0)):
        if val is None:
            continue
        try:
            num = float(str(val).strip())
            if num <= 0:
                continue
            if num > 5.0:
                return round(min(5.0, num / scale), 1)
            return round(min(5.0, num), 1)
        except ValueError:
            continue
    return 4.4


async def geocode_destination(
    destination: str,
    *,
    cache: TTLCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[float, float] | None:
    """Resolve a city/destination name to (latitude, longitude) using Open-Meteo geocoding."""
    clean = destination.strip()
    if not clean:
        return None

    clean_lower = clean.lower()
    if clean_lower in _KNOWN_DESTINATION_COORDS:
        return _KNOWN_DESTINATION_COORDS[clean_lower]

    cache_key = make_cache_key("trivago_geo_v2", {"q": clean_lower})
    if cache is not None:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and "lat" in cached and "lon" in cached:
            return float(cached["lat"]), float(cached["lon"])

    expected_country = _CURRENCY_TO_COUNTRY_CODE.get(
        lookup_place_currency(clean) or ""
    )

    kwargs: dict[str, Any] = {"timeout": 6.0}
    if transport is not None:
        kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(
                OPEN_METEO_GEOCODE_URL,
                params={"name": clean, "count": 10, "language": "en", "format": "json"},
            )
            if resp.status_code != 200:
                return None
            results = (resp.json() or {}).get("results") or []
            if not results:
                return None
            candidates = results
            if expected_country:
                country_matches = [
                    r for r in results
                    if str(r.get("country_code") or "").upper() == expected_country
                ]
                if country_matches:
                    candidates = country_matches
            best = max(candidates, key=lambda r: int(r.get("population") or 0))
            lat = float(best["latitude"])
            lon = float(best["longitude"])
            if cache is not None:
                cache.set(cache_key, {"lat": lat, "lon": lon}, ttl_seconds=TTL_GEOCODE)
            return lat, lon
    except Exception:
        return None


def _extract_trivago_hotels(mcp_payload: dict[str, Any]) -> list[dict[str, Any]]:
    content = (mcp_payload.get("result") or {}).get("content") or []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = str(block.get("text") or "")
        brace_idx = text.find("{")
        if brace_idx < 0:
            continue
        try:
            outer = json.loads(text[brace_idx:])
        except json.JSONDecodeError:
            continue
        output = outer.get("output")
        if isinstance(output, str):
            try:
                parsed = json.loads(output)
                if isinstance(parsed, list):
                    return [h for h in parsed if isinstance(h, dict)]
            except json.JSONDecodeError:
                continue
        elif isinstance(output, list):
            return [h for h in output if isinstance(h, dict)]
    return []


def _select_budget_stays(stays: list[StayOption], budget: str) -> list[StayOption]:
    """Select up to 3 distinct stays matched to Low, Medium, or High budget tiers."""
    if not stays:
        return []

    by_price = sorted(stays, key=lambda s: (s.price_per_night, -s.rating))
    n = len(by_price)
    if budget == "Low":
        pool = by_price[: max(3, int(n * 0.45))]
        pool.sort(key=lambda s: (s.price_per_night, -s.rating))
        selected = pool[:3]
    elif budget == "High":
        pool = by_price[max(0, int(n * 0.55)) :] if n > 3 else list(by_price)
        pool.sort(key=lambda s: (-s.rating, -s.price_per_night))
        selected = pool[:3]
    else:
        # Medium: put the median stay first (recommended), then lower-mid and upper-mid
        mid_idx = n // 2
        low_idx = max(0, mid_idx - max(1, n // 5))
        high_idx = min(n - 1, mid_idx + max(1, n // 5))
        picked_indices: list[int] = []
        for idx in (mid_idx, low_idx, high_idx):
            if idx not in picked_indices:
                picked_indices.append(idx)
        for idx in range(n):
            if len(picked_indices) >= 3:
                break
            if idx not in picked_indices:
                picked_indices.append(idx)
        selected = [by_price[i] for i in picked_indices[:3]]

    if not selected:
        return []

    ranked: list[StayOption] = []
    fit_scores = (96, 91, 88)
    for idx, stay in enumerate(selected):
        ranked.append(
            stay.model_copy(
                update={
                    "recommended": idx == 0,
                    "fit_score": fit_scores[idx] if idx < len(fit_scores) else 85,
                }
            )
        )
    return ranked


async def search_trivago_stays(
    request: TripPlanRequest,
    *,
    latitude: float | None = None,
    longitude: float | None = None,
    cache: TTLCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 12.0,
) -> list[StayOption]:
    """Query Trivago's public hosted MCP server (`https://mcp.trivago.com/mcp`) for live hotel deals."""
    destination = request.destination.strip()
    if not destination:
        return []

    nights = max(request.number_of_days, 1)
    travelers = max(request.travelers, 1)
    rooms = max(1, (travelers + 1) // 2)
    check_in_date = (
        request.trip_start
        if request.trip_start
        else (date.today() + timedelta(days=21))
    )
    check_out_date = check_in_date + timedelta(days=nights)
    check_in_str = check_in_date.isoformat()
    check_out_str = check_out_date.isoformat()

    cache_key = make_cache_key(
        "trivago_stays",
        {
            "dest": destination.lower(),
            "ci": check_in_str,
            "co": check_out_str,
            "adults": travelers,
            "rooms": rooms,
            "budget": request.budget,
        },
    )
    if cache is not None:
        cached = cache.get(cache_key)
        if isinstance(cached, list) and cached:
            return [StayOption.model_validate(item) for item in cached]

    lat, lon = latitude, longitude
    if lat is None or lon is None:
        coords = await geocode_destination(destination, cache=cache, transport=transport)
        if coords is None:
            return []
        lat, lon = coords

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    client_kwargs: dict[str, Any] = {"timeout": timeout_s}
    if transport is not None:
        client_kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            init_resp = await client.post(
                TRIVAGO_MCP_URL,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "wanderlust", "version": "1.0.0"},
                    },
                },
            )
            if init_resp.status_code != 200:
                return []
            session_id = init_resp.headers.get("mcp-session-id")
            if session_id:
                headers["mcp-session-id"] = session_id

            call_resp = await client.post(
                TRIVAGO_MCP_URL,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "trivago-accommodation-radius-search",
                        "arguments": {
                            "latitude": lat,
                            "longitude": lon,
                            "arrival": check_in_str,
                            "departure": check_out_str,
                            "adults": min(travelers, 8),
                            "rooms": rooms,
                            "currency": "USD",
                        },
                    },
                },
            )
            if call_resp.status_code != 200:
                return []
            mcp_payload = call_resp.json() or {}
    except Exception:
        return []

    raw_hotels = _extract_trivago_hotels(mcp_payload)
    if not raw_hotels:
        return []

    now = datetime.now(tz=timezone.utc)
    parsed_stays: list[StayOption] = []
    seen_names: set[str] = set()

    for item in raw_hotels:
        name = str(item.get("accommodation_name") or item.get("name") or "").strip()
        if not name or name.lower() in seen_names:
            continue
        deals = item.get("deals") or []
        best_deal = deals[0] if deals and isinstance(deals[0], dict) else None
        if not best_deal:
            continue

        per_night = _parse_usd_int(best_deal.get("price_per_night"))
        total_stay = _parse_usd_int(best_deal.get("price_per_stay"))
        if per_night <= 0 and total_stay > 0:
            per_night = max(1, int(round(total_stay / nights)))
        if total_stay <= 0 and per_night > 0:
            total_stay = per_night * nights
        if per_night <= 0 or total_stay <= 0:
            continue

        seen_names.add(name.lower())
        advertiser = str(best_deal.get("advertiser") or "Trivago Partner").strip()
        raw_attrs = best_deal.get("price_attributes") or []
        attr_names = [
            str(a.get("name")).strip()
            for a in raw_attrs
            if isinstance(a, dict)
            and a.get("name")
            and a.get("id") not in {"roomOnly"}
        ]
        cancellation_terms = (
            " · ".join(attr_names[:3])
            if attr_names
            else f"Verify cancellation & payment terms on {advertiser}"
        )[:240]

        raw_amenities = str(item.get("top_amenities") or "")
        amenities = [a.strip() for a in raw_amenities.split(",") if a.strip()][:5] or [
            "Wi-Fi",
            "Front Desk",
        ]

        stars = item.get("hotel_rating")
        property_type = f"{stars}-Star Hotel" if stars else "Hotel"
        neighborhood = (
            str(item.get("distance") or item.get("country_city") or "").strip()
            or f"Central {destination}"
        )[:120]
        rating = _parse_rating_out_of_5(item.get("review_rating"), stars)
        review_count = str(item.get("review_count") or "").strip()

        deal_url = str(best_deal.get("deal_url") or "").strip()
        q_stay = quote_plus(f"{name} {destination}")
        fallback_booking_url = (
            f"https://www.booking.com/searchresults.html"
            f"?ss={q_stay}&checkin={check_in_str}&checkout={check_out_str}"
            f"&group_adults={travelers}&no_rooms={rooms}"
        )
        booking_url = (
            deal_url
            if deal_url.startswith("https://") and len(deal_url) <= 500
            else fallback_booking_url
        )

        acc_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("accommodation_id") or len(parsed_stays)))
        review_note = f" ({review_count} reviews)" if review_count else ""
        parsed_stays.append(
            StayOption(
                id=f"trivago-{acc_id}"[:80],
                name=name[:160],
                property_type=property_type[:80],
                neighborhood=neighborhood,
                rating=rating,
                price_per_night=per_night,
                total_price=total_stay,
                nights=nights,
                currency="USD",
                cancellation_terms=cancellation_terms,
                amenities=amenities,
                fit_score=90,
                fit_reason=(
                    f"Live Trivago metasearch deal via {advertiser} in {neighborhood}{review_note}."
                )[:300],
                source_name=f"Trivago ({advertiser})"[:120],
                booking_url=booking_url,
                verified=True,
                trust_level="VERIFIED",
                fetched_at=now,
                verification_note=(
                    f"Live rate from Trivago metasearch via {advertiser}; confirm final taxes and availability on partner checkout."
                )[:240],
                recommended=False,
            )
        )

    if not parsed_stays:
        return []

    selected = _select_budget_stays(parsed_stays, request.budget)
    if cache is not None and selected:
        cache.set(
            cache_key,
            [item.model_dump(mode="json") for item in selected],
            ttl_seconds=TTL_DUFFEL_OFFERS,
        )
    return selected
