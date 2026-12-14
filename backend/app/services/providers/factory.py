from app.core.config import Settings
from app.services.providers.base import AIProvider
from app.services.providers.gemini import GeminiProvider
from app.services.providers.groq import GroqProvider


def _make_provider(
    provider_name: str,
    *,
    settings: Settings,
    gemini_model: str,
    groq_model: str,
) -> AIProvider | None:
    if provider_name == "gemini" and settings.gemini_api_key:
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model_name=gemini_model,
            timeout_s=settings.request_timeout_s,
        )
    if provider_name == "groq" and settings.groq_api_key:
        return GroqProvider(
            api_key=settings.groq_api_key,
            model_name=groq_model,
            timeout_s=settings.request_timeout_s,
        )
    return None


def build_provider_chain(settings: Settings) -> list[AIProvider]:
    providers: list[AIProvider] = []

    for provider_name in settings.provider_order:
        provider = _make_provider(
            provider_name,
            settings=settings,
            gemini_model=settings.gemini_model,
            groq_model=settings.groq_model,
        )
        if provider is not None:
            providers.append(provider)

    return providers


def build_routed_provider_chains(settings: Settings) -> dict[str, list[AIProvider]]:
    """Build fast, standard, and pro provider chains while honoring configured provider order."""
    fast_chain: list[AIProvider] = []
    standard_chain: list[AIProvider] = []
    pro_chain: list[AIProvider] = []

    for provider_name in settings.provider_order:
        fast = _make_provider(
            provider_name,
            settings=settings,
            gemini_model=settings.gemini_fast_model,
            groq_model=settings.groq_fast_model,
        )
        if fast is not None:
            fast_chain.append(fast)

        standard = _make_provider(
            provider_name,
            settings=settings,
            gemini_model=settings.gemini_model,
            groq_model=settings.groq_model,
        )
        if standard is not None:
            standard_chain.append(standard)

        pro = _make_provider(
            provider_name,
            settings=settings,
            gemini_model=settings.gemini_pro_model,
            groq_model=settings.groq_model,
        )
        if pro is not None:
            pro_chain.append(pro)

    if settings.gemini_api_key and standard_chain:
        # Ensure pro escalations fall back cleanly to standard Gemini flash if pro is throttled.
        for std in standard_chain:
            if not any(
                p.name == std.name and p.model_name == std.model_name for p in pro_chain
            ):
                pro_chain.append(std)

    return {
        "fast": fast_chain,
        "standard": standard_chain,
        "pro": pro_chain,
    }
