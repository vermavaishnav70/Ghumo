from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

from urllib.parse import quote_plus

import httpx

from app.schemas.trips import FlightOption, StayOption, TripPlanRequest
from app.services.cache import TTL_DUFFEL_OFFERS, TTLCache, make_cache_key

CITY_TO_IATA: dict[str, str] = {
    "new delhi": "DEL",
    "delhi": "DEL",
    "mumbai": "BOM",
    "bombay": "BOM",
    "bengaluru": "BLR",
    "bangalore": "BLR",
    "tokyo": "TYO",
    "osaka": "OSA",
    "kyoto": "KIX",
    "bangkok": "BKK",
    "phuket": "HKT",
    "london": "LON",
    "paris": "PAR",
    "new york": "NYC",
    "san francisco": "SFO",
    "singapore": "SIN",
    "dubai": "DXB",
    "goa": "GOI",
    "jaipur": "JAI",
    "seoul": "SEL",
    "rome": "ROM",
    "barcelona": "BCN",
    "bali": "DPS",
    "denpasar": "DPS",
    "sydney": "SYD",
    "lisbon": "LIS",
    "amsterdam": "AMS",
    "istanbul": "IST",
    "hanoi": "HAN",
    "zurich": "ZRH",
    "cairo": "CAI",
    "marrakech": "RAK",
    "reykjavik": "REK",
}

_IATA_PARENS_RE = re.compile(r"\b([A-Z]{3})\b")


def resolve_iata_code(city_or_code: str | None) -> str | None:
    if not city_or_code:
        return None
    stripped = city_or_code.strip()
    parens = _IATA_PARENS_RE.search(stripped)
    if parens:
        return parens.group(1)
    cleaned = re.sub(r"\([^)]*\)", "", stripped).strip().lower()
    if cleaned in CITY_TO_IATA:
        return CITY_TO_IATA[cleaned]
    for key, code in CITY_TO_IATA.items():
        if key in cleaned:
            return code
    return None


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_iso_duration(duration_str: str | None) -> str:
    if not duration_str:
        return "Direct route"
    match = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", duration_str)
    if not match:
        return duration_str
    days, hours, minutes = match.groups()
    parts: list[str] = []
    if days and int(days) > 0:
        parts.append(f"{int(days)}d")
    if hours:
        parts.append(f"{int(hours)}h")
    if minutes:
        parts.append(f"{int(minutes)}m")
    return " ".join(parts) if parts else duration_str


