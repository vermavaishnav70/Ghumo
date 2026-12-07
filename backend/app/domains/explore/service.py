from __future__ import annotations

import re
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core.logging import get_logger, log_event
from app.schemas.trips import (
    ExplorePlaceCard,
    ExploreSpreadData,
    TripIntakeRequest,
    TripPlanRequest,
)
from app.services.cache import TTLCache, make_cache_key
from app.services.external_tools import (
    discover_osm_places,
    get_fx_rate,
    resolve_trip_currency,
)
from app.services.guardrails import guard_text_input
from app.services.photo_service import PhotoKind, resolve_photos_batch
from app.services.providers.router import ModelRouter
from app.services.travel_tools import discover_stays, parse_trip_intake
from app.services.weather import WEATHER_CODE_MAP

logger = get_logger("wanderlust.explore")
TTL_AMBIENT_WEATHER = 900
TTL_EXPLORE_SPREAD = 1800

EXPLORE_SYSTEM_INSTRUCTION = (
    "You are Ghumo's editorial travel researcher. Given a traveler's destination, mood, "
    "or season prompt, craft a vivid, grounded travel spread with 4 specific real-world "
    "places (neighborhoods, landmarks, cafes, markets, or scenic walks — NEVER generic "
    "placeholders like 'Historic Core Walk') and 3 natural follow-up trip ideas. "
    "If the user's input is NOT a real travel destination, trip mood, or travel request "
    "(e.g. a random tech word like 'cache', gibberish, or a general non-travel question), "
    "set is_travel_destination=false, provide a brief helpful general_answer, and NEVER "
    "hallucinate or force-match a fake destination name. "
    "Never invent confirmed ticket/hotel prices or claim bookings are confirmed. "
    "Keep headlines crisp (under 90 chars), editorial_lead warm and concise (2-3 sentences), "
    "and each place note practical and evocative (1-2 sentences)."
)

_NON_TRAVEL_TERMS = {
    "cache", "caching", "redis", "docker", "kubernetes", "k8s", "json", "yaml", "xml",
    "html", "css", "javascript", "typescript", "python", "java", "rust", "golang", "sql",
    "postgres", "mysql", "mongodb", "supabase", "graphql", "rest", "api", "sdk", "cli",
    "git", "github", "npm", "vite", "react", "fastapi", "uvicorn", "nginx", "linux",
    "localhost", "http", "https", "jwt", "oauth", "token", "auth", "session", "cookie",
    "debug", "error", "bug", "test", "testing", "ping", "pong", "foo", "bar", "baz",
    "null", "none", "undefined", "nan", "true", "false", "asdf", "qwerty", "zxcv",
    "lorem", "ipsum", "hello", "hi", "hey", "yo", "sup", "thanks", "thank", "ok", "okay",
    "help", "menu", "settings", "login", "logout", "signup", "password", "admin",
}

_TRAVEL_INTENT_WORDS = {
    "trip", "travel", "visit", "explore", "vacation", "holiday", "itinerary", "weekend",
    "days", "day", "nights", "night", "hotel", "stay", "stays", "ryokan", "hostel",
    "beach", "beaches", "mountain", "mountains", "island", "islands", "coast", "coastal",
    "hike", "hiking", "trek", "trail", "food", "foodie", "cafe", "cafes", "coffee",
    "museum", "temple", "shrine", "garden", "gardens", "market", "autumn", "spring",
    "summer", "winter", "blossom", "foliage", "warm", "sunny", "snow", "ski", "surf",
    "architecture", "history", "culture", "romantic", "solo", "family", "couple",
    "budget", "luxury", "escape", "getaway", "roadtrip", "flight", "flights", "train",
}

_GENERAL_CONVERSATIONAL_PATTERNS = (
    re.compile(r"^(?:hi|hello|hey|yo|good\s+(?:morning|afternoon|evening))\b[!.?\s]*$", re.IGNORECASE),
    re.compile(r"^(?:who|what)\s+are\s+you\b", re.IGNORECASE),
    re.compile(r"^how\s+are\s+you\b", re.IGNORECASE),
    re.compile(r"^what\s+can\s+you\s+do\b", re.IGNORECASE),
    re.compile(r"^what\s+is\s+(?:a\s+|an\s+|the\s+)?(?:cache|api|jwt|token|redis|docker|sql|json)\b", re.IGNORECASE),
)


def _detect_non_travel_query(sanitized_query: str) -> tuple[bool, str | None]:
    """Return (is_non_travel, general_answer) when input isn't a real travel/explore prompt."""
    clean = " ".join(sanitized_query.split()).strip()
    if not clean:
        return True, (
            "Tell me a city, region, or travel mood — like \"Kyoto in autumn\" or "
            "\"warm coastal weekend\" — and I'll build a visual moodboard for you."
        )

    lower = clean.lower().strip(" ?!.,;:")
    words = re.findall(r"[a-z0-9]+", lower)
    if not words:
        return True, (
            "I didn't recognize a destination in that message. Try a place or vibe like "
            "\"Kyoto in autumn\", \"Lisbon miradouros\", or \"5 days in Cusco\"."
        )

    for pattern in _GENERAL_CONVERSATIONAL_PATTERNS:
        if pattern.search(clean):
            return True, (
                "I'm Ghumo's visual travel moodboard — give me a destination, season, or vibe "
                "(like \"Kyoto in autumn\" or \"food-focused weekend in Lisbon\") and I'll curate "
                "places, a sketch route map, date windows, and stays."
            )

    has_travel_intent = any(w in _TRAVEL_INTENT_WORDS for w in words)
    has_curated = any(k in lower for k in CURATED_SPREADS)
    if has_curated:
        return False, None

    # Exact single or multi-word non-travel/tech terms with no travel context
    # (ignoring conversational question fillers like "what is", "explain", "how does").
    _question_fillers = {
        "what", "is", "are", "a", "an", "the", "how", "does", "do", "to",
        "explain", "define", "tell", "me", "about", "work", "works", "mean", "means",
    }
    meaningful_words = [w for w in words if w not in _question_fillers]
    if meaningful_words and not has_travel_intent and all(w in _NON_TRAVEL_TERMS for w in meaningful_words):
        return True, (
            f"\"{clean}\" doesn't look like a travel destination. Try searching for a city, "
            "country, or travel vibe — for example \"Kyoto in autumn\", \"Lisbon weekend\", "
            "or \"warm beaches in December\"."
        )

    # Obvious keyboard mash / gibberish (repeated chars, home-row mash, or 5+ consecutive consonants)
    if len(words) == 1 and not has_travel_intent:
        token = words[0]
        if len(set(token)) <= 2 and len(token) >= 4:
            return True, (
                f"I couldn't match \"{clean}\" to a travel destination. Try a real place or "
                "travel mood like \"Kyoto\", \"Lisbon\", \"Cusco\", or \"Istanbul\"."
            )
        if (
            any(mash in token for mash in ("asdf", "qwer", "zxcv", "hjkl", "uiop", "fdsa", "rewq"))
            or (len(token) >= 5 and not re.search(r"[aeiouy]", token))
            or re.search(r"[bcdfghjklmnpqrstvwxz]{5,}", token)
        ):
            return True, (
                f"I couldn't match \"{clean}\" to a travel destination. Try a real place or "
                "travel mood like \"Kyoto\", \"Lisbon\", \"Cusco\", or \"Istanbul\"."
            )

    return False, None


