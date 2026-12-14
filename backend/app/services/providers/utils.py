import json
from typing import Any

from app.services.providers.base import ProviderError


def extract_usage_metrics(raw_message: Any) -> dict[str, int]:
    """Extract input, output, and cached prompt tokens from LangChain AIMessage metadata."""
    usage = getattr(raw_message, "usage_metadata", None)
    if not isinstance(usage, dict):
        response_meta = getattr(raw_message, "response_metadata", None) or {}
        usage = response_meta.get("token_usage") or response_meta.get("usage_metadata") or {}
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}

    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    cached_tokens = int(usage.get("cached_content_token_count") or 0)

    input_details = usage.get("input_token_details") or usage.get("prompt_tokens_details")
    if isinstance(input_details, dict) and not cached_tokens:
        cached_tokens = int(
            input_details.get("cache_read")
            or input_details.get("cached_tokens")
            or 0
        )

    return {
        "input_tokens": max(input_tokens, 0),
        "output_tokens": max(output_tokens, 0),
        "cached_input_tokens": max(cached_tokens, 0),
    }


def unwrap_structured_response(
    response: Any,
    *,
    provider_label: str,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Unwrap either include_raw=True dict or direct Pydantic/dict output with usage metrics."""
    usage = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}
    parsed = response

    if isinstance(response, dict) and ("raw" in response or "parsed" in response or "parsing_error" in response):
        if response.get("parsing_error"):
            raise ProviderError(f"{provider_label} structured parsing failed: {response['parsing_error']}")
        usage = extract_usage_metrics(response.get("raw"))
        parsed = response.get("parsed")

    if hasattr(parsed, "model_dump"):
        return parsed.model_dump(mode="json"), usage
    if isinstance(parsed, dict):
        return parsed, usage

    raise ProviderError(f"{provider_label} returned an invalid structured response.")


def extract_json_object(raw_text: str) -> dict:
    cleaned_text = raw_text.strip().replace("```json", "").replace("```", "").strip()

    try:
        parsed = json.loads(cleaned_text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for index, character in enumerate(cleaned_text):
        if character != "{":
            continue

        try:
            parsed, _ = decoder.raw_decode(cleaned_text[index:])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    raise ProviderError("Provider did not return valid JSON.")