class DuffelClient:
    """HTTP client for Duffel v2 Air API (free test mode with `duffel_test_...` tokens)."""

    BASE_URL = "https://api.duffel.com"

    def __init__(
        self,
        access_token: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 12.0,
    ) -> None:
        self._token = (access_token or "").strip()
        self._transport = transport
        self._timeout_s = timeout_s

    @property
    def is_configured(self) -> bool:
        return bool(self._token)

    @property
    def is_test_mode(self) -> bool:
        return self._token.startswith("duffel_test_")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Duffel-Version": "v2",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": self._timeout_s}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    async def search_offers(
        self,
        request: TripPlanRequest,
        *,
        cache: TTLCache | None = None,
    ) -> list[FlightOption]:
        if not self.is_configured:
            return []

        origin_iata = resolve_iata_code(request.origin or "New Delhi (DEL)")
        dest_iata = resolve_iata_code(request.destination)
        if not origin_iata or not dest_iata or origin_iata == dest_iata:
            return []

        departure_date = (
            request.trip_start.isoformat()
            if request.trip_start
            else (date.today() + timedelta(days=21)).isoformat()
        )
        travelers = max(request.travelers, 1)
        cabin_class = "business" if request.budget == "High" else "economy"

        cache_key = make_cache_key(
            "duffel_offers",
            {
                "origin": origin_iata,
                "dest": dest_iata,
                "date": departure_date,
                "travelers": travelers,
                "cabin": cabin_class,
                "test": self.is_test_mode,
            },
        )
        if cache is not None:
            cached = cache.get(cache_key)
            if isinstance(cached, list) and cached:
                return [FlightOption.model_validate(item) for item in cached]

        payload = {
            "data": {
                "slices": [
                    {
                        "origin": origin_iata,
                        "destination": dest_iata,
                        "departure_date": departure_date,
                    }
                ],
                "passengers": [{"type": "adult"} for _ in range(min(travelers, 9))],
                "cabin_class": cabin_class,
            }
        }

        try:
            async with self._client() as client:
                response = await client.post(
                    f"{self.BASE_URL}/air/offer_requests?return_offers=true",
                    headers=self._headers(),
                    json=payload,
                )
        except Exception:  # noqa: BLE001
            return []

        if response.status_code not in (200, 201):
            return []

        body = response.json()
        raw_offers = (body.get("data") or {}).get("offers") or []
        if not raw_offers:
            return []

        now = datetime.now(tz=timezone.utc)
        source_name = "Duffel Test API" if self.is_test_mode else "Duffel Live API"
        verification_note = (
            "Duffel sandbox test fare with live offer ID; simulated schedules/prices for order-flow testing."
            if self.is_test_mode
            else "Live Duffel offer fetched with timestamp; verify fare conditions before checkout."
        )

        parsed_options: list[FlightOption] = []
        min_ttl = TTL_DUFFEL_OFFERS

        for idx, offer in enumerate(raw_offers[:3]):
            offer_id = str(offer.get("id") or f"duffel-offer-{idx + 1}")
            total_float = float(offer.get("total_amount") or 0)
            total_int = max(int(round(total_float)), 0)
            per_person = max(int(round(total_int / travelers)), 0)
            currency = str(offer.get("total_currency") or "USD").upper()[:10]
            expires_at = _parse_iso_dt(offer.get("expires_at"))
            if expires_at is not None:
                remaining = int((expires_at - now).total_seconds())
                if remaining > 0:
                    min_ttl = min(min_ttl, remaining)

            owner = offer.get("owner") or {}
            airline_name = str(owner.get("name") or "Duffel Airways")[:120]
            slices = offer.get("slices") or []
            first_slice = slices[0] if slices else {}
            segments = first_slice.get("segments") or []
            first_seg = segments[0] if segments else {}
            last_seg = segments[-1] if segments else {}

            carrier_code = str(
                (first_seg.get("marketing_carrier") or {}).get("iata_code")
                or owner.get("iata_code")
                or "DF"
            )
            flight_num = str(
                first_seg.get("marketing_carrier_flight_number") or f"{100 + idx}"
            )
            dep_at = str(first_seg.get("departing_at") or f"{departure_date} · 08:00")[:80]
            arr_at = str(last_seg.get("arriving_at") or f"{departure_date} · 16:00")[:80]
            duration_str = _parse_iso_duration(first_slice.get("duration"))
            stops = max(len(segments) - 1, 0)

            conditions = offer.get("conditions") or {}
            refund_info = conditions.get("refund_before_departure") or {}
            if refund_info.get("allowed"):
                penalty = refund_info.get("penalty_amount")
                cancel_terms = (
                    f"Refundable prior to departure (fee: {penalty} {refund_info.get('penalty_currency', currency)})"
                    if penalty
                    else "Refundable prior to departure"
                )
            else:
                cancel_terms = "Non-refundable Duffel test fare; check change conditions before confirming"

            parsed_options.append(
                FlightOption(
                    id=f"duffel-{offer_id[:60]}",
                    airline=airline_name,
                    flight_number=f"{carrier_code}-{flight_num}"[:40],
                    origin=f"{request.origin or origin_iata} ({origin_iata})"[:120],
                    destination=f"{request.destination} ({dest_iata})"[:120],
                    departure_time=dep_at.replace("T", " · ")[:80],
                    arrival_time=arr_at.replace("T", " · ")[:80],
                    duration=duration_str[:60],
                    stops=min(stops, 5),
                    cabin_class="Business" if cabin_class == "business" else "Economy",
                    baggage_policy="Standard cabin allowance per Duffel offer details",
                    price_per_person=per_person,
                    total_price=total_int,
                    currency=currency,
                    cancellation_terms=cancel_terms[:240],
                    rating=4.5,
                    fit_score=max(96 - idx * 4 - stops * 3, 60),
                    fit_reason=(
                        "Direct verified Duffel offer ranked by price, stops, and schedule fit."
                        if stops == 0
                        else "Verified Duffel connecting offer balancing fare and availability."
                    ),
                    source_name=source_name,
                    booking_url="https://duffel.com/",
                    verified=True,
                    trust_level="VERIFIED",
                    fetched_at=now,
                    provider_offer_id=offer_id,
                    offer_expires_at=expires_at,
                    is_test_mode=self.is_test_mode,
                    verification_note=verification_note,
                    recommended=(idx == 0),
                )
            )

        if cache is not None and parsed_options and min_ttl > 5:
            cache.set(
                cache_key,
                [opt.model_dump(mode="json") for opt in parsed_options],
                min_ttl,
            )

        return parsed_options

    async def refresh_offer(self, offer_id: str) -> dict[str, Any] | None:
        if not self.is_configured or not offer_id:
            return None

        try:
            async with self._client() as client:
                response = await client.get(
                    f"{self.BASE_URL}/air/offers/{offer_id}",
                    headers=self._headers(),
                )
        except Exception:  # noqa: BLE001
            return None

        if response.status_code in (404, 410, 422):
            return {"offer_id": offer_id, "expired": True}
        if response.status_code != 200:
            return None

        offer = (response.json() or {}).get("data") or {}
        expires_at = _parse_iso_dt(offer.get("expires_at"))
        expired = bool(expires_at and expires_at <= datetime.now(tz=timezone.utc))
        return {
            "offer_id": str(offer.get("id") or offer_id),
            "total_amount": float(offer.get("total_amount") or 0),
            "currency": str(offer.get("total_currency") or "USD").upper(),
            "expires_at": expires_at,
            "expired": expired,
        }

    async def create_test_order(
        self,
        *,
        offer_id: str,
        amount: str | int | float,
        currency: str = "USD",
        travelers: int = 1,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise ValueError("Duffel access token is not configured.")
        if not self.is_test_mode:
            raise PermissionError(
                "Automated order creation is restricted to Duffel test-mode tokens (duffel_test_...)."
            )

        # Retrieve passenger IDs from the offer if available, otherwise use safe sandbox placeholders.
        passenger_ids: list[str] = []
        try:
            async with self._client() as client:
                offer_res = await client.get(
                    f"{self.BASE_URL}/air/offers/{offer_id}",
                    headers=self._headers(),
                )
                if offer_res.status_code == 200:
                    offer_passengers = (
                        (offer_res.json() or {}).get("data") or {}
                    ).get("passengers") or []
                    passenger_ids = [
                        str(p.get("id")) for p in offer_passengers if p.get("id")
                    ]
        except Exception:  # noqa: BLE001
            passenger_ids = []

        if not passenger_ids:
            passenger_ids = [f"pas_test_{idx}" for idx in range(max(travelers, 1))]

        # Never send personal user data to Duffel test orders; use synthetic sandbox traveler records.
        passengers_payload = [
            {
                "id": pid,
                "type": "adult",
                "title": "mr",
                "gender": "m",
                "given_name": "Sandbox",
                "family_name": f"Traveler{idx + 1}",
                "born_on": "1992-01-15",
                "email": "sandbox-demo@wanderlust.invalid",
                "phone_number": "+15550100000",
            }
            for idx, pid in enumerate(passenger_ids)
        ]

        order_body = {
            "data": {
                "type": "instant",
                "selected_offers": [offer_id],
                "passengers": passengers_payload,
                "payments": [
                    {
                        "type": "balance",
                        "currency": currency.upper(),
                        "amount": f"{float(amount):.2f}",
                    }
                ],
            }
        }

        async with self._client() as client:
            response = await client.post(
                f"{self.BASE_URL}/air/orders",
                headers=self._headers(),
                json=order_body,
            )

        if response.status_code not in (200, 201):
            raise RuntimeError(
                f"Duffel test order failed with status {response.status_code}."
            )

        order_data = (response.json() or {}).get("data") or {}
        order_id = str(order_data.get("id") or "")
        booking_ref = str(order_data.get("booking_reference") or "")
        if not order_id:
            raise RuntimeError("Duffel test order did not return an order ID.")

        return {
            "provider_order_id": order_id,
            "booking_reference": booking_ref or f"TEST-{order_id[-6:].upper()}",
            "is_test_order": True,
        }

    async def search_stays(
        self,
        request: TripPlanRequest,
        *,
        latitude: float,
        longitude: float,
        cache: TTLCache | None = None,
    ) -> list[StayOption]:
        """Search live accommodations via Duffel Stays API v2 (`POST /stays/search`).

        Returns an empty list cleanly if Duffel Stays is not enabled on the account (403)
        or if no results are returned, allowing the caller to fall back to region-calibrated
        Booking.com / Google Hotels handoff options.
        """
        if not self.is_configured:
            return []

        disabled_key = make_cache_key("duffel_stays_disabled", {"test": self.is_test_mode})
        if cache is not None and cache.get(disabled_key):
            return []

        check_in_date = (
            request.trip_start
            if request.trip_start
            else (date.today() + timedelta(days=21))
        )
        nights = max(request.number_of_days, 1)
        check_out_date = check_in_date + timedelta(days=nights)
        check_in_str = check_in_date.isoformat()
        check_out_str = check_out_date.isoformat()
        travelers = max(request.travelers, 1)
        rooms = max(1, (travelers + 1) // 2)

        cache_key = make_cache_key(
            "duffel_stays",
            {
                "lat": round(latitude, 2),
                "lon": round(longitude, 2),
                "ci": check_in_str,
                "co": check_out_str,
                "travelers": travelers,
                "rooms": rooms,
                "budget": request.budget,
                "test": self.is_test_mode,
            },
        )
        if cache is not None:
            cached = cache.get(cache_key)
            if isinstance(cached, list) and cached:
                return [StayOption.model_validate(item) for item in cached]

        payload = {
            "data": {
                "location": {
                    "radius": 15,
                    "geographic_coordinates": {
                        "latitude": latitude,
                        "longitude": longitude,
                    },
                },
                "check_in_date": check_in_str,
                "check_out_date": check_out_str,
                "guests": [{"type": "adult"} for _ in range(min(travelers, 9))],
                "rooms": rooms,
            }
        }

        try:
            async with self._client() as client:
                response = await client.post(
                    f"{self.BASE_URL}/stays/search",
                    headers=self._headers(),
                    json=payload,
                )
        except Exception:
            return []

        if response.status_code == 403:
            if cache is not None:
                cache.set(disabled_key, True, ttl_seconds=3600)
            return []
        if response.status_code not in (200, 201):
            return []

        body = response.json() or {}
        raw_results = (body.get("data") or {}).get("results") or []
        if not raw_results:
            return []

        now = datetime.now(tz=timezone.utc)
        destination = request.destination.strip()
        parsed: list[StayOption] = []

        for item in raw_results:
            acc = item.get("accommodation") or {}
            name = str(acc.get("name") or "").strip()
            if not name:
                continue
            try:
                total_amount = float(item.get("cheapest_rate_total_amount") or 0)
            except (TypeError, ValueError):
                continue
            if total_amount <= 0:
                continue

            total_int = max(1, int(round(total_amount)))
            per_night = max(1, int(round(total_amount / nights)))
            currency = str(item.get("cheapest_rate_currency") or "USD").upper()[:10]
            raw_rating = acc.get("review_score") or acc.get("rating") or 4.5
            try:
                rating_f = float(raw_rating)
                if rating_f > 5.0:
                    rating_f = round(min(5.0, rating_f / 2.0), 1)
            except (TypeError, ValueError):
                rating_f = 4.5

            loc = acc.get("location") or {}
            addr = loc.get("address") or {}
            neighborhood = (
                str(addr.get("city_name") or addr.get("line_one") or "").strip()
                or f"Central {destination}"
            )
            raw_amenities = acc.get("amenities") or []
            amenities = [
                str(a.get("description") or a.get("type") or "").replace("_", " ").title()
                for a in raw_amenities[:5]
                if isinstance(a, dict) and (a.get("description") or a.get("type"))
            ] or ["Wi-Fi", "24h Front Desk"]

            q_stay = quote_plus(f"{name} {destination}")
            booking_url = (
                f"https://www.booking.com/searchresults.html"
                f"?ss={q_stay}&checkin={check_in_str}&checkout={check_out_str}"
                f"&group_adults={travelers}&no_rooms={rooms}"
            )
            result_id = str(item.get("id") or acc.get("id") or len(parsed))
            parsed.append(
                StayOption(
                    id=f"duffel-stay-{result_id}",
                    name=name[:160],
                    property_type=str(acc.get("property_type") or "Hotel").replace("_", " ").title()[:80],
                    neighborhood=neighborhood[:140],
                    rating=max(0.0, min(5.0, rating_f)),
                    price_per_night=per_night,
                    total_price=total_int,
                    nights=nights,
                    currency=currency,
                    cancellation_terms="Check room rate policy on Duffel / Booking.com before confirming",
                    amenities=amenities,
                    fit_score=92,
                    fit_reason=f"Live Duffel Stays rate for {nights} night(s) in {destination} with direct Booking.com comparison link.",
                    source_name="Duffel Stays Test API" if self.is_test_mode else "Duffel Stays API",
                    booking_url=booking_url,
                    verified=True,
                    trust_level="VERIFIED",
                    fetched_at=now,
                    verification_note=(
                        "Live Duffel Stays sandbox rate; confirm room availability on Booking.com or Duffel checkout."
                        if self.is_test_mode
                        else "Live Duffel Stays rate verified against supplier inventory."
                    ),
                    recommended=False,
                )
            )

        if not parsed:
            return []

        if request.budget == "Low":
            parsed.sort(key=lambda s: s.total_price)
        elif request.budget == "High":
            parsed.sort(key=lambda s: (-s.rating, -s.total_price))
        else:
            parsed.sort(key=lambda s: (s.total_price, -s.rating))

        selected = parsed[:3]
        selected[0] = selected[0].model_copy(update={"recommended": True, "fit_score": 96})

        if cache is not None:
            cache.set(
                cache_key,
                [item.model_dump(mode="json") for item in selected],
                ttl_seconds=TTL_DUFFEL_OFFERS,
            )

        return selected