def _build_general_answer_spread(
    sanitized_query: str,
    answer: str,
    guardrail_notes: list[str],
    user_currency: str | None,
) -> ExploreSpreadData:
    fallback_request = TripPlanRequest(
        destination="Kyoto",
        number_of_days=4,
        travelers=2,
        itinerary_type="City Experiences",
        budget="Medium",
        currency=resolve_trip_currency(
            origin=None,
            destination="Kyoto",
            user_currency=user_currency,
            prompt=sanitized_query,
        ),
        natural_language_query=sanitized_query,
    )
    return ExploreSpreadData(
        destination="Explore",
        region_label="Travel Assistant",
        headline="Where would you like to wander?",
        editorial_lead=answer[:700],
        season_note="",
        weather_hint=None,
        places=[],
        stays=[],
        follow_ups=[
            "Kyoto in autumn",
            "A long weekend in Lisbon",
            "5 days in Cusco & Sacred Valley",
            "Istanbul ferries & food",
        ],
        suggested_trip_request=fallback_request,
        guardrail_notes=guardrail_notes,
        hero_photo_url=None,
        hero_note=None,
        map_stops=[],
        date_windows=[],
        response_mode="general_answer",
        general_answer=answer[:1200],
    )


class _LLMExplorePlace(BaseModel):
    title: str = Field(min_length=2, max_length=120)
    subtitle: str = Field(default="", max_length=160)
    neighborhood: str = Field(default="", max_length=100)
    best_hour: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=380)
    subject: str | None = Field(default=None, max_length=160)
    highlight: str | None = Field(default=None, max_length=160)


class _LLMExploreSpread(BaseModel):
    is_travel_destination: bool = True
    general_answer: str | None = Field(default=None, max_length=1000)
    destination: str = Field(min_length=2, max_length=100)
    region_label: str = Field(default="", max_length=100)
    headline: str = Field(min_length=4, max_length=180)
    editorial_lead: str = Field(min_length=10, max_length=650)
    season_note: str = Field(default="", max_length=220)
    weather_hint: str = Field(default="", max_length=180)
    hero_note: str | None = Field(default=None, max_length=220)
    map_stops: list[str] = Field(default_factory=list, max_length=10)
    date_windows: list[dict[str, Any]] = Field(default_factory=list, max_length=6)
    places: list[_LLMExplorePlace] = Field(default_factory=list, max_length=6)
    follow_ups: list[str] = Field(default_factory=list, max_length=5)

