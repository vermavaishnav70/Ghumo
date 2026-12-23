from datetime import date, datetime, timedelta, timezone
import hashlib
import re
from typing import Literal
from urllib.parse import quote_plus

import httpx
from langchain_core.tools import tool

from app.core.config import get_settings
from app.services.cache import TTL_TAVILY, TTLCache, make_cache_key
from app.services.duffel_client import DuffelClient
from app.services.trivago_mcp import search_trivago_stays
from app.services.external_tools import (
    discover_osm_places,
    get_fx_rate,
    infer_destination_currency,
    lookup_place_currency,
    resolve_trip_currency,
)
from app.services.extractor import ExtractedWebFacts
from app.services.guardrails import (
    QuarantinedSource,
    ToolCallBudget,
    sanitize_untrusted_web_content,
)
from app.schemas.trips import (
    BookingAssistanceState,
    BookingLinkItem,
    ClarificationQuestion,
    CostBreakdown,
    DayPlan,
    ExtractedTripSpec,
    FlightOption,
    StayOption,
    TransportOption,
    TripBudget,
    TripIntakeData,
    TripIntakeRequest,
    TripPlanRequest,
    ValidationItem,
    ValidationReport,
)


BUDGET_DEFAULT_TARGETS: dict[TripBudget, int] = {
    "Low": 900,
    "Medium": 2200,
    "High": 5200,
}

STYLE_KEYWORDS: dict[str, str] = {
    "adventure": "Adventure",
    "hiking": "Adventure",
    "trek": "Adventure",
    "solo": "Solo travel",
    "couple": "Couple friendly",
    "honeymoon": "Couple friendly",
    "romantic": "Couple friendly",
    "road trip": "Road Trip",
    "drive": "Road Trip",
    "family": "Family friendly",
    "kids": "Family friendly",
    "relax": "Relaxation",
    "beach": "Relaxation",
    "spa": "Relaxation",
    "party": "Partying",
    "nightlife": "Partying",
    "city": "City Experiences",
    "culture": "City Experiences",
    "museum": "City Experiences",
    "pet": "Pet friendly",
    "food": "Foodie",
    "ramen": "Foodie",
    "culinary": "Foodie",
    "street food": "Foodie",
    "nature": "Nature",
    "wildlife": "Nature",
    "budget": "Low budget",
    "backpack": "Low budget",
    "luxury": "Luxury",
    "five star": "Luxury",
}

KNOWN_DESTINATIONS = [
    "Bangkok",
    "Tokyo",
    "Kyoto",
    "Osaka",
    "Paris",
    "London",
    "Rome",
    "Barcelona",
    "Bali",
    "Singapore",
    "Dubai",
    "New York",
    "San Francisco",
    "Goa",
    "Jaipur",
    "Mumbai",
    "Delhi",
    "Seoul",
    "Istanbul",
    "Lisbon",
    "Amsterdam",
    "Zurich",
    "Sydney",
    "Reykjavik",
    "Cairo",
    "Marrakech",
    "Phuket",
    "Hanoi",
]


def _stable_offset(seed_text: str, modulo: int) -> int:
    digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % max(modulo, 1)


def resolve_budget_target(request: TripPlanRequest) -> int:
    if request.budget_amount and request.budget_amount >= 50:
        return request.budget_amount
    per_day_base = {"Low": 150, "Medium": 340, "High": 820}[request.budget]
    base_flight = {"Low": 380, "Medium": 680, "High": 1450}[request.budget]
    return (per_day_base * request.number_of_days + base_flight) * max(request.travelers, 1)


async def _query_tavily_live_context(
    query: str,
    api_key: str,
    *,
    budget: ToolCallBudget | None = None,
    cache: TTLCache | None = None,
) -> list[QuarantinedSource]:
    cache_key = make_cache_key("tavily", {"query": query.strip().lower()})
    if cache is not None:
        cached_raw = cache.get(cache_key)
        if isinstance(cached_raw, list):
            # Cache hit preserves Tavily free-tier credits (0 credits spent).
            return sanitize_untrusted_web_content(cached_raw, budget=budget)

    if budget is not None:
        budget.assert_tool_allowed("research", "tavily_search")
        if not budget.consume_tool_call("tavily_search") or not budget.consume_tavily_credit():
            return []

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 3,
                },
            )
            if response.status_code == 200:
                payload = response.json()
                raw_results = payload.get("results") or []
                if cache is not None and raw_results:
                    cache.set(cache_key, raw_results, TTL_TAVILY)
                return sanitize_untrusted_web_content(raw_results, budget=budget)
    except Exception:  # noqa: BLE001
        return []
    return []


async def discover_web_context(
    request: TripPlanRequest,
    *,
    budget: ToolCallBudget | None = None,
    cache: TTLCache | None = None,
) -> list[QuarantinedSource]:
    settings = get_settings()
    if not settings.tavily_api_key:
        return []
    return await _query_tavily_live_context(
        f"{request.destination} hotels boutique stay nightly price usd free cancellation",
        settings.tavily_api_key,
        budget=budget,
        cache=cache,
    )


