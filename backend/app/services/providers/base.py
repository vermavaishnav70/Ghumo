from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel


class ProviderError(RuntimeError):
    """Raised when an upstream provider fails or returns invalid data."""


class AIProvider(ABC):
    def __init__(self, name: str, model_name: str):
        self.name = name
        self.model_name = model_name
        self.last_usage: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
        }

    def get_last_usage(self) -> dict[str, int]:
        return dict(self.last_usage)

    @abstractmethod
    async def generate_itinerary(
        self,
        *,
        system_instruction: str,
        prompt: str,
    ) -> dict[str, Any]:
        raise NotImplementedError

    async def extract_structured(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: type[BaseModel],
    ) -> dict[str, Any] | None:
        """Optional tool-less structured extraction hook used by the quarantine node."""
        return None