CURATED_SPREADS: dict[str, dict[str, Any]] = {
    "kyoto": {
        "destination": "Kyoto",
        "region_label": "Kansai · Japan",
        "headline": "Cedar lanes, morning tea, and quiet temple courtyards",
        "editorial_lead": (
            "Kyoto rewards early mornings and slow walks. Step onto stone paths before tour buses "
            "arrive, trace canal walks bordered by maples, and spend unhurried evenings over handmade "
            "soba and roasted green tea along Kamogawa."
        ),
        "season_note": "Best explored October–November for foliage or April for blossoms.",
        "weather_hint": "Crisp mornings around 12–19°C in autumn & spring",
        "default_days": 4,
        "default_style": "City Experiences",
        "default_budget": "Medium",
        "places": [
            {
                "id": "kyoto-nanzenji",
                "title": "Nanzen-ji & Philosopher’s Path",
                "subtitle": "Red brick aqueduct & moss gardens",
                "neighborhood": "Higashiyama North",
                "best_hour": "06:45 – 09:00 AM",
                "note": "Start at Nanzen-ji’s quiet brick arches while cedar incense drifts across the courtyard, then follow the canal north.",
                "accent": "#F7E6E4",
            },
            {
                "id": "kyoto-arashiyama",
                "title": "Otagi Nenbutsu-ji & Arashiyama Backstreets",
                "subtitle": "Moss-covered stone statues above the main grove",
                "neighborhood": "Saga Toriimoto",
                "best_hour": "07:30 – 10:00 AM",
                "note": "Walk uphill past preserved Meiji merchant townhouses to escape the central bamboo thicket crowds.",
                "accent": "#E8EFE9",
            },
            {
                "id": "kyoto-nishiki",
                "title": "Nishiki & Teramachi Pantry Stroll",
                "subtitle": "Pickles, yuba, matcha pastries, and knife shops",
                "neighborhood": "Nakagyo Ward",
                "best_hour": "11:00 AM – 01:30 PM",
                "note": "Grazing works better than rushing here; finish with pour-over coffee on a quiet side street.",
                "accent": "#F6EFE2",
            },
            {
                "id": "kyoto-pontocho",
                "title": "Kamogawa Lantern Walk & Pontocho",
                "subtitle": "Wooden alleyways beside the river",
                "neighborhood": "Shimogyo / Pontocho",
                "best_hour": "06:00 – 09:00 PM",
                "note": "Watch herons along the riverbanks at dusk before sitting down for grilled skewers or seasonal kaiseki.",
                "accent": "#EDE9F4",
            },
        ],
        "follow_ups": [
            "4 days in Kyoto with quiet gardens",
            "Day trip from Kyoto to Uji for matcha",
            "Compare ryokan vs boutique hotels in Higashiyama",
        ],
    },
    "lisbon": {
        "destination": "Lisbon",
        "region_label": "Estremadura · Portugal",
        "headline": "Tiled staircases, Atlantic breezes, and sunlit miradouros",
        "editorial_lead": (
            "Lisbon unfolds ridge by ridge in pastel limestone and azulejo tile. Climb steep "
            "cobblestone lanes to terrace lookouts at golden hour, ride the riverside tram to Belem, "
            "and linger over warm custard tarts and grilled sardines."
        ),
        "season_note": "Sweet spot in May–June or September–October with soft coastal sun.",
        "weather_hint": "Mild Atlantic warmth, 19–25°C and breezy evenings",
        "default_days": 3,
        "default_style": "City Experiences",
        "default_budget": "Medium",
        "places": [
            {
                "id": "lisbon-alfama",
                "title": "Alfama & Miradouro de Santa Luzia",
                "subtitle": "Blue-tiled pergola overlooking terracotta roofs",
                "neighborhood": "Alfama",
                "best_hour": "08:30 – 10:30 AM",
                "note": "Wander downhill from Portas do Sol before tram bells echo through the narrowest moorish alleys.",
                "accent": "#E7EEF6",
            },
            {
                "id": "lisbon-principe",
                "title": "Principe Real Botanical Courtyard",
                "subtitle": "Umbrella cedar canopy & indie design studios",
                "neighborhood": "Principe Real",
                "best_hour": "03:00 – 05:30 PM",
                "note": "Pair slow browsing in local ceramics shops with an espresso under 19th-century garden ironwork.",
                "accent": "#EBF2E8",
            },
            {
                "id": "lisbon-lx",
                "title": "Belem Waterfront & LX Factory",
                "subtitle": "Tagus promenade & converted industrial bookstores",
                "neighborhood": "Alcantara & Belem",
                "best_hour": "10:30 AM – 02:00 PM",
                "note": "Cycle or walk along the Tagus riverfront with custard tarts warm from the oven.",
                "accent": "#F7E7E2",
            },
            {
                "id": "lisbon-graca",
                "title": "Miradouro da Senhora do Monte Sunset",
                "subtitle": "Highest panoramic terrace over the bridge",
                "neighborhood": "Graca",
                "best_hour": "06:30 – 08:30 PM",
                "note": "Bring a light cardigan for the Tagus breeze as the sky shifts apricot behind Castelo de Sao Jorge.",
                "accent": "#F8EEE1",
            },
        ],
        "follow_ups": [
            "A long weekend in Lisbon with Sintra",
            "Food-focused 4 days in Lisbon under $1,800",
            "Stays near Principe Real or Chiado",
        ],
    },
    "cusco": {
        "destination": "Cusco",
        "region_label": "Andes · Peru",
        "headline": "Inca stonework, high-altitude light, and Sacred Valley trails",
        "editorial_lead": (
            "At 3,400 meters, Cusco invites an unhurried first day of coca tea and sunlit plazas "
            "before descending into the Sacred Valley’s terraced hillsides, artisan weaving villages, "
            "and cloud-forest ridges leading toward Machu Picchu."
        ),
        "season_note": "Dry Andean skies shine brightest from May through September.",
        "weather_hint": "Crisp mountain sun around 16–20°C, cool 4–7°C nights",
        "default_days": 5,
        "default_style": "Adventure",
        "default_budget": "Medium",
        "places": [
            {
                "id": "cusco-sanblas",
                "title": "San Blas Artisan Cobbles",
                "subtitle": "Whitewashed workshops & Hatun Rumiyoc stone wall",
                "neighborhood": "San Blas",
                "best_hour": "09:30 – 11:30 AM",
                "note": "Gentle acclimatization walk past cedar-carved balconies and courtyard cafes.",
                "accent": "#F5E9E4",
            },
            {
                "id": "cusco-pisac",
                "title": "Pisac Agricultural Terraces & Market",
                "subtitle": "Sweeping stone curves above the Urubamba River",
                "neighborhood": "Sacred Valley",
                "best_hour": "08:00 AM – 12:00 PM",
                "note": "Combine morning ruins exploration with woven alpaca textiles in the valley town below.",
                "accent": "#EAEFE7",
            },
            {
                "id": "cusco-ollanta",
                "title": "Ollantaytambo Living Inca Town",
                "subtitle": "Flowing stone canals & fortress steps",
                "neighborhood": "Ollantaytambo",
                "best_hour": "02:00 – 05:00 PM",
                "note": "Stay overnight at lower elevation before catching the early scenic train along the Urubamba gorge.",
                "accent": "#EFEBE4",
            },
            {
                "id": "cusco-sanpedro",
                "title": "San Pedro Morning Market",
                "subtitle": "Andean corn varieties, quinoa soups, and fresh fruit",
                "neighborhood": "Historic Center",
                "best_hour": "08:00 – 10:00 AM",
                "note": "Designed by Gustave Eiffel’s workshop, bursting with highland produce and local bakeries.",
                "accent": "#F8EFE2",
            },
        ],
        "follow_ups": [
            "5 days Cusco & Sacred Valley gentle acclimatization",
            "Machu Picchu train & Ollantaytambo logistics",
            "Mid-range boutique stays in San Blas",
        ],
    },
    "istanbul": {
        "destination": "Istanbul",
        "region_label": "Bosphorus · Turkey",
        "headline": "Ferry horns across two continents, domes, and tulip-glass tea",
        "editorial_lead": (
            "Istanbul moves to the rhythm of the Bosphorus. Cross between Europe and Asia on wooden "
            "commuter ferries for pennies, wander spice-scented bazaars under painted vaults, and "
            "spend afternoons in Kadikoy’s lively coffee and meze lanes."
        ),
        "season_note": "Spring tulips in April or warm golden light in September–October.",
        "weather_hint": "Temperate sea breeze, 16–23°C in shoulder seasons",
        "default_days": 4,
        "default_style": "City Experiences",
        "default_budget": "Medium",
        "places": [
            {
                "id": "istanbul-sultanahmet",
                "title": "Hagia Sophia Courtyard & Basilica Cistern",
                "subtitle": "Byzantine domes & subterranean marble columns",
                "neighborhood": "Sultanahmet",
                "best_hour": "08:00 – 10:30 AM",
                "note": "Arrive near opening before midday queues form on the hippodrome square.",
                "accent": "#E8EFF5",
            },
            {
                "id": "istanbul-karakoy",
                "title": "Karakoy & Galata Stone Lanes",
                "subtitle": "Baklava bakeries, ferry piers, and Rooftop views",
                "neighborhood": "Beyoglu / Karakoy",
                "best_hour": "02:00 – 05:00 PM",
                "note": "Climb past record shops and independent galleries toward Galata Tower at dusk.",
                "accent": "#F7E9E6",
            },
            {
                "id": "istanbul-kadikoy",
                "title": "Kadikoy Ferry & Moda Seaside Walk",
                "subtitle": "Asian-side markets, pickles, and sunset tea",
                "neighborhood": "Kadikoy",
                "best_hour": "04:00 – 07:30 PM",
                "note": "Take the 20-minute public ferry across the Bosphorus with a sesame simit for the gulls.",
                "accent": "#F4EFE4",
            },
            {
                "id": "istanbul-balat",
                "title": "Balat & Fener Painted Facades",
                "subtitle": "Historic bay-windowed houses along the Golden Horn",
                "neighborhood": "Balat",
                "best_hour": "10:00 AM – 12:30 PM",
                "note": "Quiet morning streets lined with antique shops and cardamom Turkish coffee stalls.",
                "accent": "#EEEAF4",
            },
        ],
        "follow_ups": [
            "4 days in Istanbul split between Karakoy and Kadikoy",
            "Istanbul food & ferry itinerary under $1,600",
            "Boutique stays overlooking the Bosphorus",
        ],
    },
    "goa": {
        "destination": "Goa",
        "region_label": "Konkan Coast · India",
        "headline": "Laterite lanes, palm-shaded coves, and unhurried Konkan suppers",
        "editorial_lead": (
            "Skip the rushed beach-hopping and lean into Goa’s slower rhythm: pastel Portuguese-era "
            "bungalows in Fontainhas, early-morning backwater paddles past mangroves, and quiet sunset "
            "tables on South Goa’s crescent sands."
        ),
        "season_note": "Sunny coastal breeze from November through February.",
        "weather_hint": "Warm tropical sunshine, 26–32°C with sea breezes",
        "default_days": 4,
        "default_style": "Relaxation",
        "default_budget": "Medium",
        "places": [
            {
                "id": "goa-fontainhas",
                "title": "Fontainhas Heritage Quarter",
                "subtitle": "Ochre, indigo, and bougainvillea-draped lanes",
                "neighborhood": "Panjim",
                "best_hour": "07:30 – 09:30 AM",
                "note": "Stroll before noon heat and stop for hot poi bread and local bakery cakes.",
                "accent": "#F8EBE3",
            },
            {
                "id": "goa-divar",
                "title": "Divar Island Ferry & Laterite Trails",
                "subtitle": "Quiet paddy fields across the Mandovi River",
                "neighborhood": "Divar Island",
                "best_hour": "04:00 – 06:00 PM",
                "note": "Five minutes on the free vehicle ferry puts you worlds away from highway traffic.",
                "accent": "#E9F1E8",
            },
            {
                "id": "goa-palolem",
                "title": "Palolem & Agonda Crescent Sands",
                "subtitle": "Calm bay swimming & palm-lined shacks",
                "neighborhood": "South Goa",
                "best_hour": "07:00 – 10:00 AM / Sunset",
                "note": "Gentle morning surf for kayaking toward Butterfly Cove before an unhurried coastal lunch.",
                "accent": "#E7F0F5",
            },
            {
                "id": "goa-assagao",
                "title": "Assagao Courtyard Dining & Boutiques",
                "subtitle": "Restored Indo-Portuguese villas under banyan shade",
                "neighborhood": "North Goa Interior",
                "best_hour": "06:30 – 09:30 PM",
                "note": "Candlelit Konkan seafood, sourdough bakeries, and quiet garden studios inland from the coast.",
                "accent": "#F4EDE5",
            },
        ],
        "follow_ups": [
            "4 days in South Goa focused on quiet beaches & food",
            "Mumbai to Goa weekend heritage escape",
            "Compare heritage villas in Fontainhas vs Agonda",
        ],
    },
    "tokyo": {
        "destination": "Tokyo",
        "region_label": "Kanto · Japan",
        "headline": "Quiet cedar shrines beside neon jazz bars and neighborhood ramen",
        "editorial_lead": (
            "Tokyo works best neighborhood by neighborhood rather than rushing across twenty stations. "
            "Pair peaceful morning temple walks in Yanaka or Meiji with tiny standing coffee counters, "
            "design museums in Roppongi, and late-night yokocho alleyways."
        ),
        "season_note": "Crisp autumn foliage in November or cherry blossoms late March.",
        "weather_hint": "Bright dry air, 13–21°C in spring and fall",
        "default_days": 5,
        "default_style": "Foodie",
        "default_budget": "Medium",
        "places": [
            {
                "id": "tokyo-yanaka",
                "title": "Yanaka Ginza & Nezu Shrine",
                "subtitle": "Old Tokyo wooden shops & vermilion torii path",
                "neighborhood": "Yanaka / Bunkyo",
                "best_hour": "08:30 – 11:00 AM",
                "note": "Low-rise residential lanes that escaped wartime bombing, full of tea merchants and cat statues.",
                "accent": "#F6E7E5",
            },
            {
                "id": "tokyo-kiyosumi",
                "title": "Kiyosumi-Shirakawa Roasteries & Garden",
                "subtitle": "Quiet riverside warehouses turned coffee craft hubs",
                "neighborhood": "Koto Ward",
                "best_hour": "10:00 AM – 01:00 PM",
                "note": "Start with a single-origin pour-over before wandering across stepping stones in Kiyosumi Garden.",
                "accent": "#EAF0EB",
            },
            {
                "id": "tokyo-daikanyama",
                "title": "Daikanyama T-Site & Nakameguro Canal",
                "subtitle": "Tree-lined bookshops & independent boutiques",
                "neighborhood": "Shibuya South",
                "best_hour": "02:30 – 05:30 PM",
                "note": "Slow architectural browsing leading seamlessly to canal-side izakayas at twilight.",
                "accent": "#EBF0F6",
            },
            {
                "id": "tokyo-asakusa",
                "title": "Senso-ji Dawn Courtyard",
                "subtitle": "Giant lantern gate before the morning rush",
                "neighborhood": "Asakusa",
                "best_hour": "06:30 – 08:00 AM",
                "note": "Nearly empty cobblestone approaches and freshly toasted melon-pan as shops open.",
                "accent": "#F7EFE3",
            },
        ],
        "follow_ups": [
            "5-day couple trip to Tokyo under $2,600",
            "Tokyo ramen & listening bar crawl",
            "Quiet hotels in Asakusa vs Nakameguro",
        ],
    },
}

