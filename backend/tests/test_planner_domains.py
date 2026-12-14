import asyncio
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.dependencies import (
    get_access_token,
    get_current_user,
    get_orchestrator,
    get_planner_store,
)
from app.domains.journals.schemas import (
    PlannerJournalDetail,
    PlannerJournalSummary,
    PlannerJournalUpsertRequest,
    SavedPlaceItem,
)
from app.domains.journals.store import PlannerStoreError, SupabasePlannerStore
from app.main import create_app
from app.schemas.auth import AuthenticatedUser
from app.schemas.trips import ExplorePlaceCard, TripPlanRequest
from app.services.external_tools import (
    get_fx_rate,
    infer_destination_currency,
    resolve_trip_currency,
)
from app.services.orchestrator import TripPlanningOrchestrator
from app.services.providers.base import AIProvider
from app.services.travel_tools import compute_cost_breakdown


class StubIntakeLLMProvider(AIProvider):
    def __init__(self) -> None:
        super().__init__(name="gemini", model_name="gemini-2.5-flash")
        self.called = False

    async def generate_itinerary(self, *, system_instruction: str, prompt: str) -> dict:
        return {"itinerary": []}

    async def extract_structured(self, *, system_instruction: str, prompt: str, schema):
        self.called = True
        return {
            "destination": "Zermatt",
            "origin": None,
            "number_of_days": 4,
            "travelers": 2,
            "itinerary_type": "Adventure",
            "budget": None,
            "preferences": ["alpine trains", "fondue"],
            "assistant_message": "Zermatt in 4 days for 2 sounds magical. Just share your departure city and budget tier.",
            "follow_up_questions": [
                {
                    "field": "origin",
                    "question": "Which city are you flying or training from?",
                    "placeholder": "e.g., Zurich, London, Mumbai",
                    "options": ["Zurich", "London", "Mumbai"],
                },
                {
                    "field": "budget",
                    "question": "What budget comfort level do you prefer?",
                    "placeholder": "Low, Medium, or High",
                    "options": ["Low", "Medium", "High"],
                },
            ],
        }


class StubPlannerStore:
    def __init__(self) -> None:
        self.journals: dict[str, PlannerJournalDetail] = {}
        self.places: dict[str, SavedPlaceItem] = {}

    async def list_journals(self, *, user, access_token):
        return [
            PlannerJournalSummary(
                id=j.id,
                title=j.title,
                active_destination=j.active_destination,
                created_at=j.created_at,
                updated_at=j.updated_at,
            )
            for j in self.journals.values()
        ]

    async def get_journal(self, *, user, access_token, journal_id):
        return self.journals.get(journal_id)

    async def upsert_journal(self, *, user, access_token, payload):
        now = datetime.now(tz=timezone.utc)
        jid = payload.journal_id or f"journal-{len(self.journals) + 1}"
        detail = PlannerJournalDetail(
            id=jid,
            title=payload.title,
            active_destination=payload.active_destination,
            spreads=payload.spreads,
            messages=payload.messages,
            trip_request=payload.trip_request,
            trip_data=payload.trip_data,
            created_at=now,
            updated_at=now,
        )
        self.journals[jid] = detail
        return detail

    async def delete_journal(self, *, user, access_token, journal_id):
        return self.journals.pop(journal_id, None) is not None

    async def list_saved_places(self, *, user, access_token):
        return list(self.places.values())

    async def upsert_saved_place(self, *, user, access_token, payload):
        now = datetime.now(tz=timezone.utc)
        item = SavedPlaceItem(
            id=f"sp-{len(self.places) + 1}",
            place_key=payload.place_key,
            kind=payload.kind,
            destination=payload.destination,
            place=payload.place,
            created_at=now,
        )
        self.places[payload.place_key] = item
        return item

    async def delete_saved_place(self, *, user, access_token, place_key):
        return self.places.pop(place_key, None) is not None


