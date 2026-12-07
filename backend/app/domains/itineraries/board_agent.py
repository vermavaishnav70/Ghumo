from __future__ import annotations

import asyncio
import math
import re
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.core.logging import get_logger, log_event
from app.domains.explore.service import CURATED_SPREADS
from app.services.geocode_service import geocode_places
from app.services.guardrails import guard_text_input
from app.services.photo_service import PhotoKind, resolve_photos_batch
from app.services.providers.router import ModelRouter

logger = get_logger("wanderlust.board_agent")

TimeSlot = Literal["Morning", "Afternoon", "Evening", "Night"]
TIME_SLOTS: tuple[TimeSlot, ...] = ("Morning", "Afternoon", "Evening", "Night")


class BoardItemInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=180)
    subject: str | None = Field(default=None, max_length=200)
    place: str | None = Field(default=None, max_length=120)
    kind: str = Field(default="place", max_length=40)
    day: str | None = Field(default=None, max_length=60)
    time: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=420)
    photoUrl: str | None = Field(default=None, max_length=800)
    price: str | None = Field(default=None, max_length=80)
    neighborhood: str | None = Field(default=None, max_length=120)
    recommended: bool | None = None
    stickers: list[str] | None = None
    addedAt: Any = None


class BoardAgentRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt: str = Field(min_length=1, max_length=1200)
    dates: str | None = Field(default=None, max_length=120)
    days: int | None = Field(default=None, ge=1, le=14)
    context: str | list[str] | dict[str, Any] | None = None
    seed: str | None = Field(default=None, max_length=200)
    items: list[BoardItemInput] = Field(default_factory=list, max_length=120)


class BoardAskRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt: str = Field(min_length=1, max_length=1200)
    place: str | None = Field(default=None, max_length=120)
    dates: str | None = Field(default=None, max_length=120)
    saved: list[str] = Field(default_factory=list, max_length=80)
    context: str | list[str] | dict[str, Any] | None = None


class _LLMBoardUpdate(BaseModel):
    id: str
    day: str | None = None
    time: TimeSlot | None = None
    note: str | None = Field(default=None, max_length=240)
    recommended: bool | None = None