CARD_ACCENTS = ["#F7E7E4", "#E9F0EA", "#E8EFF6", "#F7EFE2"]

CURATED_DATE_WINDOWS: dict[str, list[dict[str, str]]] = {
    "kyoto": [
        {
            "label": "Autumn foliage",
            "dates": "Nov 10 – Nov 24",
            "season_note": "Crimson maples & crisp temple mornings (10–17°C)",
            "highlight": "Peak momiji light",
        },
        {
            "label": "Cherry blossoms",
            "dates": "Mar 28 – Apr 10",
            "season_note": "Canal walks under pale sakura canopies",
            "highlight": "Early dawn walks",
        },
        {
            "label": "Quiet winter tea",
            "dates": "Jan 12 – Feb 10",
            "season_note": "Uncrowded cedar courtyards & steaming soba",
            "highlight": "Lowest crowds",
        },
    ],
    "lisbon": [
        {
            "label": "Late spring sun",
            "dates": "May 8 – Jun 12",
            "season_note": "Jacaranda blooms & warm Atlantic evenings (21–25°C)",
            "highlight": "Golden miradouros",
        },
        {
            "label": "Shoulder autumn",
            "dates": "Sep 15 – Oct 20",
            "season_note": "Soft coastal light with quieter tram lines",
            "highlight": "Best overall pace",
        },
        {
            "label": "Mild winter escape",
            "dates": "Nov 10 – Dec 10",
            "season_note": "Crisp blue skies & cozy tiled tascas",
            "highlight": "Great stay value",
        },
    ],
    "cusco": [
        {
            "label": "Dry Andean skies",
            "dates": "May 15 – Jun 20",
            "season_note": "Clear mountain sun & green post-rain valleys",
            "highlight": "Best trail visibility",
        },
        {
            "label": "High-season sun",
            "dates": "Jul 10 – Aug 25",
            "season_note": "Crisp days around 19°C and starry cold nights",
            "highlight": "Festival season",
        },
        {
            "label": "Spring shoulder",
            "dates": "Sep 15 – Oct 20",
            "season_note": "Fewer crowds on Sacred Valley terraces",
            "highlight": "Balanced weather",
        },
    ],
    "istanbul": [
        {
            "label": "Tulip spring",
            "dates": "Apr 10 – May 15",
            "season_note": "Mild Bosphorus breezes & flowering parks",
            "highlight": "Ideal ferry weather",
        },
        {
            "label": "Golden autumn",
            "dates": "Sep 18 – Oct 25",
            "season_note": "Warm sea air & long rooftop evenings",
            "highlight": "Soft dusk light",
        },
        {
            "label": "Quiet tea season",
            "dates": "Nov 5 – Dec 5",
            "season_note": "Unhurried bazaars & steaming salep stalls",
            "highlight": "Calm neighborhoods",
        },
    ],
    "goa": [
        {
            "label": "Post-monsoon breeze",
            "dates": "Nov 10 – Dec 12",
            "season_note": "Lush palms, calm bays & sunny mornings",
            "highlight": "Sweet spot",
        },
        {
            "label": "Winter coast",
            "dates": "Jan 10 – Feb 20",
            "season_note": "Dry tropical warmth around 28°C",
            "highlight": "Best beach weather",
        },
        {
            "label": "Quiet shoulder",
            "dates": "Feb 22 – Mar 18",
            "season_note": "Slower South Goa coves & easy dining",
            "highlight": "Relaxed pace",
        },
    ],
    "tokyo": [
        {
            "label": "Ginkgo autumn",
            "dates": "Nov 8 – Nov 28",
            "season_note": "Bright dry air & golden park avenues",
            "highlight": "Crisp walking days",
        },
        {
            "label": "Sakura spring",
            "dates": "Mar 24 – Apr 8",
            "season_note": "Nakameguro canal blossoms & mild evenings",
            "highlight": "Iconic season",
        },
        {
            "label": "Clear winter",
            "dates": "Jan 15 – Feb 15",
            "season_note": "Blue skies, Mt. Fuji views & cozy ramen bars",
            "highlight": "Fewer queues",
        },
    ],
}