def test_destination_currency_auto_detection_uses_word_boundaries():
    assert infer_destination_currency("Banaras") == "INR"
    assert infer_destination_currency("Kyoto") == "JPY"
    assert infer_destination_currency("Lisbon") == "EUR"
    assert infer_destination_currency("London") == "GBP"
    assert infer_destination_currency("Banaras", "2 days in Banaras in USD") == "USD"
    assert infer_destination_currency("Tokyo", "budget in INR") == "INR"
    # Word-boundary regressions (CRIT-03)
    assert infer_destination_currency("Fukuoka") == "USD"  # must not match 'uk' -> GBP
    assert infer_destination_currency("Ukraine") == "USD"  # must not match 'uk' -> GBP
    assert infer_destination_currency("Niagara Falls") == "USD"  # must not match 'agra' -> INR
    assert infer_destination_currency("Kilimanjaro") == "USD"  # must not match 'lima' -> PEN
    assert infer_destination_currency("London", "A week in Europe starting in London") == "GBP"  # must not match 'eur' inside 'Europe'


def test_default_model_config_avoids_deprecated_404_models():
    defaults = Settings()
    assert defaults.gemini_model == "gemini-3.5-flash-lite"
    assert defaults.gemini_fast_model == "gemini-3.5-flash-lite"
    assert defaults.gemini_pro_model == "gemini-4-hydrogen"
    assert defaults.groq_fast_model == "openai/gpt-oss-120b"


def test_budget_amount_is_not_double_converted_in_local_currency():
    # CRIT-02 regression: 20,000 INR must stay 20,000 INR, not 20,000 * 85
    req = TripPlanRequest(
        destination="Banaras",
        origin="Delhi",
        number_of_days=2,
        travelers=2,
        itinerary_type="City Experiences",
        budget="Low",
        budget_amount=20000,
        currency="INR",
    )
    breakdown = compute_cost_breakdown(
        request=req,
        itinerary_days=[],
        flights=[],
        stays=[],
        transport_options=[],
        selected_flight_id=None,
        selected_stay_id=None,
        selected_transport_id=None,
        fx_rate=85.0,
        fx_fetched_at=datetime.now(tz=timezone.utc),
        target_currency="INR",
    )
    assert breakdown.currency == "INR"
    assert breakdown.budget_target == 20000


def test_explore_place_url_validation_and_journal_size_cap():
    # CRIT-04 regressions: reject javascript: XSS, localhost/private IPs, and >256KB journal blobs
    with pytest.raises(ValidationError):
        ExplorePlaceCard(id="p1", title="Bad Link", provider_url="javascript:alert(1)")

    with pytest.raises(ValidationError):
        ExplorePlaceCard(id="p2", title="SSRF Link", provider_url="http://127.0.0.1:8000/admin")

    valid = ExplorePlaceCard(
        id="p3",
        title="Safe Link",
        provider_url="https://www.booking.com/searchresults.html?ss=Kyoto",
    )
    assert valid.provider_url.startswith("https://")

    with pytest.raises(ValidationError):
        PlannerJournalUpsertRequest(
            title="Oversized Journal",
            spreads=[{"blob": "x" * 270_000}],
        )


def test_get_fx_rate_falls_back_to_open_er_api_and_planner_store_helpers():
    # WARN-06 coverage
    def handler(request: httpx.Request) -> httpx.Response:
        if "frankfurter.app" in str(request.url):
            return httpx.Response(404, json={"message": "not found"})
        if "open.er-api.com" in str(request.url):
            return httpx.Response(200, json={"rates": {"AED": 3.6725}})
        return httpx.Response(404)

    rate, fetched_at, ok = asyncio.run(
        get_fx_rate("USD", "AED", transport=httpx.MockTransport(handler))
    )
    assert ok is True
    assert fetched_at is not None
    assert rate == pytest.approx(3.6725)

    unconfigured = SupabasePlannerStore(supabase_url=None, supabase_anon_key=None)
    with pytest.raises(PlannerStoreError) as exc_info:
        unconfigured._authed_client("tok")  # noqa: SLF001
    assert exc_info.value.status_code == 503

    now_iso = datetime.now(tz=timezone.utc).isoformat()
    detail = SupabasePlannerStore._to_journal_detail(  # noqa: SLF001
        {
            "id": "j-1",
            "title": "Kyoto Journal",
            "active_destination": "Kyoto",
            "spreads_json": [{"destination": "Kyoto"}],
            "messages_json": [],
            "created_at": now_iso,
            "updated_at": now_iso,
        }
    )
    assert detail.id == "j-1"
    assert detail.spreads[0]["destination"] == "Kyoto"


