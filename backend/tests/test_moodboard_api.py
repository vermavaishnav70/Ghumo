import asyncio
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.dependencies import get_current_user, get_orchestrator
from app.domains.journals.schemas import PlannerJournalDetail, PlannerJournalUpsertRequest
from app.main import create_app
from app.schemas.auth import AuthenticatedUser
from app.services import geocode_service, photo_service
from app.services.orchestrator import TripPlanningOrchestrator
from app.services.providers.base import AIProvider


class StubBoardLLMProvider(AIProvider):
    def __init__(self) -> None:
        super().__init__(name="gemini", model_name="gemini-3.5-flash-lite")
        self.calls: list[str] = []

    async def generate_itinerary(self, *, system_instruction: str, prompt: str) -> dict:
        return {"itinerary": []}

    async def extract_structured(self, *, system_instruction: str, prompt: str, schema):
        self.calls.append(schema.__name__)
        if schema.__name__ == "_LLMBoardAgentPlan":
            return {
                "message": "Grouped Kyoto stops into 2 relaxed days and added a dinner alley.",
                "updates": [
                    {
                        "id": "p-1",
                        "day": "Day 1",
                        "time": "Morning",
                        "note": "Walk the brick aqueduct before 8am",
                    },
                    {
                        "id": "s-1",
                        "recommended": True,
                        "note": "Quiet courtyard ryokan pick",
                    },
                ],
                "remove": ["p-drop"],
                "add": [
                    {
                        "name": "Pontocho Alley",
                        "subject": "Pontocho Alley Kyoto lanterns",
                        "place": "Kyoto",
                        "kind": "place",
                        "day": "Day 1",
                        "time": "Evening",
                        "note": "Lantern-lit riverside dinner walk",
                    }
                ],
            }
        if schema.__name__ == "_LLMAskResponse":
            return {
                "answer": "Try Weekenders Coffee tucked behind a parking lot in Nakagyo, then stroll down Teramachi.",
                "places": [
                    {
                        "name": "Weekenders Coffee Tominokoji",
                        "subject": "Weekenders Coffee Kyoto courtyard",
                        "note": "Minimalist standing espresso bar in a tiny garden.",
                        "kind": "place",
                    },
                    {
                        "name": "Kurasu Kyoto",
                        "subject": "Kurasu coffee Kyoto",
                        "note": "Bright pour-over counter near Kyoto Station.",
                        "kind": "place",
                    },
                ],
            }
        return None


def _make_authed_client(*, providers: list[AIProvider] | None = None) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id="user-moodboard-1", email="traveler@example.com"
    )
    app.dependency_overrides[get_orchestrator] = lambda: TripPlanningOrchestrator(
        providers=providers or [],
    )
    return TestClient(app)


def test_config_exposes_photo_api_keys():
    settings = get_settings()
    assert isinstance(settings.unsplash_access_key, str)
    assert isinstance(settings.pexels_api_key, str)


def test_photo_service_named_order_skips_svg_and_caches():
    photo_service.clear_photo_cache()
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        hits.append(url)
        if "en.wikipedia.org" in url:
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": {
                            "1": {
                                "index": 1,
                                "title": "Kiyomizu-dera",
                                "fullurl": "https://en.wikipedia.org/wiki/Kiyomizu-dera",
                                "thumbnail": {
                                    "source": "https://upload.wikimedia.org/wikipedia/commons/map_diagram.svg"
                                },
                            },
                            "2": {
                                "index": 2,
                                "title": "Kiyomizu-dera Temple",
                                "fullurl": "https://en.wikipedia.org/wiki/Kiyomizu-dera",
                                "thumbnail": {
                                    "source": "https://upload.wikimedia.org/wikipedia/commons/kiyomizu.jpg"
                                },
                            },
                        }
                    }
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    first = asyncio.run(photo_service.resolve_photo("Kiyomizu-dera Kyoto", kind="named", transport=transport))
    second = asyncio.run(photo_service.resolve_photo("Kiyomizu-dera Kyoto", kind="named", transport=transport))

    assert first is not None
    assert first["url"].endswith("kiyomizu.jpg")
    assert first["creator"] == "Wikipedia contributors"
    assert second == first
    assert len(hits) == 1  # second call served from TTL cache


