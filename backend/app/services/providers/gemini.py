from typing import Any

from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from app.schemas.trips import ProviderTripPlanData
from app.services.providers.base import AIProvider, ProviderError
from app.services.providers.utils import unwrap_structured_response


class GeminiProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model_name: str,
        timeout_s: float,
        temperature: float = 0.4,
    ):
        super().__init__(name="gemini", model_name=model_name)
        self._client = ChatGoogleGenerativeAI(
            model=model_name,
            api_key=api_key,
            temperature=temperature,
            request_timeout=timeout_s,
        )
        self._structured_model = self._client.with_structured_output(
            ProviderTripPlanData,
            method="json_schema",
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
            raise ProviderError(f"Gemini request failed: {error}") from error

        parsed, usage = unwrap_structured_response(response, provider_label="Gemini")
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
            method="json_schema",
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
            raise ProviderError(f"Gemini structured extraction failed: {error}") from error

        parsed, usage = unwrap_structured_response(response, provider_label="Gemini")
        self.last_usage = usage
        return parsed
