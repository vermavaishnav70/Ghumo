from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger, log_event

logger = get_logger("wanderlust.photo_service")

PhotoKind = Literal["named", "scene"]

USER_AGENT = "WanderlustTripPlanner/1.0 (https://wanderlust.local; editorial-moodboard)"
HIT_TTL_SECONDS = 12 * 3600
MISS_TTL_SECONDS = 5 * 60
MAX_CACHE_ENTRIES = 1024
MIN_PHOTO_DIMENSION = 280

_PHOTO_CACHE: dict[tuple[str, str], tuple[float, dict[str, str] | None]] = {}

_DISALLOWED_EXTENSIONS = (
    ".svg",
    ".tif",
    ".tiff",
    ".gif",
    ".pdf",
    ".ogg",
    ".ogv",
    ".webm",
    ".mp4",
    ".xcf",
    ".djvu",
)
_ALLOWED_EXTENSIONS = (".jpg", ".jpeg", ".webp", ".png")
_IRRELEVANT_IMAGE_KEYWORDS = (
    "logo",
    "icon",
    "diagram",
    "locator_map",
    "blank_map",
    "coat_of_arms",
    "coat-of-arms",
    "flag_of_",
    "flag-of-",
    "emblem",
    "seal_of_",
    "map_of_",
    "chart",
    "schematic",
    "blueprint",
    "crest",
    "insignia",
    "heraldry",
    "portrait",
    "headshot",
    "self-portrait",
    "self_portrait",
    "signature",
    "autograph",
    "mugshot",
    "avatar",
    "gravestone",
    "wikinews",
    "commons-logo",
    "question_book",
    "ambox",
    "stub",
)
_KNOWN_PHOTO_HOSTS = (
    "images.unsplash.com",
    "images.pexels.com",
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = {
    "the", "and", "for", "with", "near", "from", "into", "over", "walk",
    "tour", "trip", "travel", "place", "best", "local", "old", "new",
    "hotel", "stay", "view", "street", "city", "town", "district", "quarter",
    "landscape", "architecture", "morning", "evening", "sunset", "photo",
}


def clear_photo_cache() -> None:
    """Clear the in-memory photo TTL cache (used in tests)."""
    _PHOTO_CACHE.clear()


def _strip_html(text: str | None) -> str:
    if not text:
        return ""
    return _HTML_TAG_RE.sub("", str(text)).strip()


def _meaningful_tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOPWORDS}


def _has_strong_relevance(query: str, title: str, snippet: str = "") -> bool:
    """Check whether a Wikipedia/Wikimedia result actually matches the query/destination."""
    q_tokens = _meaningful_tokens(query)
    if not q_tokens:
        return True
    haystack_tokens = _meaningful_tokens(f"{title} {snippet}")
    if not haystack_tokens:
        return False
    overlap = q_tokens & haystack_tokens
    if not overlap:
        return False
    # For single-token queries, exact token match is enough; for multi-token queries,
    # require at least 2 matching tokens or >= 50% of meaningful query tokens.
    if len(q_tokens) == 1:
        return True
    return len(overlap) >= 2 or (len(overlap) / len(q_tokens)) >= 0.5


