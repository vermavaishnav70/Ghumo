from __future__ import annotations

import json
import re

from pydantic import BaseModel, ConfigDict, Field

from app.prompts.registry import get_prompt
from app.services.guardrails import QuarantinedSource
from app.services.providers.base import AIProvider, ProviderError


class ExtractedStayMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=140)
    nightly_price_usd: int | None = Field(default=None, ge=10, le=10000)
    cancellation_note: str | None = Field(default=None, max_length=240)
    source_url: str = Field(min_length=1, max_length=500)


class ExtractedWebFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stay_mentions: list[ExtractedStayMention] = Field(default_factory=list, max_length=6)
    policy_notes: list[str] = Field(default_factory=list, max_length=6)
    price_range_usd: tuple[int, int] | None = None
    source_urls: list[str] = Field(default_factory=list, max_length=8)


_USD_PRICE_RE = re.compile(r"\$\s*(\d{2,4})(?:\s*/\s*night|\s*per\s*night)?", flags=re.IGNORECASE)
_CANCEL_NOTE_RE = re.compile(
    r"([^.]*\b(?:free\s+cancellation|refundable|non-refundable|cancel\s+up\s+to)\b[^.]*)",
    flags=re.IGNORECASE,
)


def _deterministic_extract(safe_sources: list[QuarantinedSource]) -> ExtractedWebFacts:
    prices: list[int] = []
    policy_notes: list[str] = []
    stay_mentions: list[ExtractedStayMention] = []
    source_urls: list[str] = []

    for src in safe_sources:
        source_urls.append(src.url)
        found_prices = [int(p) for p in _USD_PRICE_RE.findall(src.clean_snippet) if 20 <= int(p) <= 3000]
        prices.extend(found_prices)

        cancel_match = _CANCEL_NOTE_RE.search(src.clean_snippet)
        cancel_note = cancel_match.group(1).strip()[:200] if cancel_match else None
        if cancel_note and cancel_note not in policy_notes:
            policy_notes.append(cancel_note)

        if src.title and src.title != "External source":
            stay_mentions.append(
                ExtractedStayMention(
                    name=src.title[:140],
                    nightly_price_usd=found_prices[0] if found_prices else None,
                    cancellation_note=cancel_note,
                    source_url=src.url,
                )
            )

    price_range = (min(prices), max(prices)) if prices else None
    return ExtractedWebFacts(
        stay_mentions=stay_mentions[:6],
        policy_notes=policy_notes[:6],
        price_range_usd=price_range,
        source_urls=list(dict.fromkeys(source_urls))[:8],
    )


async def extract_quarantined_facts(
    sources: list[QuarantinedSource],
    *,
    providers: list[AIProvider] | None = None,
) -> ExtractedWebFacts:
    """Quarantine Extractor node: tool-less structured extraction over sanitized web snippets."""
    safe_sources = [src for src in sources if not src.injection_detected]
    if not safe_sources:
        return ExtractedWebFacts()

    allowed_urls = {src.url for src in safe_sources}

    if providers:
        template = get_prompt("extractor")
        snippet_payload = json.dumps(
            [
                {
                    "title": src.title,
                    "url": src.url,
                    "snippet": src.clean_snippet,
                }
                for src in safe_sources[:5]
            ],
            separators=(",", ":"),
            sort_keys=True,
        )
        prompt = f"{template.rules}\n\nSnippets JSON: {snippet_payload}"

        for provider in providers:
            try:
                raw_dict = await provider.extract_structured(
                    system_instruction=template.system,
                    prompt=prompt,
                    schema=ExtractedWebFacts,
                )
                if raw_dict is None:
                    continue
                validated = ExtractedWebFacts.model_validate(raw_dict)
                # Strip any URL the model invented outside the quarantined source URLs
                filtered_mentions = [
                    m for m in validated.stay_mentions if m.source_url in allowed_urls
                ]
                filtered_urls = [u for u in validated.source_urls if u in allowed_urls]
                return validated.model_copy(
                    update={
                        "stay_mentions": filtered_mentions,
                        "source_urls": filtered_urls or list(allowed_urls),
                    }
                )
            except (ProviderError, Exception):  # noqa: BLE001
                continue

    return _deterministic_extract(safe_sources)
