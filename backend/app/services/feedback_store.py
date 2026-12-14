from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from uuid import uuid4

import httpx

from app.schemas.trips import TripFeedbackData, TripFeedbackRequest


@dataclass
class _FeedbackRecord:
    feedback_id: str
    request_id: str | None
    thread_id: str | None
    destination: str
    rating: str
    reason_tags: list[str]
    comment: str | None
    overrode_flight: bool
    overrode_stay: bool
    overrode_transport: bool
    approved_booking: bool | None
    recorded_at: datetime


class FeedbackStore:
    """Stores explicit & implicit HITL feedback in Supabase Postgres (when configured) or memory."""

    def __init__(
        self,
        supabase_url: str | None = None,
        supabase_anon_key: str | None = None,
    ) -> None:
        self._supabase_url = (supabase_url or "").strip().rstrip("/")
        self._supabase_anon_key = (supabase_anon_key or "").strip()
        self._lock = threading.Lock()
        self._records: list[_FeedbackRecord] = []

    @property
    def is_supabase_configured(self) -> bool:
        return bool(
            self._supabase_url
            and self._supabase_anon_key
            and "your-project-ref" not in self._supabase_url
            and "your_public_key" not in self._supabase_anon_key
        )

    async def record(self, payload: TripFeedbackRequest) -> TripFeedbackData:
        feedback_id = f"fb-{uuid4().hex[:16]}"
        now = datetime.now(tz=timezone.utc)
        persisted_to = "memory"

        if self.is_supabase_configured:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.post(
                        f"{self._supabase_url}/rest/v1/trip_feedback",
                        headers={
                            "apikey": self._supabase_anon_key,
                            "Authorization": f"Bearer {self._supabase_anon_key}",
                            "Content-Type": "application/json",
                            "Prefer": "return=minimal",
                        },
                        json={
                            "id": feedback_id,
                            "request_id": payload.request_id,
                            "thread_id": payload.thread_id,
                            "destination": payload.destination,
                            "rating": payload.rating,
                            "reason_tags": payload.reason_tags,
                            "comment": payload.comment,
                            "overrode_flight": payload.overrode_flight,
                            "overrode_stay": payload.overrode_stay,
                            "overrode_transport": payload.overrode_transport,
                            "approved_booking": payload.approved_booking,
                            "created_at": now.isoformat(),
                        },
                    )
                    if response.status_code in (200, 201, 204):
                        persisted_to = "supabase"
            except Exception:  # noqa: BLE001
                persisted_to = "memory"

        record = _FeedbackRecord(
            feedback_id=feedback_id,
            request_id=payload.request_id,
            thread_id=payload.thread_id,
            destination=payload.destination,
            rating=payload.rating,
            reason_tags=list(payload.reason_tags),
            comment=payload.comment,
            overrode_flight=payload.overrode_flight,
            overrode_stay=payload.overrode_stay,
            overrode_transport=payload.overrode_transport,
            approved_booking=payload.approved_booking,
            recorded_at=now,
        )
        with self._lock:
            self._records.append(record)

        return TripFeedbackData(
            feedback_id=feedback_id,
            recorded_at=now,
            persisted_to=persisted_to,
        )

    def summary_metrics(self) -> dict:
        with self._lock:
            records = list(self._records)

        total = len(records)
        if total == 0:
            return {
                "total": 0,
                "positive_rate": 0.0,
                "override_rate": 0.0,
                "top_reason_tags": {},
            }

        positive = sum(1 for r in records if r.rating == "up")
        overrides = sum(
            1
            for r in records
            if r.overrode_flight or r.overrode_stay or r.overrode_transport
        )
        tag_counts: dict[str, int] = {}
        for rec in records:
            for tag in rec.reason_tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1

        return {
            "total": total,
            "positive_rate": round(positive / total, 4),
            "override_rate": round(overrides / total, 4),
            "top_reason_tags": dict(
                sorted(tag_counts.items(), key=lambda item: -item[1])
            ),
        }