def _is_valid_photo_url(
    url: str | None,
    *,
    title: str = "",
    mime: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> bool:
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False

    if width is not None and height is not None:
        if width < MIN_PHOTO_DIMENSION or height < MIN_PHOTO_DIMENSION:
            return False

    lower_url = cleaned.lower()
    lower_path = parsed.path.lower()
    lower_title = (title or "").lower().replace(" ", "_")

    if mime:
        lower_mime = mime.lower()
        if "svg" in lower_mime or "gif" in lower_mime or not lower_mime.startswith("image/"):
            return False
        if lower_mime not in ("image/jpeg", "image/jpg", "image/webp", "image/png"):
            return False

    for ext in _DISALLOWED_EXTENSIONS:
        if lower_path.endswith(ext) or f"{ext}/" in lower_path or f"{ext}?" in lower_url:
            return False

    for kw in _IRRELEVANT_IMAGE_KEYWORDS:
        if kw in lower_path or kw in lower_title:
            return False

    host = (parsed.hostname or "").lower()
    if any(host == h or host.endswith(f".{h}") for h in _KNOWN_PHOTO_HOSTS):
        return True

    if any(lower_path.endswith(ext) for ext in _ALLOWED_EXTENSIONS):
        return True

    if mime in ("image/jpeg", "image/jpg", "image/webp", "image/png"):
        return True

    return False


def _cache_get(key: tuple[str, str]) -> tuple[bool, dict[str, str] | None]:
    entry = _PHOTO_CACHE.get(key)
    if entry is None:
        return False, None
    expires_at, value = entry
    if time.monotonic() >= expires_at:
        _PHOTO_CACHE.pop(key, None)
        return False, None
    return True, value


def _cache_set(key: tuple[str, str], value: dict[str, str] | None) -> None:
    if len(_PHOTO_CACHE) >= MAX_CACHE_ENTRIES:
        oldest_key = next(iter(_PHOTO_CACHE))
        _PHOTO_CACHE.pop(oldest_key, None)
    ttl = HIT_TTL_SECONDS if value is not None else MISS_TTL_SECONDS
    _PHOTO_CACHE[key] = (time.monotonic() + ttl, value)


async def _fetch_wikipedia_lead(client: httpx.AsyncClient, query: str) -> dict[str, str] | None:
    res = await client.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": 4,
            "prop": "pageimages|info|extracts",
            "exintro": 1,
            "explaintext": 1,
            "exchars": 240,
            "inprop": "url",
            "piprop": "thumbnail|original",
            "pithumbsize": 1200,
            "format": "json",
        },
        headers={"User-Agent": USER_AGENT},
    )
    if res.status_code != 200:
        return None
    pages = ((res.json() or {}).get("query") or {}).get("pages") or {}
    sorted_pages = sorted(pages.values(), key=lambda p: p.get("index", 999))
    for page in sorted_pages:
        title = str(page.get("title") or "")
        extract = str(page.get("extract") or "")
        if not _has_strong_relevance(query, title, extract):
            continue
        thumb_obj = page.get("thumbnail") or {}
        orig_obj = page.get("original") or {}
        candidate = thumb_obj.get("source") or orig_obj.get("source")
        w = thumb_obj.get("width") or orig_obj.get("width")
        h = thumb_obj.get("height") or orig_obj.get("height")
        if _is_valid_photo_url(candidate, title=title, width=w, height=h):
            return {
                "url": str(candidate),
                "title": title or query,
                "creator": "Wikipedia contributors",
                "license": "CC BY-SA",
                "landing": str(page.get("fullurl") or f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"),
            }
    return None


async def _fetch_wikimedia_commons(client: httpx.AsyncClient, query: str) -> dict[str, str] | None:
    res = await client.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrlimit": 6,
            "prop": "imageinfo",
            "iiprop": "url|mime|size|extmetadata",
            "iiurlwidth": 1200,
            "format": "json",
        },
        headers={"User-Agent": USER_AGENT},
    )
    if res.status_code != 200:
        return None
    pages = ((res.json() or {}).get("query") or {}).get("pages") or {}
    sorted_pages = sorted(pages.values(), key=lambda p: p.get("index", 999))
    for page in sorted_pages:
        title = str(page.get("title") or "")
        info_list = page.get("imageinfo") or []
        if not info_list:
            continue
        info = info_list[0]
        mime = info.get("mime")
        url = info.get("thumburl") or info.get("url")
        w = info.get("thumbwidth") or info.get("width")
        h = info.get("thumbheight") or info.get("height")
        meta = info.get("extmetadata") or {}
        desc = _strip_html((meta.get("ImageDescription") or {}).get("value"))
        if not _has_strong_relevance(query, title, desc):
            continue
        if not _is_valid_photo_url(url, title=title, mime=mime, width=w, height=h):
            continue
        artist = _strip_html((meta.get("Artist") or {}).get("value")) or "Wikimedia Commons"
        license_name = _strip_html((meta.get("LicenseShortName") or {}).get("value")) or "CC"
        return {
            "url": str(url),
            "title": title.removeprefix("File:"),
            "creator": artist[:120],
            "license": license_name[:80],
            "landing": str(info.get("descriptionurl") or url),
        }
    return None


async def _fetch_unsplash(
    client: httpx.AsyncClient,
    query: str,
    access_key: str,
) -> dict[str, str] | None:
    if not access_key:
        return None
    res = await client.get(
        "https://api.unsplash.com/search/photos",
        params={"query": query, "per_page": 5, "content_filter": "high"},
        headers={
            "Authorization": f"Client-ID {access_key}",
            "Accept-Version": "v1",
            "User-Agent": USER_AGENT,
        },
    )
    if res.status_code != 200:
        return None
    results = (res.json() or {}).get("results") or []
    for item in results:
        urls = item.get("urls") or {}
        photo_url = urls.get("regular") or urls.get("full") or urls.get("small")
        title = str(item.get("alt_description") or item.get("description") or query)
        w = item.get("width")
        h = item.get("height")
        if not _is_valid_photo_url(photo_url, title=title, width=w, height=h):
            continue
        user = item.get("user") or {}
        links = item.get("links") or {}
        return {
            "url": str(photo_url),
            "title": title[:160],
            "creator": str(user.get("name") or user.get("username") or "Unsplash")[:120],
            "license": "Unsplash License",
            "landing": str(links.get("html") or "https://unsplash.com"),
        }
    return None


