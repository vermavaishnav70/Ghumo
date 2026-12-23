from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.trips import ExplorePlaceCard, TripPlanMeta


class PlannerJournalUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    journal_id: str | None = Field(default=None, max_length=120)
    title: str = Field(min_length=1, max_length=160)
    active_destination: str | None = Field(default=None, max_length=120)
    spreads: list[dict[str, Any]] = Field(default_factory=list, max_length=12)
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=60)
    trip_request: dict[str, Any] | None = None
    trip_data: dict[str, Any] | None = None
    board_items: list[dict[str, Any]] = Field(default_factory=list, max_length=120)
    dates: str | None = Field(default=None, max_length=120)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        clean = "".join(ch for ch in str(value or "") if ch >= " ").strip()
        if not clean:
            raise ValueError("must not be empty")
        return clean[:160]

    @model_validator(mode="after")
    def enforce_payload_size_limit(self) -> "PlannerJournalUpsertRequest":
        serialized = json.dumps(
            {
                "spreads": self.spreads,
                "messages": self.messages,
                "trip_request": self.trip_request,
                "trip_data": self.trip_data,
                "board_items": self.board_items,
                "dates": self.dates,
            },
            default=str,
        ).encode("utf-8")
        if len(serialized) > 256_000:
            raise ValueError("Planner journal payload exceeds 256 KB limit.")
        return self


class PlannerJournalSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    active_destination: str | None = None
    created_at: datetime
    updated_at: datetime


class PlannerJournalDetail(PlannerJournalSummary):
    spreads: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    trip_request: dict[str, Any] | None = None
    trip_data: dict[str, Any] | None = None
    board_items: list[dict[str, Any]] = Field(default_factory=list)
    dates: str | None = None


class PlannerJournalResponseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    data: PlannerJournalDetail | None = None
    error: str | None = None
    meta: TripPlanMeta | None = None


class PlannerJournalListResponseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    data: list[PlannerJournalSummary] | None = None
    error: str | None = None
    meta: TripPlanMeta | None = None


class SavedPlaceUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    place_key: str = Field(min_length=1, max_length=120)
    kind: Literal["place", "stay"] = "place"
    destination: str | None = Field(default=None, max_length=120)
    place: ExplorePlaceCard

    @field_validator("kind", mode="before")
    @classmethod
    def normalize_kind(cls, value: str | None) -> str:
        return "stay" if str(value or "").strip().lower() == "stay" else "place"


class SavedPlaceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    place_key: str
    kind: Literal["place", "stay"]
    destination: str | None = None
    place: ExplorePlaceCard
    created_at: datetime


class SavedPlaceResponseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    data: SavedPlaceItem | None = None
    error: str | None = None
    meta: TripPlanMeta | None = None


class SavedPlaceListResponseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    data: list[SavedPlaceItem] | None = None
    error: str | None = None
    meta: TripPlanMeta | None = None


class DeleteResourceData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deleted: bool
    id: str


class DeleteResourceResponseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    data: DeleteResourceData | None = None
    error: str | None = None
    meta: TripPlanMeta | None = None