def _build_date_windows(destination: str, season_note: str) -> list[dict[str, str]]:
    curated = CURATED_DATE_WINDOWS.get(destination.strip().lower())
    if curated:
        return [dict(w) for w in curated]
    return [
        {
            "label": "Spring shoulder",
            "dates": "Apr 15 – May 20",
            "season_note": season_note or f"Mild walking weather and lighter crowds in {destination}.",
            "highlight": "Sweet spot",
        },
        {
            "label": "Golden autumn",
            "dates": "Sep 18 – Oct 24",
            "season_note": f"Soft afternoon light and comfortable evenings around {destination}.",
            "highlight": "Balanced pace",
        },
        {
            "label": "Off-peak escape",
            "dates": "Nov 8 – Dec 6",
            "season_note": f"Quiet neighborhoods and flexible boutique stay rates in {destination}.",
            "highlight": "Best value",
        },
    ]


def _ensure_destination_subject(raw_subject: str | None, title: str, destination: str, *, suffix: str = "") -> str:
    base = (raw_subject or title or "").strip()
    dest = destination.strip()
    if dest and dest.lower() not in base.lower():
        base = f"{base} {dest}".strip()
    if suffix and suffix.lower() not in base.lower():
        base = f"{base} {suffix}".strip()
    return base[:180]