def test_chat_intake_uses_live_llm_and_merges_answers():
    provider = StubIntakeLLMProvider()
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id="user-1", email="traveler@example.com"
    )
    app.dependency_overrides[get_orchestrator] = lambda: TripPlanningOrchestrator(
        providers=[provider],
    )
    client = TestClient(app)

    first = client.post(
        "/api/trips/intake",
        json={"prompt": "4 days in Zermatt for 2 travelers loving alpine trains"},
    )
    assert first.status_code == 200
    assert provider.called is True
    data = first.json()["data"]
    assert data["ready_to_plan"] is False
    assert data["extracted_spec"]["destination"] == "Zermatt"
    assert set(data["missing_fields"]) == {"origin", "budget"}
    assert "Zurich" in data["follow_up_questions"][0]["options"]

    second = client.post(
        "/api/trips/intake",
        json={
            "prompt": "4 days in Zermatt for 2 travelers loving alpine trains",
            "current_spec": data["extracted_spec"],
            "answers": {"origin": "Zurich", "budget": "Medium"},
        },
    )
    assert second.status_code == 200
    done_data = second.json()["data"]
    assert done_data["ready_to_plan"] is True
    assert done_data["trip_request"]["destination"] == "Zermatt"
    assert done_data["trip_request"]["origin"] == "Zurich"


def test_planner_journals_and_saved_places_require_auth_and_crud():
    app = create_app()
    unauthed = TestClient(app)
    assert unauthed.get("/api/planner/journals").status_code == 401
    assert unauthed.get("/api/planner/saved-places").status_code == 401

    store = StubPlannerStore()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id="user-1", email="traveler@example.com"
    )
    app.dependency_overrides[get_access_token] = lambda: "token-123"
    app.dependency_overrides[get_planner_store] = lambda: store
    client = TestClient(app)

    # Upsert journal
    create_j = client.post(
        "/api/planner/journals",
        json={
            "title": "Kyoto · 4 Days",
            "active_destination": "Kyoto",
            "spreads": [{"destination": "Kyoto"}],
            "messages": [{"role": "user", "content": "Four days in Kyoto"}],
        },
    )
    assert create_j.status_code == 200
    jid = create_j.json()["data"]["id"]

    # List & fetch journal
    assert len(client.get("/api/planner/journals").json()["data"]) == 1
    assert client.get(f"/api/planner/journals/{jid}").json()["data"]["title"] == "Kyoto · 4 Days"

    # Upsert saved place
    save_p = client.post(
        "/api/planner/saved-places",
        json={
            "place_key": "kyoto-nanzenji",
            "kind": "place",
            "destination": "Kyoto",
            "place": {
                "id": "kyoto-nanzenji",
                "kind": "place",
                "title": "Nanzen-ji",
                "subtitle": "Moss gardens",
                "neighborhood": "Higashiyama",
                "best_hour": "07:00 AM",
                "note": "Quiet morning stroll",
                "accent": "#F7E7E4",
                "trust_level": "ESTIMATED",
            },
        },
    )
    assert save_p.status_code == 200
    assert len(client.get("/api/planner/saved-places").json()["data"]) == 1

    # Delete saved place & journal
    assert client.delete("/api/planner/saved-places/kyoto-nanzenji").status_code == 200
    assert len(client.get("/api/planner/saved-places").json()["data"]) == 0
    assert client.delete(f"/api/planner/journals/{jid}").status_code == 200
    assert len(client.get("/api/planner/journals").json()["data"]) == 0