async def _fetch_pexels(
    client: httpx.AsyncClient,
    query: str,
    api_key: str,
) -> dict[str, str] | None:
    if not api_key:
        return None
    res = await client.get(
        "https://api.pexels.com/v1/search",
        params={"query": query, "per_page": 4},
        headers={
            "Authorization": api_key,
            "User-Agent": USER_AGENT,
        },
    )
    if res.status_code != 200:
        return None
    photos = (res.json() or {}).get("photos") or []
    for item in photos:
        src = item.get("src") or {}
        photo_url = src.get("large2x") or src.get("large") or src.get("original")
        title = str(item.get("alt") or query)
        if not _is_valid_photo_url(photo_url, title=title):
            continue
        return {
            "url": str(photo_url),
            "title": title[:160],
            "creator": str(item.get("photographer") or "Pexels")[:120],
            "license": "Pexels License",
            "landing": str(item.get("url") or "https://www.pexels.com"),
        }
    return None


async def _fetch_openverse(client: httpx.AsyncClient, query: str) -> dict[str, str] | None:
    res = await client.get(
        "https://api.openverse.org/v1/images/",
        params={"q": query, "page_size": 5, "mature": "false"},
        headers={"User-Agent": USER_AGENT},
    )
    if res.status_code != 200:
        return None
    results = (res.json() or {}).get("results") or []
    for item in results:
        photo_url = item.get("url") or item.get("thumbnail")
        title = str(item.get("title") or query)
        w = item.get("width")
        h = item.get("height")
        if not _is_valid_photo_url(photo_url, title=title, width=w, height=h):
            continue
        return {
            "url": str(photo_url),
            "title": title[:160],
            "creator": str(item.get("creator") or "Openverse")[:120],
            "license": str(item.get("license") or "CC").upper()[:80],
            "landing": str(item.get("foreign_landing_url") or photo_url),
        }
    return None


async def resolve_photo(
    query: str,
    kind: PhotoKind = "named",
    *,
    unsplash_access_key: str | None = None,
    pexels_api_key: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 3.5,
    use_cache: bool = True,
) -> dict[str, str] | None:
    """Resolve an editorial travel photo with strict relevance & quality filtering."""
    clean_query = " ".join(str(query or "").split()).strip()
    if not clean_query:
        return None
    normalized_kind: PhotoKind = "scene" if kind == "scene" else "named"
    cache_key = (normalized_kind, clean_query.lower())

    if use_cache:
        hit, cached_val = _cache_get(cache_key)
        if hit:
            return cached_val

    settings = get_settings()
    u_key = unsplash_access_key if unsplash_access_key is not None else settings.unsplash_access_key
    p_key = pexels_api_key if pexels_api_key is not None else settings.pexels_api_key

    if normalized_kind == "scene":
        order = ("unsplash", "pexels", "wikimedia", "openverse", "wikipedia")
    else:
        # For named landmarks: Wikipedia (strict title/snippet match) -> Unsplash -> Pexels -> Wikimedia -> Openverse
        order = ("wikipedia", "unsplash", "pexels", "wikimedia", "openverse")

    client_kwargs: dict[str, Any] = {"timeout": timeout_s, "follow_redirects": True}
    if transport is not None:
        client_kwargs["transport"] = transport

    resolved: dict[str, str] | None = None
    async with httpx.AsyncClient(**client_kwargs) as client:
        for provider_name in order:
            try:
                if provider_name == "wikipedia":
                    resolved = await _fetch_wikipedia_lead(client, clean_query)
                elif provider_name == "wikimedia":
                    resolved = await _fetch_wikimedia_commons(client, clean_query)
                elif provider_name == "unsplash":
                    resolved = await _fetch_unsplash(client, clean_query, u_key)
                elif provider_name == "pexels":
                    resolved = await _fetch_pexels(client, clean_query, p_key)
                elif provider_name == "openverse":
                    resolved = await _fetch_openverse(client, clean_query)
            except Exception as error:  # noqa: BLE001
                log_event(
                    logger,
                    "debug",
                    "photo_provider_failed",
                    provider=provider_name,
                    query=clean_query[:80],
                    detail=str(error)[:160],
                )
                resolved = None

            if resolved is not None:
                break

    if use_cache:
        _cache_set(cache_key, resolved)
    return resolved


async def resolve_photos_batch(
    queries: list[tuple[str, PhotoKind]],
    *,
    max_concurrency: int = 5,
    overall_timeout_s: float = 4.5,
    timeout_s: float = 2.5,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, str] | None]:
    """Resolve multiple photo queries in parallel with a strict overall timeout."""
    if not queries:
        return []
    semaphore = asyncio.Semaphore(max(1, max_concurrency))
    results: list[dict[str, str] | None] = [None] * len(queries)

    async def _worker(index: int, q: str, k: PhotoKind) -> None:
        async with semaphore:
            try:
                results[index] = await resolve_photo(
                    q,
                    kind=k,
                    transport=transport,
                    timeout_s=timeout_s,
                )
            except Exception:  # noqa: BLE001
                results[index] = None

    tasks = [asyncio.create_task(_worker(i, q, k)) for i, (q, k) in enumerate(queries)]
    try:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=overall_timeout_s)
    except asyncio.TimeoutError:
        for task in tasks:
            if not task.done():
                task.cancel()
    return results