class _LLMBoardAddition(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    subject: str | None = Field(default=None, max_length=200)
    place: str | None = Field(default=None, max_length=120)
    kind: Literal["place", "stay", "food", "activity"] = "place"
    day: str | None = Field(default=None, max_length=40)
    time: TimeSlot | None = None
    note: str = Field(default="", max_length=240)
    neighborhood: str | None = Field(default=None, max_length=120)
    recommended: bool | None = None


class _LLMBoardAgentPlan(BaseModel):
    message: str = Field(min_length=2, max_length=400)
    updates: list[_LLMBoardUpdate] = Field(default_factory=list, max_length=120)
    remove: list[str] = Field(default_factory=list, max_length=60)
    add: list[_LLMBoardAddition] = Field(default_factory=list, max_length=12)


class _LLMAskPlace(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    subject: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=260)
    kind: Literal["place", "stay"] = "place"


class _LLMAskResponse(BaseModel):
    answer: str = Field(min_length=4, max_length=1200)
    places: list[_LLMAskPlace] = Field(default_factory=list, max_length=6)


BOARD_AGENT_SYSTEM_INSTRUCTION = (
    "You are Wanderlust's visual scrapbook itinerary editor. Given the traveler's current moodboard "
    "items (places and stays) and an edit/planning command, return structured changes:\n"
    "- 'updates': adjust existing items by 'id' with 'day' ('Day 1', 'Day 2', ..., or null for Favourites), "
    "'time' ('Morning', 'Afternoon', 'Evening', or 'Night'), a crisp handwritten-style 'note' (<=12 words), "
    "and 'recommended' (true for top stay pick).\n"
    "- IMPORTANT: When grouping or planning items into days, ALWAYS cluster geographically nearby places "
    "onto the same day (using the provided coordinates and proximity clusters) and order them along a "
    "natural walking/transit route to minimize backtracking.\n"
    "- 'remove': list of item IDs to remove ONLY if the user asked to remove/drop them.\n"
    "- 'add': new specific real-world places/restaurants/stays ONLY when asked to add/suggest/fill gaps.\n"
    "- 'message': a concise 1-sentence confirmation of what changed.\n"
    "Preserve existing IDs and avoid inventing confirmed bookings or prices."
)

ASK_BOARD_SYSTEM_INSTRUCTION = (
    "You are Wanderlust's editorial travel companion inside the Itinerary moodboard Ask Panel. "
    "Answer the traveler's question warmly and concisely (2-4 sentences) using their destination, "
    "dates, and already-saved places so you don't repeat them. Include 2-4 specific real-world "
    "'places' they can drag onto their moodboard, each with a clear 'name', photo search 'subject' "
    "(e.g. '<Place Name>, <City>'), short practical 'note' (<=16 words), and 'kind' ('place' or 'stay')."
)


def _deduplicated_providers(router: ModelRouter | None) -> list[Any]:
    if router is None:
        return []
    seen: set[tuple[str, str]] = set()
    ordered = []
    for tier in ("fast", "standard"):
        for provider in router.get_chain(tier):
            key = (provider.name, provider.model_name)
            if key not in seen:
                seen.add(key)
                ordered.append(provider)
    return ordered


def _stringify_context(context: str | list[str] | dict[str, Any] | None) -> str:
    if context is None:
        return ""
    if isinstance(context, str):
        return context.strip()[:600]
    if isinstance(context, list):
        return " | ".join(str(x).strip()[:160] for x in context[:8] if str(x).strip())
    if isinstance(context, dict):
        parts = [f"{k}: {v}" for k, v in list(context.items())[:8]]
        return "; ".join(parts)[:600]
    return ""


def _infer_destination(
    items: list[dict[str, Any]],
    seed: str | None = None,
    context: str = "",
) -> str:
    for item in items:
        place = str(item.get("place") or "").strip()
        if place:
            return place
    if seed and seed.strip():
        return seed.strip()
    lowered = context.lower()
    for key, spread in CURATED_SPREADS.items():
        if key in lowered:
            return spread["destination"]
    return "your destination"


def _normalize_day(day: str | None) -> str | None:
    if not day:
        return None
    clean = str(day).strip()
    if not clean or clean.lower() in ("favourites", "favorites", "unplanned", "none", "null"):
        return None
    m = re.search(r"day\s*(\d+)", clean, re.IGNORECASE)
    if m:
        return f"Day {int(m.group(1))}"
    return clean[:40]


def _normalize_time(time_val: str | None) -> TimeSlot | None:
    if not time_val:
        return None
    low = str(time_val).strip().lower()
    if "morn" in low or "dawn" in low or "breakfast" in low:
        return "Morning"
    if "after" in low or "lunch" in low or "midday" in low:
        return "Afternoon"
    if "even" in low or "sunset" in low or "dinner" in low or "dusk" in low:
        return "Evening"
    if "night" in low or "late" in low or "bar" in low:
        return "Night"
    return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _order_nearest_neighbor(
    group: list[dict[str, Any]],
    coords_by_name: dict[str, tuple[float, float]],
) -> list[dict[str, Any]]:
    if len(group) <= 2:
        return list(group)
    remaining = list(group)
    # Start from the westernmost/northernmost point for deterministic route order
    remaining.sort(
        key=lambda it: (
            coords_by_name[str(it.get("name") or "").lower()][1],
            -coords_by_name[str(it.get("name") or "").lower()][0],
        )
    )
    ordered = [remaining.pop(0)]
    while remaining:
        cur_lat, cur_lon = coords_by_name[str(ordered[-1].get("name") or "").lower()]
        nearest_idx = min(
            range(len(remaining)),
            key=lambda idx: haversine_km(
                cur_lat,
                cur_lon,
                *coords_by_name[str(remaining[idx].get("name") or "").lower()],
            ),
        )
        ordered.append(remaining.pop(nearest_idx))
    return ordered


def _cluster_places_by_distance(
    places: list[dict[str, Any]],
    coords_by_name: dict[str, tuple[float, float]],
    num_days: int,
) -> list[list[dict[str, Any]]]:
    """Cluster places into `num_days` geographically compact days using haversine distance."""
    k = max(1, min(num_days, len(places))) if places else 1
    geocoded = [p for p in places if str(p.get("name") or "").lower() in coords_by_name]
    ungeocoded = [p for p in places if str(p.get("name") or "").lower() not in coords_by_name]

    if len(geocoded) <= 1 or k == 1:
        clusters: list[list[dict[str, Any]]] = [[] for _ in range(k)]
        for idx, p in enumerate(places):
            clusters[idx % k].append(p)
        return [c for c in clusters if c]

    # Deterministic farthest-point seed initialization
    sorted_geo = sorted(
        geocoded,
        key=lambda it: (
            coords_by_name[str(it.get("name") or "").lower()][0],
            coords_by_name[str(it.get("name") or "").lower()][1],
        ),
    )
    seed_coords: list[tuple[float, float]] = [
        coords_by_name[str(sorted_geo[0].get("name") or "").lower()]
    ]
    while len(seed_coords) < k and len(seed_coords) < len(sorted_geo):
        best_coord = max(
            (coords_by_name[str(it.get("name") or "").lower()] for it in sorted_geo),
            key=lambda c: min(haversine_km(c[0], c[1], s[0], s[1]) for s in seed_coords),
        )
        seed_coords.append(best_coord)

    actual_k = len(seed_coords)
    max_per_day = max(1, math.ceil(len(geocoded) / actual_k))
    clusters = [[] for _ in range(actual_k)]

    for _iteration in range(2):
        clusters = [[] for _ in range(actual_k)]
        # Assign items in order of strongest preference (largest gap between 2nd-closest and closest seed)
        def _preference_margin(item: dict[str, Any]) -> float:
            lat, lon = coords_by_name[str(item.get("name") or "").lower()]
            dists = sorted(haversine_km(lat, lon, s[0], s[1]) for s in seed_coords)
            return (dists[1] - dists[0]) if len(dists) >= 2 else 0.0

        for item in sorted(geocoded, key=_preference_margin, reverse=True):
            lat, lon = coords_by_name[str(item.get("name") or "").lower()]
            ranked = sorted(
                range(actual_k),
                key=lambda ci: haversine_km(lat, lon, seed_coords[ci][0], seed_coords[ci][1]),
            )
            chosen = next((ci for ci in ranked if len(clusters[ci]) < max_per_day), ranked[0])
            clusters[chosen].append(item)

        # Recompute cluster centroids
        next_seeds: list[tuple[float, float]] = []
        for ci, grp in enumerate(clusters):
            if grp:
                avg_lat = sum(coords_by_name[str(it.get("name") or "").lower()][0] for it in grp) / len(grp)
                avg_lon = sum(coords_by_name[str(it.get("name") or "").lower()][1] for it in grp) / len(grp)
                next_seeds.append((avg_lat, avg_lon))
            else:
                next_seeds.append(seed_coords[ci])
        seed_coords = next_seeds

    ordered_clusters = [_order_nearest_neighbor(grp, coords_by_name) for grp in clusters if grp]
    while len(ordered_clusters) < k:
        ordered_clusters.append([])

    for item in ungeocoded:
        smallest_idx = min(range(len(ordered_clusters)), key=lambda idx: len(ordered_clusters[idx]))
        ordered_clusters[smallest_idx].append(item)

    return [grp for grp in ordered_clusters if grp]


async def _geocode_board_items(
    items: list[dict[str, Any]],
    destination: str,
) -> dict[str, tuple[float, float]]:
    place_names = [
        str(it.get("name") or "").strip()
        for it in items
        if str(it.get("kind") or "place") != "stay" and str(it.get("name") or "").strip()
    ]
    if len(place_names) < 2:
        return {}
    near = destination if destination and destination != "your destination" else None
    try:
        points = await asyncio.wait_for(
            geocode_places(place_names, near=near),
            timeout=5.0,
        )
    except Exception:  # noqa: BLE001
        return {}
    coords: dict[str, tuple[float, float]] = {}
    for pt in points:
        name = str(pt.get("name") or "").strip().lower()
        lat = pt.get("lat")
        lon = pt.get("lon")
        if name and isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            coords[name] = (float(lat), float(lon))
    return coords


def _deterministic_board_reshape(
    *,
    prompt: str,
    items: list[dict[str, Any]],
    days: int | None,
    destination: str,
    coords_by_name: dict[str, tuple[float, float]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Deterministic fallback when no LLM provider is configured or all providers fail."""
    lower = prompt.lower()
    working = [dict(it) for it in items]
    added_items: list[dict[str, Any]] = []
    coords = coords_by_name or {}

    # 1. Handle explicit remove requests
    if any(verb in lower for verb in ("remove ", "drop ", "delete ")):
        kept: list[dict[str, Any]] = []
        removed_names: list[str] = []
        for it in working:
            name_low = str(it.get("name") or "").lower()
            if name_low and name_low in lower:
                removed_names.append(str(it.get("name")))
            else:
                kept.append(it)
        if removed_names:
            return kept, [], f"Removed {', '.join(removed_names)} from your board."

    # 2. Handle "slow down Day X"
    slow_match = re.search(r"slow\s+down\s+day\s*(\d+)", lower)
    if slow_match:
        target_num = int(slow_match.group(1))
        target_day = f"Day {target_num}"
        next_day = f"Day {target_num + 1}"
        day_indices = [
            idx for idx, it in enumerate(working)
            if str(it.get("day") or "").lower() == target_day.lower()
            and str(it.get("kind") or "place") != "stay"
        ]
        if len(day_indices) > 2:
            moved = 0
            for idx in day_indices[2:]:
                working[idx]["day"] = next_day
                working[idx]["time"] = "Afternoon" if moved % 2 == 0 else "Evening"
                moved += 1
            return working, [], f"Eased {target_day} by shifting {moved} stop(s) to {next_day}."

    # 3. Handle explicit "add ..." requests
    if any(kw in lower for kw in ("add ", "dinner", "coffee", "cafe", "breakfast", "lunch", "bar", "dessert")):
        meal_slot: TimeSlot = "Evening"
        spot_label = "Neighborhood Bistro"
        note = f"Local favorite dinner stop in {destination}"
        if "coffee" in lower or "cafe" in lower or "breakfast" in lower:
            meal_slot = "Morning"
            spot_label = "Artisan Coffee Roastery"
            note = f"Unhurried morning pour-over in {destination}"
        elif "lunch" in lower:
            meal_slot = "Afternoon"
            spot_label = "Local Pantry & Lunch Counter"
            note = f"Midday regional plates in {destination}"
        elif "bar" in lower or "night" in lower:
            meal_slot = "Night"
            spot_label = "Vinyl Listening Bar"
            note = f"Calm nightcap spot in {destination}"

        day_match = re.search(r"day\s*(\d+)", lower)
        target_day = f"Day {int(day_match.group(1))}" if day_match else "Day 1"
        new_name = f"{destination} {spot_label}" if destination != "your destination" else spot_label
        new_item = {
            "id": f"board-{uuid4().hex[:8]}",
            "name": new_name,
            "subject": f"{new_name} {destination}" if destination != "your destination" else new_name,
            "place": destination if destination != "your destination" else None,
            "kind": "place",
            "day": target_day,
            "time": meal_slot,
            "note": note,
            "photoUrl": None,
        }
        added_items.append(new_item)
        working.append(new_item)
        return working, added_items, f"Added {new_name} to {target_day} ({meal_slot})."

    # 4. Default / "group by day" / "make a plan": distance-based clustering into Day 1..N + recommend top stay
    stays = [it for it in working if str(it.get("kind") or "") == "stay"]
    places = [it for it in working if str(it.get("kind") or "") != "stay"]

    if stays and not any(st.get("recommended") for st in stays):
        stays[0]["recommended"] = True

    if places:
        num_days = days or max(2, min(5, math.ceil(len(places) / 2)))
        day_groups = _cluster_places_by_distance(places, coords, num_days)
        scheduled_places: list[dict[str, Any]] = []
        for day_num, grp in enumerate(day_groups, start=1):
            for slot_idx, place in enumerate(grp):
                place["day"] = f"Day {day_num}"
                place["time"] = _normalize_time(place.get("time")) or TIME_SLOTS[min(slot_idx, len(TIME_SLOTS) - 1)]
                if not place.get("note"):
                    place["note"] = f"{place['time']} stop on Day {day_num}"
                scheduled_places.append(place)

        geo_note = " by neighborhood proximity" if len(coords) >= 2 else ""
        return (
            stays + scheduled_places,
            added_items,
            f"Organized {len(scheduled_places)} stop(s) across {len(day_groups)} day(s){geo_note} for {destination}.",
        )

    return working, added_items, f"Reviewed your {destination} board — ready for more stops."


async def run_itinerary_board_agent(
    payload: BoardAgentRequest,
    *,
    router: ModelRouter | None = None,
    resolve_photos: bool = True,
) -> dict[str, Any]:
    """Organize or reshape itinerary board items using LLM structured output with deterministic fallback."""
    guard = guard_text_input(payload.prompt, field_name="board_prompt", check_scope=False)
    clean_prompt = guard.sanitized_text
    context_str = _stringify_context(payload.context)
    raw_items = [item.model_dump() for item in payload.items]
    destination = _infer_destination(raw_items, seed=payload.seed, context=context_str)
    coords_by_name = await _geocode_board_items(raw_items, destination)

    providers = _deduplicated_providers(router)
    llm_plan: _LLMBoardAgentPlan | None = None

    if providers:
        compact_items = [
            {
                "id": it.get("id"),
                "name": it.get("name"),
                "kind": it.get("kind", "place"),
                "day": it.get("day"),
                "time": it.get("time"),
                "neighborhood": it.get("neighborhood"),
                "note": it.get("note"),
                "recommended": it.get("recommended"),
                **(
                    {
                        "lat": round(coords_by_name[str(it.get("name") or "").lower()][0], 4),
                        "lon": round(coords_by_name[str(it.get("name") or "").lower()][1], 4),
                    }
                    if str(it.get("name") or "").lower() in coords_by_name
                    else {}
                ),
            }
            for it in raw_items
        ]
        proximity_hint = ""
        non_stays = [it for it in raw_items if str(it.get("kind") or "") != "stay"]
        if len(coords_by_name) >= 2 and non_stays:
            target_days = payload.days or max(2, min(5, math.ceil(len(non_stays) / 2)))
            suggested_clusters = _cluster_places_by_distance(non_stays, coords_by_name, target_days)
            cluster_lines = [
                f"Day {idx}: " + " -> ".join(str(p.get("name")) for p in grp)
                for idx, grp in enumerate(suggested_clusters, start=1)
            ]
            proximity_hint = (
                "Suggested geographic proximity clusters (keep nearby places on the same day):\n"
                + "\n".join(cluster_lines)
                + "\n"
            )

        llm_prompt = (
            f"Destination: {destination}\n"
            f"Dates: {payload.dates or 'flexible'}\n"
            f"Target days: {payload.days or 'auto'}\n"
            f"Context: {context_str or 'none'}\n"
            f"{proximity_hint}"
            f"Current board items: {compact_items}\n"
            f"User command: {clean_prompt}\n"
            "Return updates, removals, additions, and a short confirmation message."
        )
        for provider in providers:
            try:
                raw = await provider.extract_structured(
                    system_instruction=BOARD_AGENT_SYSTEM_INSTRUCTION,
                    prompt=llm_prompt,
                    schema=_LLMBoardAgentPlan,
                )
                if isinstance(raw, dict):
                    llm_plan = _LLMBoardAgentPlan.model_validate(raw)
                    break
            except Exception as error:  # noqa: BLE001
                log_event(
                    logger,
                    "warning",
                    "board_agent_llm_failed",
                    provider=provider.name,
                    model=provider.model_name,
                    detail=str(error)[:200],
                )

    added_items: list[dict[str, Any]] = []
    if llm_plan is not None:
        remove_set = set(llm_plan.remove)
        updates_by_id = {u.id: u for u in llm_plan.updates}
        next_items: list[dict[str, Any]] = []

        for item in raw_items:
            item_id = str(item.get("id"))
            if item_id in remove_set:
                continue
            updated = dict(item)
            patch = updates_by_id.get(item_id)
            if patch is not None:
                if "day" in patch.model_fields_set:
                    updated["day"] = _normalize_day(patch.day)
                if patch.time is not None:
                    updated["time"] = patch.time
                if patch.note is not None:
                    updated["note"] = patch.note.strip()
                if patch.recommended is not None:
                    updated["recommended"] = patch.recommended
            next_items.append(updated)

        for addition in llm_plan.add:
            subj = (addition.subject or f"{addition.name}, {destination}").strip()
            new_entry: dict[str, Any] = {
                "id": f"board-{uuid4().hex[:8]}",
                "name": addition.name.strip(),
                "subject": subj,
                "place": (addition.place or destination).strip() if destination != "your destination" else addition.place,
                "kind": "stay" if addition.kind == "stay" else "place",
                "day": _normalize_day(addition.day),
                "time": addition.time,
                "note": addition.note.strip(),
                "neighborhood": addition.neighborhood,
                "recommended": addition.recommended,
                "photoUrl": None,
            }
            added_items.append(new_entry)
            next_items.append(new_entry)

        message = llm_plan.message.strip()
    else:
        next_items, added_items, message = _deterministic_board_reshape(
            prompt=clean_prompt,
            items=raw_items,
            days=payload.days,
            destination=destination,
            coords_by_name=coords_by_name,
        )

    # Resolve photos for newly added items lacking a photoUrl
    if resolve_photos and added_items:
        queries: list[tuple[str, PhotoKind]] = [
            (
                str(it.get("subject") or it.get("name") or ""),
                "scene" if it.get("kind") == "stay" else "named",
            )
            for it in added_items
        ]
        resolved = await resolve_photos_batch(
            queries,
            max_concurrency=4,
            overall_timeout_s=3.0,
            timeout_s=2.0,
        )
        for idx, it in enumerate(added_items):
            if idx < len(resolved) and resolved[idx]:
                it["photoUrl"] = resolved[idx].get("url")

    return {
        "items": next_items,
        "message": message,
    }


def _fallback_ask_response(
    prompt: str,
    place: str | None,
    saved: list[str],
) -> tuple[str, list[dict[str, Any]]]:
    saved_lower = {s.strip().lower() for s in saved if s.strip()}
    destination = (place or "").strip()
    if not destination:
        for key, spread in CURATED_SPREADS.items():
            if key in prompt.lower():
                destination = spread["destination"]
                break
    if not destination:
        destination = "Kyoto"

    curated = CURATED_SPREADS.get(destination.lower())
    places: list[dict[str, Any]] = []
    if curated:
        for card in curated["places"]:
            if card["title"].lower() in saved_lower:
                continue
            places.append(
                {
                    "name": card["title"],
                    "subject": f"{card['title']}, {curated['destination']}",
                    "note": card["note"][:180],
                    "kind": "place",
                    "photoUrl": None,
                }
            )
    if not places:
        places = [
            {
                "name": f"{destination} Old Quarter Coffee Walk",
                "subject": f"{destination} old town cafe street",
                "note": f"Start slow with local espresso and neighborhood bakeries in {destination}.",
                "kind": "place",
                "photoUrl": None,
            },
            {
                "name": f"{destination} Sunset Overlook",
                "subject": f"{destination} skyline sunset viewpoint",
                "note": f"Golden-hour viewpoint above {destination} before an unhurried dinner.",
                "kind": "place",
                "photoUrl": None,
            },
        ]

    answer = (
        f"For {destination}, pair one atmospheric morning neighborhood with an unhurried "
        f"food or sunset stop nearby. Here are {len(places[:3])} picks you can drag straight onto your board."
    )
    return answer, places[:3]


async def answer_planner_ask(
    payload: BoardAskRequest,
    *,
    router: ModelRouter | None = None,
    resolve_photos: bool = True,
) -> dict[str, Any]:
    """Answer open-ended travel questions in the Itinerary Ask Panel and return draggable places."""
    guard = guard_text_input(payload.prompt, field_name="ask_prompt", check_scope=True)
    clean_prompt = guard.sanitized_text
    context_str = _stringify_context(payload.context)

    providers = _deduplicated_providers(router)
    llm_ans: _LLMAskResponse | None = None

    if providers:
        llm_prompt = (
            f"Destination: {payload.place or 'unspecified'}\n"
            f"Dates: {payload.dates or 'flexible'}\n"
            f"Already saved on board: {payload.saved[:20]}\n"
            f"Context: {context_str or 'none'}\n"
            f"Traveler question: {clean_prompt}\n"
            "Give a concise answer and 2-4 specific draggable places not already saved."
        )
        for provider in providers:
            try:
                raw = await provider.extract_structured(
                    system_instruction=ASK_BOARD_SYSTEM_INSTRUCTION,
                    prompt=llm_prompt,
                    schema=_LLMAskResponse,
                )
                if isinstance(raw, dict):
                    llm_ans = _LLMAskResponse.model_validate(raw)
                    break
            except Exception as error:  # noqa: BLE001
                log_event(
                    logger,
                    "warning",
                    "board_ask_llm_failed",
                    provider=provider.name,
                    model=provider.model_name,
                    detail=str(error)[:200],
                )

    if llm_ans is not None:
        answer = llm_ans.answer.strip()
        dest_hint = (payload.place or "").strip()
        places = [
            {
                "name": p.name.strip(),
                "subject": (p.subject.strip() or f"{p.name.strip()} {dest_hint}").strip(),
                "note": p.note.strip(),
                "kind": p.kind,
                "photoUrl": None,
            }
            for p in llm_ans.places[:5]
        ]
    else:
        answer, places = _fallback_ask_response(clean_prompt, payload.place, payload.saved)

    if resolve_photos and places:
        queries: list[tuple[str, PhotoKind]] = [
            (p["subject"] or p["name"], "scene" if p["kind"] == "stay" else "named")
            for p in places
        ]
        resolved = await resolve_photos_batch(
            queries,
            max_concurrency=4,
            overall_timeout_s=3.0,
            timeout_s=2.0,
        )
        for idx, p in enumerate(places):
            if idx < len(resolved) and resolved[idx]:
                p["photoUrl"] = resolved[idx].get("url")

    return {
        "answer": answer,
        "places": places,
    }
