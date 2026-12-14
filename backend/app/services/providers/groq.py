from typing import Any

from langchain_groq import ChatGroq
from pydantic import BaseModel

from app.schemas.trips import ProviderTripPlanData
from app.services.providers.base import AIProvider, ProviderError
from app.services.providers.utils import unwrap_structured_response


class GroqProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model_name: str,
        timeout_s: float,
        temperature: float = 0.2,
    ):
        super().__init__(name="groq", model_name=model_name)
        self._method = _resolve_structured_output_method(model_name)
        self._client = ChatGroq(
            model=model_name,
            api_key=api_key,
            temperature=temperature,
            timeout=timeout_s,
        )
        self._structured_model = self._client.with_structured_output(
            ProviderTripPlanData,
            method=self._method,
            include_raw=True,
        )

    async def generate_itinerary(
        self,
        *,
        system_instruction: str,
        prompt: str,
    ) -> dict[str, Any]:
        try:
            response = await self._structured_model.ainvoke(
                [
                    ("system", system_instruction),
                    ("human", prompt),
                ]
            )
        except Exception as error:  # noqa: BLE001
            raise ProviderError(f"Groq request failed: {error}") from error

        parsed, usage = unwrap_structured_response(response, provider_label="Groq")
        self.last_usage = usage
        return parsed

    async def extract_structured(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: type[BaseModel],
    ) -> dict[str, Any] | None:
        extractor = self._client.with_structured_output(
            schema,
            method=self._method,
            include_raw=True,
        )
        try:
            response = await extractor.ainvoke(
                [
                    ("system", system_instruction),
                    ("human", prompt),
                ]
            )
        except Exception as error:  # noqa: BLE001
            raise ProviderError(f"Groq structured extraction failed: {error}") from error

        parsed, usage = unwrap_structured_response(response, provider_label="Groq")
        self.last_usage = usage
        return parsed


def _resolve_structured_output_method(model_name: str) -> str:
    normalized_name = model_name.strip().lower()
    if (
        normalized_name.startswith("openai/gpt-oss")
        or normalized_name.startswith("moonshotai/kimi-k2")
        or normalized_name.startswith("meta-llama/llama-4")
    ):
        return "json_schema"

    return "json_mode"