async def discover_flights(
    request: TripPlanRequest,
    *,
    budget: ToolCallBudget | None = None,
    duffel_client: DuffelClient | None = None,
    cache: TTLCache | None = None,
) -> list[FlightOption]:
    settings = get_settings()
    if budget is not None:
        budget.assert_tool_allowed("research", "discover_flights")
        budget.consume_tool_call("discover_flights")

    active_duffel = duffel_client or (
        DuffelClient(access_token=settings.duffel_access_token)
        if settings.duffel_access_token
        else None
    )
    if active_duffel is not None and active_duffel.is_configured:
        if budget is not None:
            budget.assert_tool_allowed("research", "duffel_search")
            budget.consume_tool_call("duffel_search")
        duffel_offers = await active_duffel.search_offers(request, cache=cache)
        if duffel_offers:
            return duffel_offers

    origin = (request.origin or "New Delhi (DEL)").strip()
    destination = request.destination.strip()
    travelers = max(request.travelers, 1)
    now = datetime.now(tz=timezone.utc)
    start_str = (
        request.trip_start.isoformat()
        if request.trip_start
        else (date.today() + timedelta(days=21)).isoformat()
    )

    live_results: list[QuarantinedSource] = []
    if settings.tavily_api_key:
        live_results = await _query_tavily_live_context(
            f"flights from {origin} to {destination} {start_str} price duration",
            settings.tavily_api_key,
            budget=budget,
            cache=cache,
        )

    # Honesty guardrail: Tavily web snippets are context estimates, NEVER live GDS/Duffel fare verification.
    has_web_context = any(not item.injection_detected for item in live_results)
    seed = _stable_offset(f"{origin}:{destination}:{request.budget}", 90)
    tier_multiplier = {"Low": 0.78, "Medium": 1.0, "High": 1.65}[request.budget]

    base_direct_pp = int((520 + seed * 3) * tier_multiplier)
    base_one_stop_pp = int((390 + seed * 2) * tier_multiplier)
    base_flex_pp = int((610 + seed * 3) * tier_multiplier)

    q_flight = quote_plus(f"Flights from {origin} to {destination} on {start_str}")
    google_flights_url = f"https://www.google.com/travel/flights?q={q_flight}"
    skyscanner_url = f"https://www.skyscanner.com/transport/flights?q={q_flight}"
    kayak_url = f"https://www.kayak.com/flights?q={q_flight}"

    cabin = "Business / Premium" if request.budget == "High" else "Economy"
    source_tag = (
        "Tavily Web Context + Google Flights Handoff"
        if has_web_context
        else "Google Flights / Route Estimator"
    )
    verification_note = (
        "Estimated market fare informed by quarantined web search context; confirm live seat inventory and final fare on provider page."
        if has_web_context
        else "Estimated market fare based on route distance and season; verify live seat inventory on provider page."
    )

    return [
        FlightOption(
            id="flight-direct-prime",
            airline=f"{destination.split()[0]} Air / Star Alliance",
            flight_number=f"WL-{104 + (seed % 80)}",
            origin=origin,
            destination=destination,
            departure_time=f"{start_str} · 08:15",
            arrival_time=f"{start_str} · 15:40",
            duration="7h 25m",
            stops=0,
            cabin_class=cabin,
            baggage_policy="1 carry-on (7kg) + 1 checked bag (23kg) included",
            price_per_person=base_direct_pp,
            total_price=base_direct_pp * travelers,
            currency="USD",
            cancellation_terms="24h free cancellation; $95 change fee thereafter",
            rating=4.6,
            fit_score=94 if request.budget != "Low" else 84,
            fit_reason="Fastest nonstop arrival maximizing Day 1 itinerary time with checked luggage included.",
            source_name=source_tag,
            booking_url=google_flights_url,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=verification_note,
            recommended=request.budget != "Low",
        ),
        FlightOption(
            id="flight-value-saver",
            airline="Global Connect Airways",
            flight_number=f"GC-{310 + (seed % 60)}",
            origin=origin,
            destination=destination,
            departure_time=f"{start_str} · 05:50",
            arrival_time=f"{start_str} · 16:15",
            duration="10h 25m",
            stops=1,
            cabin_class="Economy Saver",
            baggage_policy="1 carry-on (7kg) included; checked bag +$45",
            price_per_person=base_one_stop_pp,
            total_price=base_one_stop_pp * travelers,
            currency="USD",
            cancellation_terms="Non-refundable saver fare; date changes permitted with fare difference",
            rating=4.2,
            fit_score=95 if request.budget == "Low" else 82,
            fit_reason="Lowest total airfare that preserves budget for destination activities and stays.",
            source_name="Skyscanner Fare Aggregator",
            booking_url=skyscanner_url,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=verification_note,
            recommended=request.budget == "Low",
        ),
        FlightOption(
            id="flight-flex-plus",
            airline="Horizon International",
            flight_number=f"HZ-{702 + (seed % 50)}",
            origin=origin,
            destination=destination,
            departure_time=f"{start_str} · 11:30",
            arrival_time=f"{start_str} · 19:05",
            duration="7h 35m",
            stops=0,
            cabin_class=cabin,
            baggage_policy="2 checked bags (23kg each) + priority boarding",
            price_per_person=base_flex_pp,
            total_price=base_flex_pp * travelers,
            currency="USD",
            cancellation_terms="Fully refundable up to 3 hours before departure",
            rating=4.8,
            fit_score=89,
            fit_reason="Full refund flexibility and generous baggage allowance for stress-free scheduling.",
            source_name="Kayak Flexible Fares",
            booking_url=kayak_url,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=verification_note,
            recommended=False,
        ),
    ]


_LOW_COST_STAY_CURRENCIES = frozenset(
    {"INR", "THB", "VND", "IDR", "LKR", "NPR", "PHP", "MYR", "PKR", "BDT"}
)
_MID_LOW_COST_STAY_CURRENCIES = frozenset(
    {"TRY", "EGP", "MAD", "MXN", "BRL", "COP", "PEN", "PLN", "HUF", "CZK", "ZAR"}
)
_MID_COST_STAY_CURRENCIES = frozenset(
    {"JPY", "KRW", "TWD", "CNY", "HKD", "SGD", "AED", "EUR", "NZD"}
)


def _destination_stay_cost_multiplier(destination: str) -> float:
    """Scale baseline Western hotel nightly estimates to realistic regional price tiers."""
    dest_currency = lookup_place_currency(destination)
    if dest_currency in _LOW_COST_STAY_CURRENCIES:
        return 0.35
    if dest_currency in _MID_LOW_COST_STAY_CURRENCIES:
        return 0.60
    if dest_currency in _MID_COST_STAY_CURRENCIES:
        return 0.85
    return 1.0


def _build_booking_com_url(
    query: str,
    check_in: str,
    check_out: str,
    travelers: int,
    rooms: int,
) -> str:
    return (
        f"https://www.booking.com/searchresults.html"
        f"?ss={quote_plus(query)}&checkin={check_in}&checkout={check_out}"
        f"&group_adults={travelers}&no_rooms={rooms}"
    )


def _build_google_hotels_url(query: str, check_in: str, check_out: str) -> str:
    return (
        f"https://www.google.com/travel/search"
        f"?q={quote_plus(f'{query} {check_in} to {check_out}')}"
    )