def test_resolve_trip_currency_priority_origin_then_browser_country_then_destination():
    # 1. Explicit currency in prompt wins over origin & user_currency
    assert (
        resolve_trip_currency(
            origin="Delhi",
            destination="Banaras",
            user_currency="INR",
            prompt="2 days Delhi to Banaras in USD",
        )
        == "USD"
    )
    # 2. Departure city (origin) wins over browsing country & destination
    assert (
        resolve_trip_currency(
            origin="Delhi",
            destination="Kyoto",
            user_currency="GBP",
        )
        == "INR"
    )
    assert (
        resolve_trip_currency(
            origin="London",
            destination="Goa",
            user_currency="INR",
        )
        == "GBP"
    )
    # Uppercase IATA codes work for departure hubs, without false-matching lowercase "del"
    assert resolve_trip_currency(origin="DEL", destination="VNS") == "INR"
    assert resolve_trip_currency(origin="Playa del Carmen", destination="Tulum") == "USD"

    # 3. Unmapped or omitted departure falls back to browsing country (user_currency)
    assert (
        resolve_trip_currency(
            origin="Siliguri",
            destination="Patagonia",
            user_currency="INR",
        )
        == "INR"
    )
    assert (
        resolve_trip_currency(
            origin=None,
            destination="Kyoto",
            user_currency="INR",
        )
        == "INR"
    )

    # 4. Destination fallback when neither origin nor user_currency is provided
    assert resolve_trip_currency(origin=None, destination="Banaras") == "INR"
    assert resolve_trip_currency(origin=None, destination="Kyoto") == "JPY"

    # 5. Ultimate fallback
    assert resolve_trip_currency(origin=None, destination="Patagonia") == "USD"


def test_get_fx_rate_indicative_fallback_and_timeout_resilience():
    # Case 1: Frankfurter times out, open.er-api succeeds
    def timeout_then_ok(request: httpx.Request) -> httpx.Response:
        if "frankfurter.app" in str(request.url):
            raise httpx.ConnectTimeout("frankfurter timed out")
        if "open.er-api.com" in str(request.url):
            return httpx.Response(200, json={"rates": {"INR": 84.5}})
        return httpx.Response(404)

    rate, fetched_at, ok = asyncio.run(
        get_fx_rate("USD", "INR", transport=httpx.MockTransport(timeout_then_ok))
    )
    assert ok is True
    assert fetched_at is not None
    assert rate == pytest.approx(84.5)

    # Case 2: Both live FX APIs fail -> indicative fallback preserves INR instead of reverting to USD
    def both_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    fb_rate, fb_fetched_at, fb_ok = asyncio.run(
        get_fx_rate("USD", "INR", transport=httpx.MockTransport(both_fail))
    )
    assert fb_ok is False
    assert fb_fetched_at is None
    assert fb_rate == pytest.approx(85.0)

    req = TripPlanRequest(
        destination="Banaras",
        origin="Delhi",
        number_of_days=2,
        travelers=2,
        itinerary_type="City Experiences",
        budget="Low",
        currency="INR",
    )
    breakdown = compute_cost_breakdown(
        request=req,
        itinerary_days=[],
        flights=[],
        stays=[],
        transport_options=[],
        selected_flight_id=None,
        selected_stay_id=None,
        selected_transport_id=None,
        fx_rate=fb_rate,
        fx_fetched_at=fb_fetched_at,
        target_currency="INR",
    )
    assert breakdown.currency == "INR"
    assert breakdown.fx_rate_from_usd == pytest.approx(85.0)
    assert any("indicative fallback rate" in note for note in breakdown.pricing_notes)


def test_intake_and_explore_honor_origin_and_user_currency():
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id="user-1", email="traveler@example.com"
    )
    app.dependency_overrides[get_orchestrator] = lambda: TripPlanningOrchestrator(
        providers=[],
    )
    client = TestClient(app)

    # India-to-India trip resolves to INR from departure city
    india_res = client.post(
        "/api/trips/intake",
        json={
            "prompt": "2 day low budget trip from Delhi to Banaras for 2 travelers",
            "user_currency": "USD",
        },
    )
    assert india_res.status_code == 200
    assert india_res.json()["data"]["trip_request"]["currency"] == "INR"

    # Unmapped origin falls back to browser country currency (user_currency)
    browser_res = client.post(
        "/api/trips/intake",
        json={
            "prompt": "3 day medium budget trip from Siliguri to Patagonia for 2 travelers",
            "user_currency": "INR",
        },
    )
    assert browser_res.status_code == 200
    assert browser_res.json()["data"]["trip_request"]["currency"] == "INR"

    # Explore uses user_currency when no departure city is specified
    explore_res = client.post(
        "/api/trips/explore",
        json={"query": "Patagonia", "user_currency": "INR"},
    )
    assert explore_res.status_code == 200
    spread = explore_res.json()["data"]
    assert spread["suggested_trip_request"]["currency"] == "INR"
    assert any("₹" in (stay.get("estimated_price") or "") for stay in spread["stays"])
