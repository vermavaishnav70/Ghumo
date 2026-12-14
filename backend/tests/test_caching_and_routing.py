import asyncio
from datetime import datetime, timezone

import httpx

from app.prompts.registry import get_prompt, list_active_prompt_versions
from app.schemas.trips import (
    Activity,
    DayPlan,
    FlightOption,
    GuardrailReport,
    TripEditRequest,
    TripPlanData,
    TripPlanRequest,
)
from app.services.cache import TTLCache
from app.services.orchestrator import TripPlanningOrchestrator
from app.services.prompts import build_trip_edit_prompt, build_trip_prompt
from app.services.providers.base import AIProvider
from app.services.providers.router import ModelRouter
from app.services.travel_tools import _query_tavily_live_context


class UsageStubProvider(AIProvider):
    def __init__(self, name: str, model_name: str) -> None:
        super().__init__(name=name, model_name=model_name)
        self.call_count = 0

    async def generate_itinerary(self, *, system_instruction: str, prompt: str) -> dict:
        self.call_count += 1
        self.last_usage = {
            "input_tokens": 1350,
            "output_tokens": 420,
            "cached_input_tokens": 1080,
        }
        return {
            "itinerary": [
                {
                    "day": "Day 1",
                    "activities": [
                        {
                            "time": "09:00 AM",
                            "name": "Sensoji Temple",
                            "location": "Asakusa, Tokyo",
                            "price": 15,
                            "duration": "2 hours",
                            "description": "Visit Tokyo's historic temple complex.",
                        }
                    ],
                }
            ]
        }


def test_prompt_registry_returns_versioned_templates() -> None:
    versions = list_active_prompt_versions()
    assert "planner" in versions and versions["planner"].startswith("v1.0.0@")
    assert "editor" in versions and versions["editor"].startswith("v1.0.0@")
    assert "extractor" in versions and versions["extractor"].startswith("v1.0.0@")
    planner = get_prompt("planner")
    assert planner.model_tier == "standard"
    assert len(planner.system) > 500


def test_prompts_use_static_first_prefix_and_strip_volatile_edit_blobs() -> None:
    req_tokyo = TripPlanRequest(
        destination="Tokyo",
        origin="Mumbai",
        number_of_days=3,
        itinerary_type="Foodie",
        budget="Medium",
    )
    req_paris = TripPlanRequest(
        destination="Paris",
        origin="London",
        number_of_days=5,
        itinerary_type="Culture",
        budget="High",
    )

    p1 = build_trip_prompt(req_tokyo, "Clear skies")
    p2 = build_trip_prompt(req_paris, "Light rain")

    marker = "--- Trip Specification (Dynamic Request Data) ---"
    assert marker in p1 and marker in p2
    assert p1.index("JSON schema:") < p1.index("Destination:")
    assert p1.split(marker)[0] == p2.split(marker)[0]

    current = TripPlanData(
        itinerary=[
            DayPlan(
                day="Day 1",
                activities=[
                    Activity(
                        time="09:00 AM",
                        name="Old Town Walk",
                        location="Tokyo",
                        price=0,
                        duration="2 hours",
                        description="Explore morning markets.",
                    )
                ],
            )
        ],
        flights=[
            FlightOption(
                id="f-volatile",
                airline="Volatile Air",
                flight_number="VA-999",
                origin="BOM",
                destination="TYO",
                departure_time="08:00",
                arrival_time="16:00",
                duration="8h",
                stops=0,
                price_per_person=500,
                total_price=500,
                cancellation_terms="Flexible",
                rating=4.5,
                fit_score=90,
                fit_reason="Fast",
                source_name="Estimator",
                booking_url="https://www.google.com/travel/flights",
                fetched_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
            )
        ],
        guardrail_report=GuardrailReport(passed=True, tool_calls_used=3),
    )

    edit_prompt = build_trip_edit_prompt(
        TripEditRequest(
            trip_request=req_tokyo,
            current_itinerary=current,
            message="Swap morning walk for indoor museum",
        ),
        weather_summary="Rain showers",
    )
    assert edit_prompt.index("JSON schema:") < edit_prompt.index("Current itinerary JSON:")
    assert edit_prompt.rstrip().endswith("User edit request: Swap morning walk for indoor museum")
    assert "f-volatile" not in edit_prompt
    assert "guardrail_report" not in edit_prompt