def test_photo_service_scene_order_prefers_unsplash_then_pexels():
    photo_service.clear_photo_cache()
    visited: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        visited.append(host)
        if host == "api.unsplash.com":
            return httpx.Response(200, json={"results": []})
        if host == "api.pexels.com":
            return httpx.Response(
                200,
                json={
                    "photos": [
                        {
                            "alt": "Autumn street in Kyoto",
                            "photographer": "Kenji Sato",
                            "url": "https://www.pexels.com/photo/123/",
                            "src": {"large2x": "https://images.pexels.com/photos/123/kyoto.jpeg"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    result = asyncio.run(
        photo_service.resolve_photo(
            "Kyoto autumn street",
            kind="scene",
            unsplash_access_key="u-test-key",
            pexels_api_key="p-test-key",
            transport=httpx.MockTransport(handler),
        )
    )
    assert result is not None
    assert result["url"] == "https://images.pexels.com/photos/123/kyoto.jpeg"
    assert result["creator"] == "Kenji Sato"
    assert visited == ["api.unsplash.com", "api.pexels.com"]


def test_planner_photo_route_is_public(monkeypatch):
    async def fake_resolve(q: str, kind: str = "named", **_kwargs):
        return {
            "url": "https://images.unsplash.com/photo-kyoto.jpg",
            "title": q,
            "creator": "Test Photographer",
            "license": "Unsplash License",
            "landing": "https://unsplash.com/photos/kyoto",
        }

    monkeypatch.setattr("app.domains.explore.routes.resolve_photo", fake_resolve)
    client = TestClient(create_app())
    res = client.get("/api/planner/photo", params={"q": "Kyoto bamboo", "kind": "scene"})
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["url"] == "https://images.unsplash.com/photo-kyoto.jpg"


def test_geocode_service_bounded_viewbox_and_disk_cache(tmp_path: Path):
    geocode_service.clear_geocode_cache()
    cache_file = tmp_path / "geo_cache.json"
    requests_seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        requests_seen.append(params)
        q = params.get("q", "").lower()
        if q == "kyoto":
            return httpx.Response(
                200,
                json=[{"lat": "35.0116", "lon": "135.7681", "address": {"city": "Kyoto"}}],
            )
        if "nanzen" in q:
            return httpx.Response(
                200,
                json=[
                    {
                        "lat": "35.0112",
                        "lon": "135.7936",
                        "address": {"neighbourhood": "Sakyo Ward"},
                    }
                ],
            )
        return httpx.Response(200, json=[])

    transport = httpx.MockTransport(handler)
    pts = asyncio.run(
        geocode_service.geocode_places(
            ["Nanzen-ji"],
            near="Kyoto",
            transport=transport,
            min_interval_s=0.0,
            cache_path=cache_file,
        )
    )
    assert len(pts) == 1
    assert pts[0]["name"] == "Nanzen-ji"
    assert pts[0]["area"] == "Sakyo Ward"
    # Second request should have included bounded=1 and viewbox around Kyoto
    assert len(requests_seen) == 2
    assert requests_seen[1].get("bounded") == "1"
    assert "viewbox" in requests_seen[1]
    assert cache_file.exists()

    # Clear memory cache only; second call should read from disk cache without HTTP
    geocode_service.clear_geocode_cache()
    pts_cached = asyncio.run(
        geocode_service.geocode_places(
            ["Nanzen-ji"],
            near="Kyoto",
            transport=transport,
            min_interval_s=0.0,
            cache_path=cache_file,
        )
    )
    assert pts_cached == pts
    assert len(requests_seen) == 2


def test_planner_geocode_route(monkeypatch):
    async def fake_geocode(names: list[str], near: str | None = None, **_kwargs):
        return [{"name": names[0], "lat": 38.7139, "lon": -9.1394, "area": "Alfama"}]

    monkeypatch.setattr("app.domains.explore.routes.geocode_places", fake_geocode)
    client = TestClient(create_app())
    res = client.post(
        "/api/planner/geocode",
        json={"names": ["Miradouro de Santa Luzia"], "near": "Lisbon"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["points"][0]["area"] == "Alfama"


def test_board_agent_and_ask_require_authentication():
    client = TestClient(create_app())
    agent_res = client.post(
        "/api/planner/itinerary/agent",
        json={"prompt": "Group by day", "items": []},
    )
    assert agent_res.status_code == 401

    ask_res = client.post(
        "/api/planner/ask",
        json={"prompt": "Where should I get coffee in Kyoto?"},
    )
    assert ask_res.status_code == 401


def test_board_agent_deterministic_fallback_organizes_days(monkeypatch):
    async def fake_batch(queries, **_kwargs):
        return [{"url": "https://images.unsplash.com/photo-added.jpg"} for _ in queries]

    monkeypatch.setattr("app.domains.itineraries.board_agent.resolve_photos_batch", fake_batch)
    client = _make_authed_client(providers=[])

    res = client.post(
        "/api/planner/itinerary/agent",
        json={
            "prompt": "Make these favourites into a 2-day plan",
            "days": 2,
            "seed": "Kyoto",
            "items": [
                {"id": "h1", "name": "Higashiyama Ryokan", "kind": "stay", "place": "Kyoto"},
                {"id": "p1", "name": "Nanzen-ji", "kind": "place", "place": "Kyoto"},
                {"id": "p2", "name": "Nishiki Market", "kind": "place", "place": "Kyoto"},
                {"id": "p3", "name": "Fushimi Inari", "kind": "place", "place": "Kyoto"},
            ],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    items = body["data"]["items"]
    assert body["data"]["message"]
    stays = [i for i in items if i["kind"] == "stay"]
    places = [i for i in items if i["kind"] == "place"]
    assert stays[0]["recommended"] is True
    assert all(p["day"] in ("Day 1", "Day 2") for p in places)
    assert all(p["time"] in ("Morning", "Afternoon", "Evening", "Night") for p in places)


def test_board_agent_llm_applies_updates_removals_and_photo_additions(monkeypatch):
    async def fake_batch(queries, **_kwargs):
        return [{"url": "https://images.unsplash.com/photo-pontocho.jpg"} for _ in queries]

    monkeypatch.setattr("app.domains.itineraries.board_agent.resolve_photos_batch", fake_batch)
    provider = StubBoardLLMProvider()
    client = _make_authed_client(providers=[provider])

    res = client.post(
        "/api/planner/itinerary/agent",
        json={
            "prompt": "Organize Kyoto, drop the mall, and add Pontocho dinner",
            "items": [
                {"id": "p-1", "name": "Nanzen-ji", "kind": "place", "place": "Kyoto"},
                {"id": "p-drop", "name": "Generic Mall", "kind": "place", "place": "Kyoto"},
                {"id": "s-1", "name": "Sowaka Kyoto", "kind": "stay", "place": "Kyoto"},
            ],
        },
    )
    assert res.status_code == 200
    data = res.json()["data"]
    ids = [it["id"] for it in data["items"]]
    assert "p-drop" not in ids
    p1 = next(it for it in data["items"] if it["id"] == "p-1")
    assert p1["day"] == "Day 1"
    assert p1["time"] == "Morning"
    s1 = next(it for it in data["items"] if it["id"] == "s-1")
    assert s1["recommended"] is True
    added = next(it for it in data["items"] if it["name"] == "Pontocho Alley")
    assert added["photoUrl"] == "https://images.unsplash.com/photo-pontocho.jpg"


def test_planner_ask_endpoint_llm_and_fallback(monkeypatch):
    async def fake_batch(queries, **_kwargs):
        return [{"url": f"https://images.unsplash.com/photo-{i}.jpg"} for i, _ in enumerate(queries)]

    monkeypatch.setattr("app.domains.itineraries.board_agent.resolve_photos_batch", fake_batch)

    # With LLM
    client = _make_authed_client(providers=[StubBoardLLMProvider()])
    res = client.post(
        "/api/planner/ask",
        json={
            "prompt": "Where should I get coffee in Kyoto?",
            "place": "Kyoto",
            "saved": ["Nanzen-ji"],
        },
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert "Weekenders" in data["answer"]
    assert len(data["places"]) == 2
    assert data["places"][0]["photoUrl"] == "https://images.unsplash.com/photo-0.jpg"

    # Without LLM (deterministic fallback)
    fallback_client = _make_authed_client(providers=[])
    res_fb = fallback_client.post(
        "/api/planner/ask",
        json={
            "prompt": "What else should I see in Kyoto?",
            "place": "Kyoto",
            "saved": ["Nanzen-ji & Philosopher’s Path"],
        },
    )
    assert res_fb.status_code == 200
    fb_data = res_fb.json()["data"]
    assert fb_data["answer"]
    assert len(fb_data["places"]) >= 1
    assert all(p["name"] != "Nanzen-ji & Philosopher’s Path" for p in fb_data["places"])


def test_enriched_explore_accepts_chat_context_and_dates(monkeypatch):
    async def fake_batch(queries, **_kwargs):
        return [{"url": f"https://images.unsplash.com/explore-{i}.jpg"} for i, _ in enumerate(queries)]

    monkeypatch.setattr("app.domains.explore.service.resolve_photos_batch", fake_batch)
    client = _make_authed_client(providers=[])

    res = client.post(
        "/api/trips/explore",
        json={
            "query": "Carry on from our chat about Kyoto",
            "chat_context": ["We love quiet gardens and matcha", "Going in November"],
            "dates": "Nov 12 – Nov 16",
        },
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["destination"] == "Kyoto"
    assert data["hero_photo_url"] == "https://images.unsplash.com/explore-0.jpg"
    assert data["hero_note"]
    assert len(data["map_stops"]) >= 3
    assert len(data["date_windows"]) == 3
    assert data["places"][0]["subject"]
    assert data["places"][0]["highlight"]
    assert data["places"][0]["photo_url"] == "https://images.unsplash.com/explore-1.jpg"


def test_chat_intake_accepts_moodboard_context_and_journal_schemas_persist_board():
    client = _make_authed_client(providers=[])
    res = client.post(
        "/api/trips/intake",
        json={
            "prompt": "Help me plan 4 days for 2 travelers on a medium budget from Mumbai",
            "active_destination": "Kyoto",
            "dates": "Nov 10 – Nov 14",
            "explore_prompts": ["Kyoto in autumn"],
            "board_items": [{"id": "p1", "name": "Nanzen-ji", "kind": "place"}],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["extracted_spec"]["destination"] == "Kyoto"

    # Journal schemas accept optional board_items & dates while staying backward compatible
    req = PlannerJournalUpsertRequest(
        title="Kyoto Scrapbook",
        active_destination="Kyoto",
        board_items=[{"id": "p1", "name": "Nanzen-ji", "kind": "place", "day": "Day 1"}],
        dates="Nov 10 – Nov 14",
    )
    assert len(req.board_items) == 1
    assert req.dates == "Nov 10 – Nov 14"

    now = datetime.now(tz=timezone.utc)
    detail = PlannerJournalDetail(
        id="j-1",
        title="Kyoto Scrapbook",
        created_at=now,
        updated_at=now,
    )
    assert detail.board_items == []
    assert detail.dates is None


def test_supabase_auth_service_retries_transient_errors_and_returns_503_not_401():
    import pytest
    from types import SimpleNamespace
    from supabase_auth.errors import AuthInvalidJwtError, AuthRetryableError
    from app.services.auth import AuthServiceError, SupabaseAuthService

    service = SupabaseAuthService("https://example.supabase.co", "anon-key")

    # 1. Transient failure on first attempt, succeeds on retry -> returns user & caches
    calls = {"n": 0}

    class FlakyAuth:
        def get_user(self, token: str):
            calls["n"] += 1
            if calls["n"] == 1:
                raise AuthRetryableError("connection reset", 502)
            return SimpleNamespace(user=SimpleNamespace(id="u-123", email="a@b.com"))

    service._create_client = lambda: SimpleNamespace(auth=FlakyAuth())  # type: ignore[method-assign]
    user = service.get_user_for_token("valid.jwt.token")
    assert user.id == "u-123"
    assert calls["n"] == 2

    # Second call served from short TTL cache without hitting Supabase again
    user2 = service.get_user_for_token("valid.jwt.token")
    assert user2.id == "u-123"
    assert calls["n"] == 2

    # 2. Persistent network timeout -> 503 (NOT 401 session expired)
    service.clear_cache()

    class DownAuth:
        def get_user(self, token: str):
            raise httpx.ReadTimeout("timed out")

    service._client = None
    service._create_client = lambda: SimpleNamespace(auth=DownAuth())  # type: ignore[method-assign]
    with pytest.raises(AuthServiceError) as exc_503:
        service.get_user_for_token("another.jwt.token")
    assert exc_503.value.status_code == 503

    # 3. Genuine invalid JWT -> 401
    class InvalidAuth:
        def get_user(self, token: str):
            raise AuthInvalidJwtError("invalid jwt")

    service._client = None
    service._create_client = lambda: SimpleNamespace(auth=InvalidAuth())  # type: ignore[method-assign]
    with pytest.raises(AuthServiceError) as exc_401:
        service.get_user_for_token("bad.jwt.token")
    assert exc_401.value.status_code == 401


def test_board_agent_groups_places_by_geographic_distance(monkeypatch):
    async def fake_geocode(names: list[str], near: str | None = None, **_kwargs):
        # Two clusters in Kyoto: East (Higashiyama) ~135.79 lon, West (Arashiyama) ~135.67 lon
        coords = {
            "Nanzen-ji": (35.0112, 135.7936),
            "Kiyomizu-dera": (34.9949, 135.7850),
            "Arashiyama Bamboo Grove": (35.0170, 135.6713),
            "Tenryu-ji": (35.0156, 135.6738),
        }
        return [
            {"name": n, "lat": coords[n][0], "lon": coords[n][1], "area": "Kyoto"}
            for n in names
            if n in coords
        ]

    monkeypatch.setattr("app.domains.itineraries.board_agent.geocode_places", fake_geocode)
    client = _make_authed_client(providers=[])

    # Pass items intentionally interleaved (East, West, East, West)
    res = client.post(
        "/api/planner/itinerary/agent",
        json={
            "prompt": "Group these stops into 2 days",
            "days": 2,
            "seed": "Kyoto",
            "items": [
                {"id": "e1", "name": "Nanzen-ji", "kind": "place", "place": "Kyoto"},
                {"id": "w1", "name": "Arashiyama Bamboo Grove", "kind": "place", "place": "Kyoto"},
                {"id": "e2", "name": "Kiyomizu-dera", "kind": "place", "place": "Kyoto"},
                {"id": "w2", "name": "Tenryu-ji", "kind": "place", "place": "Kyoto"},
            ],
        },
    )
    assert res.status_code == 200
    items = res.json()["data"]["items"]
    day_by_id = {it["id"]: it["day"] for it in items}
    # East stops must be on the same day, West stops on the other day
    assert day_by_id["e1"] == day_by_id["e2"]
    assert day_by_id["w1"] == day_by_id["w2"]
    assert day_by_id["e1"] != day_by_id["w1"]


def test_photo_service_rejects_irrelevant_wikipedia_and_portraits_falls_through_to_unsplash():
    photo_service.clear_photo_cache()
    visited: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        visited.append(host)
        if host == "en.wikipedia.org":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": {
                            "1": {
                                "index": 1,
                                "title": "Unrelated Person",
                                "extract": "A politician from another country.",
                                "thumbnail": {
                                    "source": "https://upload.wikimedia.org/wikipedia/commons/John_portrait.jpg",
                                    "width": 800,
                                    "height": 800,
                                },
                            },
                            "2": {
                                "index": 2,
                                "title": "Spice Market Istanbul",
                                "extract": "Historic spice market in Istanbul.",
                                "thumbnail": {
                                    "source": "https://upload.wikimedia.org/wikipedia/commons/Istanbul_coat_of_arms.png",
                                    "width": 600,
                                    "height": 600,
                                },
                            },
                        }
                    }
                },
            )
        if host == "api.unsplash.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "alt_description": "Colorful Spice Bazaar stalls in Istanbul",
                            "width": 1600,
                            "height": 1067,
                            "urls": {"regular": "https://images.unsplash.com/photo-spice-istanbul.jpg"},
                            "user": {"name": "Deniz Kaya"},
                            "links": {"html": "https://unsplash.com/photos/spice-istanbul"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    result = asyncio.run(
        photo_service.resolve_photo(
            "Spice Market Istanbul",
            kind="named",
            unsplash_access_key="u-test-key",
            transport=httpx.MockTransport(handler),
        )
    )
    assert result is not None
    assert result["url"] == "https://images.unsplash.com/photo-spice-istanbul.jpg"
    assert visited == ["en.wikipedia.org", "api.unsplash.com"]


def test_geocode_compound_landmark_falls_back_to_primary_name(tmp_path: Path):
    geocode_service.clear_geocode_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        q = (request.url.params.get("q") or "").lower()
        if q == "kyoto":
            return httpx.Response(200, json=[{"lat": "35.0116", "lon": "135.7681", "address": {"city": "Kyoto"}}])
        if "&" in q:
            return httpx.Response(200, json=[])
        if "nanzen-ji" in q:
            return httpx.Response(
                200,
                json=[{"lat": "35.0112", "lon": "135.7936", "address": {"neighbourhood": "Higashiyama"}}],
            )
        return httpx.Response(200, json=[])

    pts = asyncio.run(
        geocode_service.geocode_places(
            ["Nanzen-ji & Philosopher's Path"],
            near="Kyoto",
            transport=httpx.MockTransport(handler),
            min_interval_s=0.0,
            cache_path=tmp_path / "compound_geo.json",
        )
    )
    assert len(pts) == 1
    assert pts[0]["name"] == "Nanzen-ji & Philosopher's Path"
    assert pts[0]["area"] == "Higashiyama"


def test_explore_non_travel_query_returns_general_answer_not_fake_destination():
    client = _make_authed_client(providers=[])

    for bad_query in ("cache", "what is a cache?", "asdfgh", "hello"):
        res = client.post("/api/trips/explore", json={"query": bad_query})
        assert res.status_code == 200
        body = res.json()
        assert body["success"] is True
        data = body["data"]
        assert data["response_mode"] == "general_answer"
        assert data["general_answer"]
        assert "cache valley" not in data["destination"].lower()
        assert data["places"] == []
        assert len(data["follow_ups"]) >= 2

    # Real travel query still returns a full spread
    ok_res = client.post("/api/trips/explore", json={"query": "Kyoto in autumn"})
    assert ok_res.status_code == 200
    ok_data = ok_res.json()["data"]
    assert ok_data["response_mode"] == "spread"
    assert ok_data["destination"] == "Kyoto"
    assert all("kyoto" in (p.get("subject") or "").lower() for p in ok_data["places"])


def test_chat_intake_parses_formatted_budget_slider_answer():
    client = _make_authed_client(providers=[])
    res = client.post(
        "/api/trips/intake",
        json={
            "prompt": "Plan 4 days from Mumbai to Kyoto for 2 travelers",
            "answers": {"budget": "Medium (₹56,000)"},
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    data = body["data"]
    assert data["ready_to_plan"] is True
    assert data["extracted_spec"]["budget"] == "Medium"
    assert data["extracted_spec"]["budget_amount"] == 56000
    assert data["trip_request"]["budget"] == "Medium"
    assert data["trip_request"]["budget_amount"] == 56000

    # Also verify Low tier with formatted currency
    res_low = client.post(
        "/api/trips/intake",
        json={
            "prompt": "Plan 3 days from Pune to Goa solo",
            "answers": {"budget": "Low (₹10,000)"},
        },
    )
    assert res_low.status_code == 200
    low_data = res_low.json()["data"]
    assert low_data["ready_to_plan"] is True
    assert low_data["extracted_spec"]["budget"] == "Low"
    assert low_data["extracted_spec"]["budget_amount"] == 10000