async def _enrich_spread_media(
    spread: ExploreSpreadData,
    *,
    resolve_photos: bool = True,
) -> ExploreSpreadData:
    destination = spread.destination
    places_out: list[ExplorePlaceCard] = []
    for card in spread.places:
        places_out.append(
            card.model_copy(
                update={
                    "subject": _ensure_destination_subject(card.subject, card.title, destination),
                    "highlight": card.highlight or card.subtitle or card.best_hour or None,
                }
            )
        )

    stays_out: list[ExplorePlaceCard] = []
    for stay in spread.stays:
        stays_out.append(
            stay.model_copy(
                update={
                    "subject": _ensure_destination_subject(stay.subject, stay.title, destination, suffix="hotel"),
                    "highlight": stay.highlight or stay.estimated_price or stay.subtitle or None,
                }
            )
        )

    hero_photo_url = spread.hero_photo_url
    if resolve_photos:
        queries: list[tuple[str, PhotoKind]] = [(f"{destination} landscape architecture", "scene")]
        for card in places_out:
            queries.append((card.subject or f"{card.title} {destination}", "named"))
        for stay in stays_out:
            queries.append((stay.subject or f"{stay.title} {destination}", "scene"))

        resolved = await resolve_photos_batch(
            queries,
            max_concurrency=5,
            overall_timeout_s=3.5,
            timeout_s=2.2,
        )
        if not hero_photo_url and resolved and resolved[0]:
            hero_photo_url = resolved[0].get("url")

        offset = 1
        for idx, card in enumerate(places_out):
            if not card.photo_url and (offset + idx) < len(resolved) and resolved[offset + idx]:
                places_out[idx] = card.model_copy(update={"photo_url": resolved[offset + idx]["url"]})

        stay_offset = offset + len(places_out)
        for idx, stay in enumerate(stays_out):
            if not stay.photo_url and (stay_offset + idx) < len(resolved) and resolved[stay_offset + idx]:
                stays_out[idx] = stay.model_copy(update={"photo_url": resolved[stay_offset + idx]["url"]})

    map_stops = list(spread.map_stops) if spread.map_stops else [c.title for c in places_out[:6]]
    date_windows = (
        list(spread.date_windows)
        if spread.date_windows
        else _build_date_windows(destination, spread.season_note)
    )
    hero_note = spread.hero_note or f"Early light & favorite corners in {destination}"

    return spread.model_copy(
        update={
            "places": places_out,
            "stays": stays_out,
            "hero_photo_url": hero_photo_url,
            "hero_note": hero_note,
            "map_stops": map_stops[:12],
            "date_windows": date_windows[:6],
        }
    )