def test_ttl_cache_sqlite_persistence_and_tavily_credit_savings(tmp_path) -> None:
    db_file = str(tmp_path / "ttl_cache.db")
    cache_a = TTLCache(db_path=db_file)
    cache_a.set("k1", {"hello": "world"}, ttl_seconds=60)
    assert cache_a.get("k1") == {"hello": "world"}

    # Re-open SQLite cache to verify persistence
    cache_b = TTLCache(db_path=db_file)
    assert cache_b.get("k1") == {"hello": "world"}
    assert cache_b.stats()["hits"] == 1

    # Expired entries return None
    cache_b.set("k_expired", {"x": 1}, ttl_seconds=1)
    with cache_b._lock:  # noqa: SLF001
        cache_b._conn.execute(  # noqa: SLF001
            "UPDATE ttl_cache SET expires_at = 1.0 WHERE cache_key = 'k_expired'"
        )
        cache_b._conn.commit()  # noqa: SLF001
    assert cache_b.get("k_expired") is None

    # Tavily live context uses cache on second call with 0 credits spent
    from app.services.guardrails import ToolCallBudget

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://www.booking.com/tokyo",
                        "title": "Tokyo Stays",
                        "content": "Boutique stays average $150/night.",
                    }
                ]
            },
        )

    async def _run_tavily_twice() -> None:
        nonlocal calls
        orig_async_client = httpx.AsyncClient
        transport = httpx.MockTransport(handler)

        class PatchedClient(httpx.AsyncClient):
            def __init__(self, *args, **kwargs):
                kwargs["transport"] = transport
                super().__init__(*args, **kwargs)

        httpx.AsyncClient = PatchedClient  # type: ignore[misc]
        try:
            b1 = ToolCallBudget(max_tavily_calls=6)
            res1 = await _query_tavily_live_context("tokyo hotels", "tvly-test", budget=b1, cache=cache_b)
            assert len(res1) == 1
            assert b1.tavily_calls_used == 1

            b2 = ToolCallBudget(max_tavily_calls=6)
            res2 = await _query_tavily_live_context("tokyo hotels", "tvly-test", budget=b2, cache=cache_b)
            assert len(res2) == 1
            assert b2.tavily_calls_used == 0
            assert calls == 1
        finally:
            httpx.AsyncClient = orig_async_client  # type: ignore[misc]

    asyncio.run(_run_tavily_twice())


def test_model_router_and_plan_cache_hit_telemetry() -> None:
    fast_p = UsageStubProvider("gemini", "gemini-2.5-flash-lite")
    std_p = UsageStubProvider("gemini", "gemini-2.5-flash")
    pro_p = UsageStubProvider("gemini", "gemini-2.5-pro")

    router = ModelRouter(
        tier_providers={
            "fast": [fast_p],
            "standard": [std_p],
            "pro": [pro_p],
        }
    )

    simple_req = TripPlanRequest(
        destination="Tokyo",
        origin="Mumbai",
        number_of_days=3,
        itinerary_type="Foodie",
        budget="Medium",
    )
    complex_req = TripPlanRequest(
        destination="Tokyo",
        origin="Mumbai",
        number_of_days=8,
        itinerary_type="Foodie",
        budget="High",
        preferences=["Foodie", "Culture", "Nature", "Nightlife"],
    )

    assert router.select_tier(simple_req, task="intake") == "fast"
    assert router.select_tier(simple_req, task="plan") == "standard"
    assert router.select_tier(complex_req, task="plan") == "pro"

    orchestrator = TripPlanningOrchestrator(
        tier_providers={
            "fast": [fast_p],
            "standard": [std_p],
            "pro": [pro_p],
        },
        cache=TTLCache(),
    )

    first = asyncio.run(orchestrator.plan_trip(simple_req))
    assert first.meta.model_tier == "standard"
    assert first.meta.model == "gemini-2.5-flash"
    assert first.meta.input_tokens == 1350
    assert first.meta.cached_input_tokens == 1080
    assert first.meta.cache_hit is False
    assert "planner" in first.meta.prompt_versions
    assert std_p.call_count == 1

    second = asyncio.run(orchestrator.plan_trip(simple_req))
    assert second.meta.cache_hit is True
    assert second.meta.input_tokens == 0
    assert std_p.call_count == 1

    escalated = asyncio.run(orchestrator.plan_trip(complex_req))
    assert escalated.meta.model_tier == "pro"
    assert escalated.meta.model == "gemini-2.5-pro"
    assert pro_p.call_count == 1
