from __future__ import annotations

from app.schemas.trips import TripPlanRequest
from app.services.providers.base import AIProvider


class ModelRouter:
    """Routes workflow tasks across fast, standard, and escalated pro provider chains."""

    def __init__(
        self,
        *,
        providers: list[AIProvider] | None = None,
        tier_providers: dict[str, list[AIProvider]] | None = None,
    ) -> None:
        if tier_providers is not None:
            self._tiers: dict[str, list[AIProvider]] = {
                tier: list(chain) for tier, chain in tier_providers.items() if chain
            }
        elif providers is not None:
            self._tiers = {"standard": list(providers)} if providers else {}
        else:
            self._tiers = {}

    @property
    def all_provider_names(self) -> list[str]:
        seen: list[str] = []
        for chain in self._tiers.values():
            for provider in chain:
                if provider.name not in seen:
                    seen.append(provider.name)
        return seen

    def select_tier(
        self,
        request: TripPlanRequest,
        *,
        task: str = "plan",
        escalate: bool = False,
    ) -> str:
        if task in {"intake", "extract", "quarantine_extract"}:
            return "fast" if self._tiers.get("fast") else "standard"

        should_escalate = escalate or (
            request.number_of_days >= 7 and len(request.preferences or []) >= 3
        )
        if should_escalate and self._tiers.get("pro"):
            return "pro"
        if self._tiers.get("standard"):
            return "standard"
        if self._tiers.get("fast"):
            return "fast"
        return "standard"

    def get_chain(self, tier: str) -> list[AIProvider]:
        ordered: list[AIProvider] = []
        seen_keys: set[tuple[str, str]] = set()
        fallback_order = (
            [tier, "standard", "fast", "pro"]
            if tier != "standard"
            else ["standard", "fast", "pro"]
        )
        for candidate_tier in fallback_order:
            for provider in self._tiers.get(candidate_tier, []):
                key = (provider.name, provider.model_name)
                if key not in seen_keys:
                    seen_keys.add(key)
                    ordered.append(provider)
        return ordered