async def get_ambient_weather_line(
    lat: float | None = None,
    lon: float | None = None,
    city: str | None = None,
    *,
    cache: TTLCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Return a gentle editorial weather sentence without failing when offline."""
    clean_city = (city or "").strip()[:120] or None
    if lat is None and lon is None and not clean_city:
        return {
            "line": "Clear skies for your next journey.",
            "temperature_c": None,
            "condition": None,
            "location": None,
            "source": "fallback",
        }

    cache_payload = (
        {"city": clean_city.lower()}
        if lat is None or lon is None
        else {"lat": round(lat, 2), "lon": round(lon, 2)}
    )
    cache_key = make_cache_key("ambient_weather", cache_payload)
    if cache is not None:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and cached.get("line"):
            return cached

    client_kwargs: dict[str, Any] = {"timeout": 5.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    resolved_city = clean_city
    target_lat = lat
    target_lon = lon

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            if (target_lat is None or target_lon is None) and clean_city:
                geo_res = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": clean_city, "count": 1, "language": "en", "format": "json"},
                )
                if geo_res.status_code == 200:
                    results = (geo_res.json() or {}).get("results") or []
                    if results:
                        target_lat = float(results[0]["latitude"])
                        target_lon = float(results[0]["longitude"])
                        resolved_city = str(results[0].get("name") or clean_city)

            if target_lat is None or target_lon is None:
                return {
                    "line": "Clear skies for your next journey.",
                    "temperature_c": None,
                    "condition": None,
                    "location": clean_city,
                    "source": "fallback",
                }

            weather_res = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": target_lat,
                    "longitude": target_lon,
                    "current": "temperature_2m,weather_code",
                    "timezone": "auto",
                },
            )
            if weather_res.status_code != 200:
                raise RuntimeError("weather endpoint unavailable")
            current = (weather_res.json() or {}).get("current") or {}
            temp_val = current.get("temperature_2m")
            code_val = current.get("weather_code")
            if temp_val is None:
                raise RuntimeError("missing temperature")

            temp_c = round(float(temp_val))
            condition = WEATHER_CODE_MAP.get(int(code_val), "calm skies") if code_val is not None else "calm skies"
            condition_lower = condition.lower()
            where = f"in {resolved_city}" if resolved_city else "where you are"
            line = f"It’s {temp_c}° and {condition_lower} {where}."

            payload = {
                "line": line,
                "temperature_c": float(temp_val),
                "condition": condition,
                "location": resolved_city,
                "source": "open-meteo",
            }
            if cache is not None:
                cache.set(cache_key, payload, TTL_AMBIENT_WEATHER)
            return payload
    except Exception:  # noqa: BLE001
        return {
            "line": "Clear skies for your next journey.",
            "temperature_c": None,
            "condition": None,
            "location": clean_city,
            "source": "fallback",
        }


def _infer_destination_from_query(sanitized_query: str, intake_destination: str | None) -> str:
    if intake_destination:
        return intake_destination.strip()

    lowered = sanitized_query.lower()
    for key, spread in CURATED_SPREADS.items():
        if key in lowered:
            return spread["destination"]

    if any(word in lowered for word in ("warm", "beach", "island", "coast", "december", "sun")):
        return "Goa"
    if any(word in lowered for word in ("mountain", "hike", "andes", "trail", "trek")):
        return "Cusco"

    in_match = re.search(r"\b(?:in|to|visit|explore)\s+([A-Za-z][A-Za-z\s-]{1,40})", sanitized_query)
    if in_match:
        candidate = re.split(
            r"\b(?:for|with|under|around|in|during|on|near)\b",
            in_match.group(1),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" ,.!?")
        if len(candidate) >= 2:
            return candidate.title()[:80]

    cleaned = re.sub(r"[^A-Za-z0-9\s-]", " ", sanitized_query).strip()
    words = [w for w in cleaned.split() if len(w) > 1]
    if words and len(words) <= 3:
        return " ".join(words).title()[:80]
    if words:
        return words[0].title()[:80]
    return "Kyoto"


async def _generate_llm_explore_spread(
    sanitized_query: str,
    suggested_destination: str,
    router: ModelRouter | None,
    *,
    chat_context: list[str] | None = None,
    dates: str | None = None,
) -> _LLMExploreSpread | None:
    if router is None:
        return None

    seen_models: set[tuple[str, str]] = set()
    providers = []
    for tier in ("fast", "standard"):
        for provider in router.get_chain(tier):
            key = (provider.name, provider.model_name)
            if key not in seen_models:
                seen_models.add(key)
                providers.append(provider)

    if not providers:
        return None

    context_lines = [
        f"Traveler prompt: {sanitized_query}",
        f"Inferred destination hint: {suggested_destination}",
    ]
    if dates:
        context_lines.append(f"Preferred travel dates: {dates}")
    if chat_context:
        trimmed = [str(line).strip()[:200] for line in chat_context[-6:] if str(line).strip()]
        if trimmed:
            context_lines.append("Recent chat context:\n- " + "\n- ".join(trimmed))
    context_lines.append(
        "Return a rich, specific editorial travel spread tailored to this exact prompt, "
        "with 4 authentic local places and 3 follow-up prompt ideas."
    )
    prompt = "\n".join(context_lines)

    for provider in providers:
        try:
            raw = await provider.extract_structured(
                system_instruction=EXPLORE_SYSTEM_INSTRUCTION,
                prompt=prompt,
                schema=_LLMExploreSpread,
            )
            if isinstance(raw, dict):
                parsed = _LLMExploreSpread.model_validate(raw)
                if not parsed.is_travel_destination or len(parsed.places) >= 2:
                    return parsed
        except Exception as error:  # noqa: BLE001
            log_event(
                logger,
                "warning",
                "explore_llm_provider_failed",
                provider=provider.name,
                model=provider.model_name,
                detail=str(error)[:240],
            )
    return None


async def build_explore_spread(
    query: str,
    *,
    cache: TTLCache | None = None,
    router: ModelRouter | None = None,
    user_currency: str | None = None,
    chat_context: list[str] | None = None,
    dates: str | None = None,
    use_osm: bool = False,
    resolve_photos: bool = True,
) -> ExploreSpreadData:
    """Validate an Explore prompt via Layer 1 guardrails and build an editorial spread."""
    guard = guard_text_input(query, field_name="explore_query", check_scope=True)
    guardrail_notes: list[str] = []
    if guard.pii_redacted:
        cats = ", ".join(guard.pii_redacted)
        guardrail_notes.append(f"Privacy filter redacted {cats} before exploring.")

    is_non_travel, non_travel_answer = _detect_non_travel_query(guard.sanitized_text)
    if is_non_travel and non_travel_answer:
        return _build_general_answer_spread(
            guard.sanitized_text,
            non_travel_answer,
            guardrail_notes,
            user_currency,
        )

    clean_dates = (dates or "").strip()[:120] or None
    clean_chat_context = (
        [str(c).strip()[:240] for c in chat_context if str(c).strip()][:10]
        if chat_context
        else None
    )

    explore_cache_key = make_cache_key(
        "explore_spread",
        {
            "q": guard.sanitized_text.strip().lower(),
            "llm": bool(router),
            "uc": (user_currency or "").strip().upper(),
            "dates": (clean_dates or "").lower(),
            "ctx": clean_chat_context or [],
        },
    )
    if cache is not None and not guardrail_notes:
        cached_spread = cache.get(explore_cache_key)
        if isinstance(cached_spread, dict):
            try:
                return ExploreSpreadData.model_validate(cached_spread)
            except Exception:  # noqa: BLE001
                pass

    intake = parse_trip_intake(TripIntakeRequest(prompt=guard.sanitized_text))
    spec = intake.extracted_spec
    destination = _infer_destination_from_query(guard.sanitized_text, spec.destination)

    llm_spread = await _generate_llm_explore_spread(
        guard.sanitized_text,
        destination,
        router,
        chat_context=clean_chat_context,
        dates=clean_dates,
    )
    if llm_spread is not None and not llm_spread.is_travel_destination:
        answer = (
            (llm_spread.general_answer or "").strip()
            or llm_spread.editorial_lead.strip()
            or (
                f"\"{guard.sanitized_text}\" doesn't look like a travel destination. "
                "Try a city, region, or travel mood like \"Kyoto in autumn\" or \"Lisbon weekend\"."
            )
        )
        return _build_general_answer_spread(
            guard.sanitized_text,
            answer,
            guardrail_notes,
            user_currency,
        )
    if llm_spread is not None:
        destination = llm_spread.destination.strip() or destination

    curated = CURATED_SPREADS.get(destination.lower())

    suggested_request = TripPlanRequest(
        destination=destination,
        origin=spec.origin,
        number_of_days=spec.number_of_days or (curated["default_days"] if curated else 4),
        trip_start=spec.trip_start,
        travelers=spec.travelers or 2,
        itinerary_type=spec.itinerary_type or (curated["default_style"] if curated else "City Experiences"),
        budget=spec.budget or (curated["default_budget"] if curated else "Medium"),
        budget_amount=spec.budget_amount,
        currency=resolve_trip_currency(
            origin=spec.origin,
            destination=destination,
            user_currency=user_currency,
            prompt=guard.sanitized_text,
        ),
        preferences=spec.preferences[:6],
        natural_language_query=guard.sanitized_text,
    )

    stay_options = await discover_stays(suggested_request, cache=cache, use_osm=use_osm)
    fx_rate = 1.0
    display_currency = suggested_request.currency or "USD"
    if display_currency != "USD":
        rate_val, _fetched_dt, _ok = await get_fx_rate(
            "USD", display_currency, cache=cache
        )
        if rate_val > 0 and rate_val != 1.0:
            fx_rate = rate_val
        else:
            display_currency = "USD"

    symbol_map = {
        "USD": "$",
        "INR": "₹",
        "EUR": "€",
        "GBP": "£",
        "JPY": "¥",
        "TRY": "₺",
        "THB": "฿",
        "KRW": "₩",
    }

    def _format_nightly(usd_amount: int) -> str:
        amt = int(round(usd_amount * fx_rate))
        sym = symbol_map.get(display_currency)
        if sym:
            return f"{sym}{amt:,}/night (est.)"
        return f"{display_currency} {amt:,}/night (est.)"

    stay_cards = [
        ExplorePlaceCard(
            id=stay.id,
            kind="stay",
            title=stay.name,
            subtitle=f"{stay.property_type} · {stay.rating:.1f}★",
            neighborhood=stay.neighborhood,
            best_hour=stay.cancellation_terms,
            note=stay.fit_reason,
            accent=CARD_ACCENTS[idx % len(CARD_ACCENTS)],
            estimated_price=_format_nightly(stay.price_per_night),
            trust_level=stay.trust_level if stay.trust_level != "VERIFIED" else "ESTIMATED",
            provider_url=stay.booking_url,
        )
        for idx, stay in enumerate(stay_options[:2])
    ]

    if llm_spread is not None:
        slug = re.sub(r"[^a-z0-9]+", "-", destination.lower()).strip("-") or "place"
        llm_places = [
            ExplorePlaceCard(
                id=f"{slug}-ai-{idx + 1}",
                kind="place",
                title=place.title.strip(),
                subtitle=place.subtitle.strip(),
                neighborhood=place.neighborhood.strip() or destination,
                best_hour=place.best_hour.strip() or "Flexible",
                note=place.note.strip(),
                accent=CARD_ACCENTS[idx % len(CARD_ACCENTS)],
                estimated_price=None,
                trust_level="ESTIMATED",
                subject=(place.subject or f"{place.title.strip()}, {destination}")[:180],
                highlight=(place.highlight or place.subtitle.strip() or place.best_hour.strip() or None),
            )
            for idx, place in enumerate(llm_spread.places[:4])
        ]
        result = ExploreSpreadData(
            destination=destination,
            region_label=llm_spread.region_label.strip() or "AI Editorial Dispatch",
            headline=llm_spread.headline.strip(),
            editorial_lead=llm_spread.editorial_lead.strip(),
            season_note=llm_spread.season_note.strip(),
            weather_hint=llm_spread.weather_hint.strip() or None,
            places=llm_places,
            stays=stay_cards,
            follow_ups=[f.strip() for f in llm_spread.follow_ups if f.strip()][:4]
            or [
                f"4 days in {destination} with local food",
                f"Quiet neighborhood stays in {destination}",
            ],
            suggested_trip_request=suggested_request,
            guardrail_notes=guardrail_notes,
            hero_note=llm_spread.hero_note,
            map_stops=llm_spread.map_stops,
            date_windows=llm_spread.date_windows,
        )
        result = await _enrich_spread_media(result, resolve_photos=resolve_photos)
        if cache is not None and not guardrail_notes:
            cache.set(explore_cache_key, result.model_dump(mode="json"), TTL_EXPLORE_SPREAD)
        return result

    if curated:
        place_cards = [
            ExplorePlaceCard(
                id=place["id"],
                kind="place",
                title=place["title"],
                subtitle=place["subtitle"],
                neighborhood=place["neighborhood"],
                best_hour=place["best_hour"],
                note=place["note"],
                accent=place["accent"],
                estimated_price=None,
                trust_level="ESTIMATED",
                subject=f"{place['title']}, {curated['destination']}",
                highlight=place["subtitle"],
            )
            for place in curated["places"]
        ]
        curated_spread = ExploreSpreadData(
            destination=curated["destination"],
            region_label=curated["region_label"],
            headline=curated["headline"],
            editorial_lead=curated["editorial_lead"],
            season_note=curated["season_note"],
            weather_hint=curated["weather_hint"],
            places=place_cards,
            stays=stay_cards,
            follow_ups=curated["follow_ups"],
            suggested_trip_request=suggested_request,
            guardrail_notes=guardrail_notes,
        )
        return await _enrich_spread_media(curated_spread, resolve_photos=resolve_photos)

    dynamic_places: list[ExplorePlaceCard] = []
    if use_osm:
        osm_places = await discover_osm_places(destination, cache=cache)
        for idx, osm in enumerate([p for p in osm_places if p.category in ("attraction", "museum")][:4]):
            dynamic_places.append(
                ExplorePlaceCard(
                    id=f"osm-place-{idx+1}",
                    kind="place",
                    title=osm.name,
                    subtitle=f"{osm.category.title()} · OpenStreetMap",
                    neighborhood=osm.neighborhood or destination,
                    best_hour="Morning or late afternoon",
                    note=f"Real landmark mapped in {destination} for slow neighborhood exploring.",
                    accent=CARD_ACCENTS[idx % len(CARD_ACCENTS)],
                    trust_level="ESTIMATED",
                )
            )

    if not dynamic_places:
        slug = re.sub(r"[^a-z0-9]+", "-", destination.lower()).strip("-") or "city"
        dynamic_places = [
            ExplorePlaceCard(
                id=f"{slug}-old-quarter",
                kind="place",
                title=f"{destination} Historic Core Walk",
                subtitle="Morning streetscapes, bakeries & heritage squares",
                neighborhood="Old Quarter",
                best_hour="08:00 – 10:30 AM",
                note=f"Begin early on foot in {destination} before midday crowds settle into the main squares.",
                accent=CARD_ACCENTS[0],
                trust_level="ESTIMATED",
            ),
            ExplorePlaceCard(
                id=f"{slug}-market",
                kind="place",
                title=f"{destination} Central Market & Pantry",
                subtitle="Local seasonal produce & neighborhood lunch counters",
                neighborhood="Market District",
                best_hour="11:30 AM – 01:30 PM",
                note=f"Sample regional dishes and artisanal coffee near {destination}’s civic market hall.",
                accent=CARD_ACCENTS[1],
                trust_level="ESTIMATED",
            ),
            ExplorePlaceCard(
                id=f"{slug}-viewpoint",
                kind="place",
                title=f"{destination} Riverside or Skyline Promenade",
                subtitle="Golden hour walk & unhurried evening bistros",
                neighborhood="Waterfront / Ridge",
                best_hour="05:30 – 07:30 PM",
                note=f"A calm dusk loop to take in {destination}’s architecture and dinner spots.",
                accent=CARD_ACCENTS[2],
                trust_level="ESTIMATED",
            ),
        ]

    dynamic_spread = ExploreSpreadData(
        destination=destination,
        region_label="Editorial Dispatch",
        headline=f"Slow mornings and local corners in {destination}",
        editorial_lead=(
            f"For {guard.sanitized_text}, anchor each day around one walkable neighborhood in "
            f"{destination}: unhurried mornings on foot, a midday market pause, and vetted stay "
            f"options ready to compare before booking."
        ),
        season_note="Live daily weather preview loads automatically when trip dates are set.",
        weather_hint=None,
        places=dynamic_places,
        stays=stay_cards,
        follow_ups=[
            f"4 days in {destination} with local food stops",
            f"Boutique stays in {destination} with flexible cancellation",
            f"Low-budget weekend in {destination}",
        ],
        suggested_trip_request=suggested_request,
        guardrail_notes=guardrail_notes,
    )
    return await _enrich_spread_media(dynamic_spread, resolve_photos=resolve_photos)