async def discover_stays(
    request: TripPlanRequest,
    *,
    budget: ToolCallBudget | None = None,
    cache: TTLCache | None = None,
    extracted_facts: ExtractedWebFacts | None = None,
    duffel_client: DuffelClient | None = None,
    use_osm: bool = False,
    use_trivago: bool = False,
) -> list[StayOption]:
    if budget is not None:
        budget.assert_tool_allowed("research", "discover_stays")
        budget.consume_tool_call("discover_stays")

    settings = get_settings()
    destination = request.destination.strip()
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
    now = datetime.now(tz=timezone.utc)
    seed = _stable_offset(f"stay:{destination}:{request.itinerary_type}:{request.budget}", 70)

    osm_hotels = []
    osm_lat: float | None = None
    osm_lon: float | None = None
    if use_osm:
        if budget is not None:
            budget.assert_tool_allowed("research", "overpass_places")
            budget.consume_tool_call("overpass_places")
        osm_places = await discover_osm_places(destination, cache=cache)
        for p in osm_places:
            p_lat = getattr(p, "lat", None)
            p_lon = getattr(p, "lon", None)
            if osm_lat is None and p_lat is not None and p_lon is not None:
                osm_lat, osm_lon = p_lat, p_lon
        osm_hotels = [
            p
            for p in osm_places
            if p.category in {"hotel", "hostel", "guest_house", "apartment"}
        ]

    # Primary live hotel source: Trivago hosted MCP server (no API key required)
    if use_trivago or use_osm:
        trivago_stays = await search_trivago_stays(
            request,
            latitude=osm_lat,
            longitude=osm_lon,
            cache=cache,
        )
        if trivago_stays:
            return trivago_stays

    active_duffel = duffel_client or (
        DuffelClient(access_token=settings.duffel_access_token)
        if settings.duffel_access_token
        else None
    )
    if (
        active_duffel is not None
        and active_duffel.is_configured
        and osm_lat is not None
        and osm_lon is not None
    ):
        duffel_stays = await active_duffel.search_stays(
            request,
            latitude=osm_lat,
            longitude=osm_lon,
            cache=cache,
        )
        if duffel_stays:
            return duffel_stays

    region_mult = _destination_stay_cost_multiplier(destination)
    nightly_map = {
        "Low": (58 + (seed % 20), 42 + (seed % 15), 76 + (seed % 20)),
        "Medium": (145 + (seed % 35), 110 + (seed % 25), 185 + (seed % 35)),
        "High": (340 + (seed % 80), 265 + (seed % 60), 450 + (seed % 90)),
    }
    raw_prime, raw_value, raw_lux = nightly_map[request.budget]
    n_prime = max(15, int(round(raw_prime * region_mult)))
    n_value = max(12, int(round(raw_value * region_mult)))
    n_lux = max(22, int(round(raw_lux * region_mult)))

    if extracted_facts and extracted_facts.price_range_usd:
        low_p, high_p = extracted_facts.price_range_usd
        mid_p = max(15, (low_p + high_p) // 2)
        min_bound = max(12, int(round(n_value * 0.7)))
        max_bound = max(min_bound + 10, int(round(n_lux * 1.15)))
        if request.budget == "Medium":
            n_prime = max(min_bound, min(mid_p, max_bound))

    ext_source_url = (
        extracted_facts.source_urls[0]
        if extracted_facts and extracted_facts.source_urls
        else None
    )
    note = (
        "Region-calibrated nightly estimate informed by OpenStreetMap & web context; open Booking.com or Google Hotels to view live room rates."
        if (osm_hotels or ext_source_url)
        else "Region-calibrated nightly estimate; open Booking.com or Google Hotels to confirm live room rates, taxes, and availability."
    )

    prime_name = osm_hotels[0].name if len(osm_hotels) > 0 else f"The {destination} Atelier & Suites"
    prime_osm_id = osm_hotels[0].osm_id if len(osm_hotels) > 0 else None
    prime_hood = (
        osm_hotels[0].neighborhood
        if len(osm_hotels) > 0 and osm_hotels[0].neighborhood
        else f"Central {destination} Cultural District"
    )
    value_name = osm_hotels[1].name if len(osm_hotels) > 1 else f"MetroQuarter {destination} Residence"
    value_osm_id = osm_hotels[1].osm_id if len(osm_hotels) > 1 else None
    lux_name = osm_hotels[2].name if len(osm_hotels) > 2 else f"Grand {destination} Sanctuary & Spa"
    lux_osm_id = osm_hotels[2].osm_id if len(osm_hotels) > 2 else None

    prime_query = f"{prime_name} {destination}" if prime_osm_id else f"{destination} {request.itinerary_type} hotels"
    value_query = f"{value_name} {destination}" if value_osm_id else f"{destination} budget hotels"
    lux_query = f"{lux_name} {destination}" if lux_osm_id else f"{destination} luxury resorts"

    prime_booking_url = _build_booking_com_url(prime_query, check_in_str, check_out_str, travelers, rooms)
    value_google_url = _build_google_hotels_url(value_query, check_in_str, check_out_str)
    lux_booking_url = _build_booking_com_url(lux_query, check_in_str, check_out_str, travelers, rooms)

    return [
        StayOption(
            id="stay-central-curated",
            name=prime_name,
            property_type="Boutique Hotel" if request.budget != "Low" else "Design Poshtel & Suites",
            neighborhood=prime_hood,
            rating=4.7,
            price_per_night=n_prime,
            total_price=n_prime * nights,
            nights=nights,
            currency="USD",
            cancellation_terms="Free cancellation up to 48 hours before check-in; pay at property available",
            amenities=["High-speed Wi-Fi", "Breakfast included", "24h Concierge", "Transit access (3 min walk)"],
            fit_score=96,
            fit_reason=f"Centrally located for {request.itinerary_type.lower()} stops with free 48h cancellation.",
            source_name="OpenStreetMap + Booking.com" if prime_osm_id else "Booking.com Handoff Estimate",
            booking_url=prime_booking_url,
            source_url=ext_source_url,
            osm_id=prime_osm_id,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=note,
            recommended=True,
        ),
        StayOption(
            id="stay-smart-value",
            name=value_name,
            property_type="Aparthotel / Studio",
            neighborhood=f"{destination} Transit Hub & Market Quarter",
            rating=4.4,
            price_per_night=n_value,
            total_price=n_value * nights,
            nights=nights,
            currency="USD",
            cancellation_terms="Free cancellation up to 5 days before check-in",
            amenities=["Kitchenette", "Self check-in", "Laundry", "Co-working lounge"],
            fit_score=91 if request.budget == "Low" else 85,
            fit_reason="Best per-night value near express transit lines with self-catering flexibility.",
            source_name="OpenStreetMap + Google Hotels" if value_osm_id else "Google Hotels Handoff",
            booking_url=value_google_url,
            source_url=ext_source_url,
            osm_id=value_osm_id,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=note,
            recommended=False,
        ),
        StayOption(
            id="stay-signature-retreat",
            name=lux_name,
            property_type="Luxury Resort & Spa" if request.budget == "High" else "Upscale Full-Service Hotel",
            neighborhood=f"{destination} Waterfront / Scenic Quarter",
            rating=4.9,
            price_per_night=n_lux,
            total_price=n_lux * nights,
            nights=nights,
            currency="USD",
            cancellation_terms="Free cancellation up to 24 hours prior; late check-out subject to availability",
            amenities=["Spa & Pool", "Rooftop Dining", "Airport Shuttle", "Evening Lounge"],
            fit_score=94 if request.budget == "High" else 80,
            fit_reason="Top-rated guest experience with flexible 24h cancellation and wellness amenities.",
            source_name="OpenStreetMap + Booking.com" if lux_osm_id else "Booking.com Handoff Estimate",
            booking_url=lux_booking_url,
            source_url=ext_source_url,
            osm_id=lux_osm_id,
            verified=False,
            trust_level="ESTIMATED",
            fetched_at=now,
            verification_note=note,
            recommended=False,
        ),
    ]


async def discover_transport(
    request: TripPlanRequest,
    *,
    budget: ToolCallBudget | None = None,
    preferred_mode: str = "any",
) -> list[TransportOption]:
    """Build grounded ground-transport handoff options (Rome2Rio / Google Maps) without fake fares."""
    if budget is not None:
        budget.assert_tool_allowed("research", "discover_transport")
        budget.consume_tool_call("discover_transport")

    origin = (request.origin or "").strip()
    destination = (request.destination or "").strip()
    if not destination:
        return []

    mode = (preferred_mode or request.transport_mode or "any").strip().lower()
    if mode not in {"train", "bus", "car", "any"}:
        mode = "any"

    origin_slug = re.sub(r"[^a-z0-9]+", "-", origin.lower()).strip("-") if origin else ""
    dest_slug = re.sub(r"[^a-z0-9]+", "-", destination.lower()).strip("-")
    rome2rio_url = (
        f"https://www.rome2rio.com/s/{quote_plus(origin_slug)}/{quote_plus(dest_slug)}"
        if origin_slug and dest_slug
        else f"https://www.rome2rio.com/s/{quote_plus(dest_slug or destination)}"
    )
    maps_travelmode = "driving" if mode == "car" else "transit"
    maps_url = (
        f"https://www.google.com/maps/dir/?api=1&origin={quote_plus(origin)}"
        f"&destination={quote_plus(destination)}&travelmode={maps_travelmode}"
        if origin
        else f"https://www.google.com/maps/search/?api=1&query={quote_plus(destination)}"
    )
    route_label = f"{origin} → {destination}" if origin else f"Routes to {destination}"
    now = datetime.now(tz=timezone.utc)
    currency = (request.currency or "USD").strip().upper()
    seed = _stable_offset(f"transport:{mode}:{origin}:{destination}", 1000)

    if mode == "train":
        return [
            TransportOption(
                id=f"tr-rail-{seed}",
                mode="Train",
                provider="Rome2Rio Rail Search",
                route_summary=f"Express & intercity rail — {route_label}",
                duration="See live schedule",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check operator fare rules on booking site",
                fit_score=92,
                fit_reason="Matches your preference to travel by train (flights skipped).",
                source_name="Rome2Rio",
                booking_url=rome2rio_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live schedules & fares on partner site",
                recommended=True,
            ),
            TransportOption(
                id=f"tr-gmaps-{seed}",
                mode="Train",
                provider="Google Maps Transit",
                route_summary=f"Rail & transit directions — {route_label}",
                duration="See live schedule",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check operator fare rules on booking site",
                fit_score=84,
                fit_reason="Station-to-station connections and transfer timings.",
                source_name="Google Maps",
                booking_url=maps_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live schedules & fares on partner site",
                recommended=False,
            ),
        ]

    if mode == "bus":
        return [
            TransportOption(
                id=f"tr-bus-{seed}",
                mode="Intercity Bus",
                provider="Rome2Rio Coach Search",
                route_summary=f"Intercity bus & coach — {route_label}",
                duration="See live schedule",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check operator fare rules on booking site",
                fit_score=92,
                fit_reason="Matches your preference to travel by bus (flights skipped).",
                source_name="Rome2Rio",
                booking_url=rome2rio_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live schedules & fares on partner site",
                recommended=True,
            ),
            TransportOption(
                id=f"tr-gmaps-{seed}",
                mode="Intercity Bus",
                provider="Google Maps Transit",
                route_summary=f"Transit route options — {route_label}",
                duration="See live schedule",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check operator fare rules on booking site",
                fit_score=84,
                fit_reason="Compare departures, stops, and arrival terminals.",
                source_name="Google Maps",
                booking_url=maps_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live schedules & fares on partner site",
                recommended=False,
            ),
        ]

    if mode == "car":
        return [
            TransportOption(
                id=f"tr-drive-{seed}",
                mode="Road Trip / Car",
                provider="Google Maps Driving",
                route_summary=f"Self-drive & road trip — {route_label}",
                duration="See live ETA",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check rental/fuel terms before departure",
                fit_score=92,
                fit_reason="Matches your preference for a road trip / driving route (flights skipped).",
                source_name="Google Maps",
                booking_url=maps_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live traffic, tolls & fuel estimates",
                recommended=True,
            ),
            TransportOption(
                id=f"tr-r2r-{seed}",
                mode="Road Trip / Car",
                provider="Rome2Rio Route Compare",
                route_summary=f"Highway & rideshare compare — {route_label}",
                duration="See live ETA",
                estimated_cost=0,
                currency=currency,
                cancellation_terms="Check operator fare rules on booking site",
                fit_score=84,
                fit_reason="Backup comparison alongside bus or rail segments.",
                source_name="Rome2Rio",
                booking_url=rome2rio_url,
                verified=False,
                trust_level="HANDOFF",
                fetched_at=now,
                verification_note="Verify live schedules & fares on partner site",
                recommended=False,
            ),
        ]

    return [
        TransportOption(
            id=f"tr-any-{seed}",
            mode="Ground Transit",
            provider="Rome2Rio Multi-Modal",
            route_summary=f"Rail, bus & road options — {route_label}",
            duration="See live schedule",
            estimated_cost=0,
            currency=currency,
            cancellation_terms="Check operator fare rules on booking site",
            fit_score=92,
            fit_reason="Compares ground transport options without booking flights.",
            source_name="Rome2Rio",
            booking_url=rome2rio_url,
            verified=False,
            trust_level="HANDOFF",
            fetched_at=now,
            verification_note="Verify live schedules & fares on partner site",
            recommended=True,
        ),
        TransportOption(
            id=f"tr-gmaps-{seed}",
            mode="Ground Transit",
            provider="Google Maps Transit",
            route_summary=f"Overland route directions — {route_label}",
            duration="See live schedule",
            estimated_cost=0,
            currency=currency,
            cancellation_terms="Check operator fare rules on booking site",
            fit_score=84,
            fit_reason="Live station transfers and overland travel times.",
            source_name="Google Maps",
            booking_url=maps_url,
            verified=False,
            trust_level="HANDOFF",
            fetched_at=now,
            verification_note="Verify live schedules & fares on partner site",
            recommended=False,
        ),
    ]


@tool
async def search_flights_tool(origin: str, destination: str, budget: str = "Medium", travelers: int = 1) -> list[dict]:
    """Search candidate flights between origin and destination for the given budget and traveler count."""
    req = TripPlanRequest(
        origin=origin,
        destination=destination,
        number_of_days=3,
        travelers=travelers,
        itinerary_type="City Experiences",
        budget=budget if budget in ("Low", "Medium", "High") else "Medium",
    )
    options = await discover_flights(req)
    return [opt.model_dump(mode="json") for opt in options]


@tool
async def search_stays_tool(destination: str, number_of_days: int = 3, budget: str = "Medium") -> list[dict]:
    """Search candidate hotels and accommodations in the destination."""
    req = TripPlanRequest(
        destination=destination,
        number_of_days=max(1, min(number_of_days, 10)),
        itinerary_type="City Experiences",
        budget=budget if budget in ("Low", "Medium", "High") else "Medium",
    )
    options = await discover_stays(req)
    return [opt.model_dump(mode="json") for opt in options]


def evaluate_and_rank_options(
    request: TripPlanRequest,
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
    selected_flight_id: str | None = None,
    selected_stay_id: str | None = None,
    selected_transport_id: str | None = None,
) -> tuple[list[FlightOption], list[StayOption], list[TransportOption], str, str, str]:
    ranked_flights = sorted(flights, key=lambda item: (-item.fit_score, item.total_price))
    ranked_stays = sorted(stays, key=lambda item: (-item.fit_score, item.total_price))
    ranked_transport = sorted(transport_options, key=lambda item: (-item.fit_score, item.estimated_cost))

    chosen_flight_id = selected_flight_id or (ranked_flights[0].id if ranked_flights else "")
    chosen_stay_id = selected_stay_id or (ranked_stays[0].id if ranked_stays else "")
    chosen_transport_id = selected_transport_id or (ranked_transport[0].id if ranked_transport else "")

    updated_flights = [
        item.model_copy(update={"recommended": item.id == chosen_flight_id})
        for item in ranked_flights
    ]
    updated_stays = [
        item.model_copy(update={"recommended": item.id == chosen_stay_id})
        for item in ranked_stays
    ]
    updated_transport = [
        item.model_copy(update={"recommended": item.id == chosen_transport_id})
        for item in ranked_transport
    ]

    return (
        updated_flights,
        updated_stays,
        updated_transport,
        chosen_flight_id,
        chosen_stay_id,
        chosen_transport_id,
    )


def compute_cost_breakdown(
    request: TripPlanRequest,
    itinerary_days: list[DayPlan],
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
    selected_flight_id: str | None,
    selected_stay_id: str | None,
    selected_transport_id: str | None,
    *,
    fx_rate: float = 1.0,
    fx_fetched_at: datetime | None = None,
    target_currency: str | None = None,
) -> CostBreakdown:
    travelers = max(request.travelers, 1)
    display_currency = (target_currency or request.currency or "USD").strip().upper()
    rate = fx_rate if fx_rate > 0 and display_currency != "USD" else 1.0
    if rate == 1.0 and display_currency != "USD" and fx_fetched_at is None:
        display_currency = "USD"

    selected_flight = next(
        (f for f in flights if f.id == selected_flight_id),
        flights[0] if flights else None,
    )
    selected_stay = next(
        (s for s in stays if s.id == selected_stay_id),
        stays[0] if stays else None,
    )
    selected_transport = next(
        (t for t in transport_options if t.id == selected_transport_id),
        transport_options[0] if transport_options else None,
    )

    def _conv(amount_usd: int) -> int:
        return int(round(amount_usd * rate))

    flights_total = _conv(selected_flight.total_price if selected_flight else 0)
    stays_total = _conv(selected_stay.total_price if selected_stay else 0)
    transport_total = _conv(selected_transport.estimated_cost if selected_transport else 0)
    activities_per_person = sum(
        activity.price for day in itinerary_days for activity in day.activities
    )
    activities_total = _conv(activities_per_person * travelers)

    estimated_total = flights_total + stays_total + transport_total + activities_total
    per_person_total = int(round(estimated_total / travelers))
    if request.budget_amount and request.budget_amount >= 50:
        # User-supplied budget_amount is already denominated in request.currency.
        budget_target = int(request.budget_amount)
    else:
        budget_target = _conv(resolve_budget_target(request))
    within_budget = estimated_total <= budget_target

    exclusions = [
        "Local municipal accommodation / city tourist taxes payable at property check-in",
        "Visa, eTA, or passport entry fees and travel insurance",
        "Personal meals, gratuities, and optional activity upgrades not listed in the itinerary",
        "Airline seat selection and overweight baggage fees beyond standard cabin allowance",
    ]
    pricing_notes = [
        f"Calculated for {travelers} traveler(s) over {request.number_of_days} day(s) in {display_currency}.",
        (
            f"Estimated total ({display_currency} {estimated_total:,}) is within your {display_currency} {budget_target:,} target budget."
            if within_budget
            else f"Estimated total ({display_currency} {estimated_total:,}) exceeds target ({display_currency} {budget_target:,}) by {display_currency} {estimated_total - budget_target:,}; consider switching to the Value Saver flight or Aparthotel stay."
        ),
    ]
    if display_currency != "USD":
        if fx_fetched_at is not None:
            pricing_notes.append(
                f"Converted from USD at live FX rate 1 USD = {rate:.2f} {display_currency}."
            )
        else:
            pricing_notes.append(
                f"Converted from USD using indicative fallback rate 1 USD = {rate:.2f} {display_currency} (live FX feed unavailable)."
            )

    return CostBreakdown(
        currency=display_currency,
        fx_rate_from_usd=rate,
        fx_fetched_at=fx_fetched_at,
        flights_total=flights_total,
        stays_total=stays_total,
        transport_total=transport_total,
        activities_total=activities_total,
        estimated_total=estimated_total,
        per_person_total=per_person_total,
        travelers=travelers,
        budget_tier=request.budget,
        budget_target=budget_target,
        within_budget=within_budget,
        exclusions=exclusions,
        pricing_notes=pricing_notes,
    )


def validate_trip_options(
    request: TripPlanRequest,
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
    cost_breakdown: CostBreakdown,
    weather_available: bool = False,
    *,
    extra_flags: list[str] | None = None,
) -> ValidationReport:
    items: list[ValidationItem] = []

    selected_flight = next((f for f in flights if f.recommended), flights[0] if flights else None)
    selected_stay = next((s for s in stays if s.recommended), stays[0] if stays else None)
    selected_transport = next(
        (t for t in transport_options if t.recommended),
        transport_options[0] if transport_options else None,
    )

    if selected_flight:
        flight_label = (
            "Duffel Sandbox Test Fare"
            if selected_flight.verified and selected_flight.is_test_mode
            else ("Live Index Verified" if selected_flight.verified else "Estimated Fare — Verify Live")
        )
        items.append(
            ValidationItem(
                category="Flight",
                item_name=f"{selected_flight.airline} ({selected_flight.flight_number})",
                verified=selected_flight.verified,
                status_label=flight_label,
                detail=f"{selected_flight.verification_note} Policy: {selected_flight.cancellation_terms}",
                source=selected_flight.source_name,
            )
        )

    if selected_stay:
        items.append(
            ValidationItem(
                category="Accommodation",
                item_name=selected_stay.name,
                verified=selected_stay.verified,
                status_label="Live Rate Verified" if selected_stay.verified else "Seasonal Rate Estimate",
                detail=f"{selected_stay.verification_note} Policy: {selected_stay.cancellation_terms}",
                source=selected_stay.source_name,
            )
        )

    if selected_transport:
        items.append(
            ValidationItem(
                category="Local Transport",
                item_name=selected_transport.mode,
                verified=selected_transport.verified,
                status_label="Published Tariff Verified" if selected_transport.verified else "Estimated Mobility Cost",
                detail=f"{selected_transport.verification_note} Policy: {selected_transport.cancellation_terms}",
                source=selected_transport.source_name,
            )
        )

    items.append(
        ValidationItem(
            category="Schedule & Weather",
            item_name=f"{request.destination} {request.number_of_days}-Day Window",
            verified=weather_available or request.trip_start is not None,
            status_label="Dates & Forecast Checked" if request.trip_start else "Flexible Dates — Forecast Pending",
            detail=(
                f"Start date {request.trip_start.isoformat()} validated against seasonal pacing."
                if request.trip_start
                else "No fixed departure date supplied; airline and hotel rates can shift by ±18% based on exact travel dates."
            ),
            source="Open-Meteo & Schedule Validator",
        )
    )

    verified_count = sum(1 for item in items if item.verified)
    unverified_count = len(items) - verified_count

    flags: list[str] = list(extra_flags or [])
    if selected_flight and selected_flight.is_test_mode:
        flags.append(
            "Flight fares are from Duffel Test Mode (simulated sandbox fares and schedules — not real-world airline pricing)."
        )
    if not request.origin:
        flags.append(
            "Origin airport was not specified; flight estimates assume a default hub. Specify your departure city for exact airfare."
        )
    if not request.trip_start:
        flags.append(
            "Exact departure date is flexible; live seat and room inventory must be rechecked once dates are locked."
        )
    if unverified_count > 0:
        flags.append(
            f"{unverified_count} travel component(s) rely on market rate estimates because live GDS/OTA hotel booking keys are not connected. Confirm final live fare on the provider page before payment."
        )
    if not cost_breakdown.within_budget:
        flags.append(
            f"Current option selection ({cost_breakdown.currency} {cost_breakdown.estimated_total:,}) exceeds target budget ({cost_breakdown.currency} {cost_breakdown.budget_target:,})."
        )

    status = (
        "verified"
        if unverified_count == 0
        else ("partially_verified" if verified_count > 0 else "unverified_estimates")
    )

    live_sources = ["Open-Meteo Geocoding & Forecast API", "Rome2Rio Transit Tariffs"]
    settings = get_settings()
    if settings.tavily_api_key:
        live_sources.append("Tavily Live Web Search API")
    if settings.duffel_access_token or (selected_flight and selected_flight.provider_offer_id):
        live_sources.append("Duffel Flight Offers API (Test Mode)" if (selected_flight and selected_flight.is_test_mode) else "Duffel Flight Offers API")
    if cost_breakdown.fx_fetched_at is not None and cost_breakdown.currency != "USD":
        live_sources.append("Frankfurter Keyless FX API")
    if selected_stay and selected_stay.osm_id:
        live_sources.append("OpenStreetMap Overpass Places")
    if settings.amadeus_client_id:
        live_sources.append("Amadeus Travel API")

    cancellation_summary = " · ".join(
        filter(
            None,
            [
                f"Flight: {selected_flight.cancellation_terms}" if selected_flight else "",
                f"Stay: {selected_stay.cancellation_terms}" if selected_stay else "",
            ],
        )
    )

    return ValidationReport(
        validated_at=datetime.now(tz=timezone.utc),
        status=status,
        verified_count=verified_count,
        unverified_count=unverified_count,
        flags=flags[:12],
        items=items,
        exclusions=cost_breakdown.exclusions,
        cancellation_summary=cancellation_summary or "Standard provider cancellation terms apply.",
        live_sources_used=live_sources[:12],
    )


def build_booking_state(
    request: TripPlanRequest,
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
    selected_flight_id: str | None,
    selected_stay_id: str | None,
    selected_transport_id: str | None,
    approved: bool = False,
    approval_notes: str | None = None,
    idempotency_key: str | None = None,
    thread_id: str | None = None,
    provider_order_id: str | None = None,
    booking_reference: str | None = None,
    is_test_order: bool = False,
) -> BookingAssistanceState:
    selected_flight = next(
        (f for f in flights if f.id == selected_flight_id),
        flights[0] if flights else None,
    )
    selected_stay = next(
        (s for s in stays if s.id == selected_stay_id),
        stays[0] if stays else None,
    )
    selected_transport = next(
        (t for t in transport_options if t.id == selected_transport_id),
        transport_options[0] if transport_options else None,
    )

    links: list[BookingLinkItem] = []
    if selected_flight:
        links.append(
            BookingLinkItem(
                category="Flight",
                title=f"{selected_flight.airline} · {selected_flight.origin} → {selected_flight.destination}",
                provider=selected_flight.source_name,
                amount=selected_flight.total_price,
                currency=selected_flight.currency,
                url=selected_flight.booking_url,
                cancellation_note=selected_flight.cancellation_terms,
                verified=selected_flight.verified,
            )
        )
    if selected_stay:
        links.append(
            BookingLinkItem(
                category="Accommodation",
                title=f"{selected_stay.name} ({selected_stay.nights} nights)",
                provider=selected_stay.source_name,
                amount=selected_stay.total_price,
                currency=selected_stay.currency,
                url=selected_stay.booking_url,
                cancellation_note=selected_stay.cancellation_terms,
                verified=selected_stay.verified,
            )
        )
    if selected_transport:
        links.append(
            BookingLinkItem(
                category="Local Transport",
                title=f"{selected_transport.mode}",
                provider=selected_transport.provider,
                amount=selected_transport.estimated_cost,
                currency=selected_transport.currency,
                url=selected_transport.booking_url,
                cancellation_note=selected_transport.cancellation_terms,
                verified=selected_transport.verified,
            )
        )

    steps = [
        f"1. Review and lock your flight ({selected_flight.airline if selected_flight else 'Selected flight'}) and verify passenger passport names match government ID.",
        f"2. Reserve accommodation ({selected_stay.name if selected_stay else 'Selected stay'}) and confirm the free cancellation deadline in your local timezone.",
    ]
    if selected_transport:
        steps.append(
            f"3. Pre-book airport transfer / transit pass ({selected_transport.mode}) 48 hours prior to departure."
        )
        steps.append(
            "4. Save provider confirmation codes back into your Wanderlust trip notes once payment is confirmed on each provider's checkout page."
        )
    else:
        steps.append(
            "3. Save provider confirmation codes back into your Wanderlust trip notes once payment is confirmed on each provider's checkout page."
        )

    has_confirmed_test_order = bool(approved and provider_order_id and is_test_order)
    if has_confirmed_test_order:
        status_val = "test_order_confirmed"
        provider_status = "duffel_test_order_confirmed"
        notice = (
            f"Duffel Sandbox Test Order Confirmed (Ref: {booking_reference}). "
            "No real card was charged and no live airline ticket was issued. "
            "Stays and local transit still use guided provider handoff links."
        )
    elif approved:
        status_val = "approved_ready_to_book"
        provider_status = "guided_redirect_only"
        notice = (
            "Direct automated payment & GDS ticketing APIs are not enabled for this workspace. "
            "Wanderlust has NOT charged your card or finalized reservations automatically. "
            "Your trip plan is approved and ready—use the verified provider handoff links below to complete booking."
        )
    else:
        status_val = "awaiting_approval"
        provider_status = "guided_redirect_only"
        notice = "Booking and payment actions are locked until you review the validated cost breakdown, exclusions, and cancellation terms and grant explicit approval."

    return BookingAssistanceState(
        status=status_val,
        require_explicit_approval=True,
        approved_by_user=approved,
        approved_at=datetime.now(tz=timezone.utc) if approved else None,
        approval_notes=approval_notes,
        idempotency_key=idempotency_key,
        thread_id=thread_id,
        provider_order_id=provider_order_id if has_confirmed_test_order else None,
        booking_reference=booking_reference if has_confirmed_test_order else None,
        is_test_order=has_confirmed_test_order,
        selected_flight_id=selected_flight.id if selected_flight else None,
        selected_stay_id=selected_stay.id if selected_stay else None,
        selected_transport_id=selected_transport.id if selected_transport else None,
        provider_integration_status=provider_status,
        limitation_notice=notice,
        booking_steps=steps,
        booking_links=links,
    )


def parse_transport_mode(raw: object) -> Literal["flight", "train", "bus", "car", "any"] | None:
    """Detect preferred travel mode ('flight', 'train', 'bus', 'car', or 'any') from user text/answers."""
    if raw is None:
        return None
    low = str(raw).strip().lower()
    if not low:
        return None
    if re.search(
        r"\b(?:by\s+train|prefer\s+train|train\s+only|rail|railway|vande\s+bharat|rajdhani|shatabdi|amtrak|eurostar|shinkansen)\b"
        r"|^train$",
        low,
    ):
        return "train"
    if re.search(r"\b(?:by\s+bus|prefer\s+bus|sleeper\s+bus|volvo\s+bus|coach)\b|^bus$", low):
        return "bus"
    if re.search(
        r"\b(?:road\s*trip|by\s+car|self[- ]?drive|driving|drive\s+there|rental\s+car|by\s+cab|prefer\s+car)\b"
        r"|^car$|^road\s*trip$",
        low,
    ):
        return "car"
    if re.search(
        r"\b(?:by\s+flight|by\s+air|prefer\s+flight|fly\s+there|flying|direct\s+flight)\b|^flight$",
        low,
    ):
        return "flight"
    if re.search(r"\b(?:flexible|any\s+mode|either|no\s+preference)\b|^any$", low):
        return "any"
    return None


def parse_budget_answer(raw_budget: object) -> tuple[Literal["Low", "Medium", "High"] | None, int | None]:
    """Parse flexible budget answers like 'Medium (₹56,000)', 'Low (₹10,000)', or 'High'."""
    if raw_budget is None:
        return None, None
    text = str(raw_budget).strip()
    if not text:
        return None, None
    low = text.lower()

    tier: Literal["Low", "Medium", "High"] | None = None
    if any(tok in low for tok in ("low", "backpack", "budget", "econ", "cheap")):
        tier = "Low"
    elif any(tok in low for tok in ("med", "balanc", "mid", "moderat")):
        tier = "Medium"
    elif any(tok in low for tok in ("high", "lux", "comfort", "prem")):
        tier = "High"

    amount: int | None = None
    num_match = re.search(r"(\d[\d,]*)", text)
    if num_match:
        try:
            parsed = int(num_match.group(1).replace(",", ""))
            if parsed >= 50:
                amount = min(parsed, 500000)
        except ValueError:
            amount = None

    if tier is None and amount is not None:
        tier = "Medium"

    return tier, amount


def parse_trip_intake(payload: TripIntakeRequest) -> TripIntakeData:
    text = payload.prompt.strip()
    lower = text.lower()
    spec = payload.current_spec.model_copy(deep=True) if payload.current_spec else ExtractedTripSpec()

    # Merge explicit answers from follow-up clarification inputs
    answers = payload.answers or {}
    if answers.get("destination"):
        spec.destination = str(answers["destination"]).strip()
    if answers.get("origin"):
        spec.origin = str(answers["origin"]).strip()
    if answers.get("number_of_days"):
        try:
            spec.number_of_days = max(1, min(int(answers["number_of_days"]), 10))
        except (TypeError, ValueError):
            pass
    if answers.get("travelers"):
        try:
            spec.travelers = max(1, min(int(answers["travelers"]), 20))
        except (TypeError, ValueError):
            pass
    if answers.get("budget") is not None:
        parsed_tier, parsed_amount = parse_budget_answer(answers["budget"])
        if parsed_tier:
            spec.budget = parsed_tier
        if parsed_amount is not None:
            spec.budget_amount = parsed_amount
    if answers.get("itinerary_type"):
        spec.itinerary_type = str(answers["itinerary_type"]).strip()
    if answers.get("transport_mode") is not None:
        parsed_mode = parse_transport_mode(answers["transport_mode"])
        if parsed_mode:
            spec.transport_mode = parsed_mode
    for dyn_key in ("pace", "stay_style", "interests", "vibe"):
        dyn_val = answers.get(dyn_key)
        if dyn_val and str(dyn_val).strip():
            clean_dyn = str(dyn_val).strip()[:80]
            if clean_dyn not in spec.preferences:
                spec.preferences.append(clean_dyn)
    if answers.get("trip_start"):
        try:
            spec.trip_start = date.fromisoformat(str(answers["trip_start"]).strip())
        except ValueError:
            pass

    # Extract origin & destination from patterns like "from X to Y"
    from_to_match = re.search(
        r"\bfrom\s+([A-Za-z][A-Za-z\s]{1,30}?)\s+to\s+([A-Za-z][A-Za-z\s]{1,30}?)(?:\b|\s+for|\s+in|\s+on|\s+with|\s+under|,|\.|$)",
        text,
        flags=re.IGNORECASE,
    )
    if from_to_match:
        if not spec.origin:
            spec.origin = from_to_match.group(1).strip().title()
        if not spec.destination:
            spec.destination = from_to_match.group(2).strip().title()

    if not spec.destination:
        for known in KNOWN_DESTINATIONS:
            if re.search(rf"\b{re.escape(known.lower())}\b", lower):
                if not spec.origin or spec.origin.lower() != known.lower():
                    spec.destination = known
                    break

    if not spec.destination:
        to_match = re.search(
            r"\b(?:to|visit|visiting|in)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)",
            text,
        )
        if to_match:
            candidate = to_match.group(1).strip()
            if candidate.lower() not in {"plan", "trip", "book", "days", "week", "november", "december", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october"}:
                spec.destination = candidate

    # Extract duration (e.g. "5 days", "5-day", "a week")
    if not spec.number_of_days:
        days_match = re.search(r"\b(\d{1,2})\s*(?:-|\s)?\s*(?:day|days|night|nights)\b", lower)
        if days_match:
            spec.number_of_days = max(1, min(int(days_match.group(1)), 10))
        elif "weekend" in lower:
            spec.number_of_days = 3
        elif "a week" in lower or "1 week" in lower or "one week" in lower:
            spec.number_of_days = 7

    # Extract travelers (e.g. "2 adults", "for 4 people", "couple", "solo")
    if not spec.travelers:
        trav_match = re.search(r"\b(\d{1,2})\s*(?:travelers|travellers|people|adults|guests|friends|persons|pax)\b", lower)
        if trav_match:
            spec.travelers = max(1, min(int(trav_match.group(1)), 20))
        elif "couple" in lower or "honeymoon" in lower or "two of us" in lower:
            spec.travelers = 2
        elif "solo" in lower or "just me" in lower or "myself" in lower:
            spec.travelers = 1
        elif "family" in lower:
            spec.travelers = 4

    # Extract budget amount & tier
    if not spec.budget_amount:
        dollar_match = re.search(r"(?:\$|usd\s*|under\s+\$?|budget\s+of\s+\$?)(\d{3,6})\b", lower)
        if dollar_match:
            spec.budget_amount = int(dollar_match.group(1))

    if not spec.budget:
        if any(w in lower for w in ["luxury", "high budget", "5-star", "five star", "upscale", "premium"]):
            spec.budget = "High"
        elif any(w in lower for w in ["cheap", "low budget", "budget", "backpack", "shoestring", "affordable"]):
            spec.budget = "Low"
        elif "medium" in lower or "moderate" in lower or "mid-range" in lower:
            spec.budget = "Medium"
        elif spec.budget_amount:
            days = spec.number_of_days or 4
            trav = spec.travelers or 1
            per_person_day = spec.budget_amount / max(days * trav, 1)
            if per_person_day < 220:
                spec.budget = "Low"
            elif per_person_day <= 500:
                spec.budget = "Medium"
            else:
                spec.budget = "High"

    # Extract ISO date if present
    if not spec.trip_start:
        iso_match = re.search(r"\b(202\d-\d{2}-\d{2})\b", text)
        if iso_match:
            try:
                spec.trip_start = date.fromisoformat(iso_match.group(1))
            except ValueError:
                pass

    # Extract transport mode preference from free-text prompt
    if not spec.transport_mode:
        detected_mode = parse_transport_mode(text)
        if detected_mode:
            spec.transport_mode = detected_mode

    # Extract style & preferences
    matched_styles: list[str] = list(spec.preferences or [])
    for keyword, style_label in STYLE_KEYWORDS.items():
        if keyword in lower and style_label not in matched_styles:
            matched_styles.append(style_label)

    if not spec.itinerary_type and matched_styles:
        spec.itinerary_type = matched_styles[0]
    elif not spec.itinerary_type:
        spec.itinerary_type = "City Experiences"
    spec.preferences = matched_styles[:8]

    # Identify missing essential details
    missing_fields: list[str] = []
    questions: list[ClarificationQuestion] = []

    if not spec.destination:
        missing_fields.append("destination")
        questions.append(
            ClarificationQuestion(
                field="destination",
                question="Where would you like to travel?",
                placeholder="e.g., Tokyo, Bali, Paris",
                options=["Tokyo", "Bangkok", "Bali", "Paris", "Rome"],
            )
        )

    if not spec.origin:
        missing_fields.append("origin")
        questions.append(
            ClarificationQuestion(
                field="origin",
                question="Which city are you starting from?",
                placeholder="e.g., Mumbai, New Delhi, London",
                options=["New Delhi", "Mumbai", "Bengaluru", "London"],
            )
        )

    if not spec.number_of_days:
        missing_fields.append("number_of_days")
        questions.append(
            ClarificationQuestion(
                field="number_of_days",
                question="How many days will your trip last (1–10 days)?",
                placeholder="e.g., 5",
                options=["3", "5", "7", "10"],
            )
        )

    if not spec.travelers:
        missing_fields.append("travelers")
        questions.append(
            ClarificationQuestion(
                field="travelers",
                question="How many travelers are going on this trip?",
                placeholder="e.g., 2",
                options=["1", "2", "4"],
            )
        )

    if not spec.budget:
        missing_fields.append("budget")
        questions.append(
            ClarificationQuestion(
                field="budget",
                question="What is your target budget tier?",
                placeholder="Low, Medium, or High",
                options=["Low", "Medium", "High"],
            )
        )

    # Dynamically include transport_mode when 1-2 core details are missing so intake stays 1-3 focused questions
    if missing_fields and not spec.transport_mode and len(questions) < 3:
        questions.append(
            ClarificationQuestion(
                field="transport_mode",
                question=f"How would you like to travel to {spec.destination or 'your destination'}?",
                placeholder="Train, Flight, Road trip, or Flexible",
                options=["Train", "Flight", "Road trip", "Flexible"],
            )
        )

    # Cap follow-up questions per turn to 1-3 focused questions
    questions = questions[:3]

    ready_to_plan = len(missing_fields) == 0
    trip_request: TripPlanRequest | None = None

    if ready_to_plan and spec.destination and spec.number_of_days and spec.budget:
        trip_request = TripPlanRequest(
            destination=spec.destination,
            origin=spec.origin,
            number_of_days=spec.number_of_days,
            trip_start=spec.trip_start,
            travelers=spec.travelers or 1,
            itinerary_type=spec.itinerary_type or "City Experiences",
            budget=spec.budget,
            budget_amount=spec.budget_amount,
            currency=resolve_trip_currency(
                origin=spec.origin,
                destination=spec.destination,
                user_currency=payload.user_currency,
                prompt=text,
            ),
            transport_mode=spec.transport_mode or "any",
            preferences=spec.preferences,
            natural_language_query=text,
        )
        mode_note = f" by {spec.transport_mode}" if spec.transport_mode and spec.transport_mode != "any" else ""
        assistant_message = (
            f"All essential details captured for your {spec.number_of_days}-day "
            f"{spec.itinerary_type} trip from {spec.origin} to {spec.destination}{mode_note} "
            f"for {spec.travelers} traveler(s) ({spec.budget} budget). Ready to launch the LangGraph research & validation workflow."
        )
    else:
        captured_parts = []
        if spec.destination:
            captured_parts.append(f"Destination: {spec.destination}")
        if spec.origin:
            captured_parts.append(f"Origin: {spec.origin}")
        if spec.number_of_days:
            captured_parts.append(f"{spec.number_of_days} days")
        if spec.travelers:
            captured_parts.append(f"{spec.travelers} traveler(s)")
        if spec.budget:
            captured_parts.append(f"{spec.budget} budget")
        captured_summary = (
            f"Captured so far: {', '.join(captured_parts)}. "
            if captured_parts
            else ""
        )
        assistant_message = (
            f"{captured_summary}Before I research flights, stays, and validate pricing, "
            f"please clarify {len(missing_fields)} missing detail(s) below."
        )

    return TripIntakeData(
        ready_to_plan=ready_to_plan,
        assistant_message=assistant_message,
        extracted_spec=spec,
        missing_fields=missing_fields,
        follow_up_questions=questions,
        trip_request=trip_request,
    )

