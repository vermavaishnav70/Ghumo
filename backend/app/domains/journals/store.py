from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone

from supabase import Client, create_client
from supabase.client import ClientOptions

from app.core.logging import get_logger, log_event
from app.domains.journals.schemas import (
    PlannerJournalDetail,
    PlannerJournalSummary,
    PlannerJournalUpsertRequest,
    SavedPlaceItem,
    SavedPlaceUpsertRequest,
)
from app.schemas.auth import AuthenticatedUser


logger = get_logger("wanderlust.journals.store")


@dataclass(frozen=True)
class PlannerStoreError(Exception):
    user_message: str
    status_code: int


class SupabasePlannerStore:
    """Supabase persistence for per-user Planner Journals and Hearted Places/Stays."""

    def __init__(self, supabase_url: str | None, supabase_anon_key: str | None):
        self._supabase_url = supabase_url
        self._supabase_anon_key = supabase_anon_key

    @property
    def is_configured(self) -> bool:
        return bool(self._supabase_url and self._supabase_anon_key)

    async def list_journals(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
    ) -> list[PlannerJournalSummary]:
        return await asyncio.to_thread(self._list_journals_sync, user, access_token)

    async def get_journal(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
        journal_id: str,
    ) -> PlannerJournalDetail | None:
        return await asyncio.to_thread(
            self._get_journal_sync, user, access_token, journal_id
        )

    async def upsert_journal(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
        payload: PlannerJournalUpsertRequest,
    ) -> PlannerJournalDetail:
        return await asyncio.to_thread(
            self._upsert_journal_sync, user, access_token, payload
        )

    async def delete_journal(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
        journal_id: str,
    ) -> bool:
        return await asyncio.to_thread(
            self._delete_journal_sync, user, access_token, journal_id
        )

    async def list_saved_places(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
    ) -> list[SavedPlaceItem]:
        return await asyncio.to_thread(
            self._list_saved_places_sync, user, access_token
        )

    async def upsert_saved_place(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
        payload: SavedPlaceUpsertRequest,
    ) -> SavedPlaceItem:
        return await asyncio.to_thread(
            self._upsert_saved_place_sync, user, access_token, payload
        )

    async def delete_saved_place(
        self,
        *,
        user: AuthenticatedUser,
        access_token: str,
        place_key: str,
    ) -> bool:
        return await asyncio.to_thread(
            self._delete_saved_place_sync, user, access_token, place_key
        )

    def _list_journals_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
    ) -> list[PlannerJournalSummary]:
        client = self._authed_client(access_token)
        try:
            response = (
                client.table("planner_journals")
                .select("id,title,active_destination,created_at,updated_at")
                .eq("user_id", user.id)
                .order("updated_at", desc=True)
                .limit(20)
                .execute()
            )
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_list_journals_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not load planner journals. Ensure supabase/schema.sql has been applied.",
                status_code=502,
            ) from error

        return [
            PlannerJournalSummary.model_validate(row)
            for row in (response.data or [])
        ]

    def _get_journal_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
        journal_id: str,
    ) -> PlannerJournalDetail | None:
        client = self._authed_client(access_token)
        try:
            response = (
                client.table("planner_journals")
                .select("*")
                .eq("id", journal_id)
                .eq("user_id", user.id)
                .limit(1)
                .execute()
            )
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_get_journal_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not load planner journal.",
                status_code=502,
            ) from error

        rows = response.data or []
        if not rows:
            return None
        return self._to_journal_detail(rows[0])

    def _upsert_journal_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
        payload: PlannerJournalUpsertRequest,
    ) -> PlannerJournalDetail:
        client = self._authed_client(access_token)
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        row_data = {
            "user_id": user.id,
            "title": payload.title,
            "active_destination": payload.active_destination,
            "spreads_json": payload.spreads,
            "messages_json": payload.messages,
            "trip_request_json": payload.trip_request,
            "trip_data_json": payload.trip_data,
            "updated_at": now_iso,
        }
        try:
            if payload.journal_id:
                response = (
                    client.table("planner_journals")
                    .update(row_data)
                    .eq("id", payload.journal_id)
                    .eq("user_id", user.id)
                    .execute()
                )
                rows = response.data or []
                if rows:
                    return self._to_journal_detail(rows[0])

            response = client.table("planner_journals").insert(row_data).execute()
            rows = response.data or []
            if not rows:
                raise PlannerStoreError(
                    user_message="Planner journal could not be saved.",
                    status_code=502,
                )
            return self._to_journal_detail(rows[0])
        except PlannerStoreError:
            raise
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_upsert_journal_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not save planner journal. Ensure supabase/schema.sql has been applied.",
                status_code=502,
            ) from error

    def _delete_journal_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
        journal_id: str,
    ) -> bool:
        client = self._authed_client(access_token)
        try:
            response = (
                client.table("planner_journals")
                .delete()
                .eq("id", journal_id)
                .eq("user_id", user.id)
                .execute()
            )
            return bool(response.data)
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_delete_journal_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not delete planner journal.",
                status_code=502,
            ) from error

    def _list_saved_places_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
    ) -> list[SavedPlaceItem]:
        client = self._authed_client(access_token)
        try:
            response = (
                client.table("saved_places")
                .select("*")
                .eq("user_id", user.id)
                .order("created_at", desc=True)
                .limit(50)
                .execute()
            )
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_list_saved_places_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not load saved places. Ensure supabase/schema.sql has been applied.",
                status_code=502,
            ) from error

        return [self._to_saved_place(row) for row in (response.data or [])]

    def _upsert_saved_place_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
        payload: SavedPlaceUpsertRequest,
    ) -> SavedPlaceItem:
        client = self._authed_client(access_token)
        row_data = {
            "user_id": user.id,
            "place_key": payload.place_key,
            "kind": payload.kind,
            "destination": payload.destination,
            "place_json": payload.place.model_dump(mode="json"),
        }
        try:
            response = (
                client.table("saved_places")
                .upsert(row_data, on_conflict="user_id,place_key")
                .execute()
            )
            rows = response.data or []
            if not rows:
                raise PlannerStoreError(
                    user_message="Saved place could not be persisted.",
                    status_code=502,
                )
            return self._to_saved_place(rows[0])
        except PlannerStoreError:
            raise
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_upsert_saved_place_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not save hearted place. Ensure supabase/schema.sql has been applied.",
                status_code=502,
            ) from error

    def _delete_saved_place_sync(
        self,
        user: AuthenticatedUser,
        access_token: str,
        place_key: str,
    ) -> bool:
        client = self._authed_client(access_token)
        try:
            response = (
                client.table("saved_places")
                .delete()
                .eq("user_id", user.id)
                .eq("place_key", place_key)
                .execute()
            )
            return bool(response.data)
        except Exception as error:  # noqa: BLE001
            log_event(logger, "error", "supabase_delete_saved_place_error", raw_error=str(error)[:300])
            raise PlannerStoreError(
                user_message="Could not remove saved place.",
                status_code=502,
            ) from error

    def _authed_client(self, access_token: str) -> Client:
        if not self.is_configured:
            raise PlannerStoreError(
                user_message="Supabase persistence is not configured on the backend.",
                status_code=503,
            )
        client = create_client(
            self._supabase_url,
            self._supabase_anon_key,
            options=ClientOptions(
                auto_refresh_token=False,
                persist_session=False,
            ),
        )
        client.postgrest.auth(access_token)
        return client

    @staticmethod
    def _to_journal_detail(row: dict) -> PlannerJournalDetail:
        return PlannerJournalDetail.model_validate(
            {
                "id": row["id"],
                "title": row["title"],
                "active_destination": row.get("active_destination"),
                "spreads": row.get("spreads_json") or [],
                "messages": row.get("messages_json") or [],
                "trip_request": row.get("trip_request_json"),
                "trip_data": row.get("trip_data_json"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    @staticmethod
    def _to_saved_place(row: dict) -> SavedPlaceItem:
        return SavedPlaceItem.model_validate(
            {
                "id": row["id"],
                "place_key": row["place_key"],
                "kind": row.get("kind") or "place",
                "destination": row.get("destination"),
                "place": row["place_json"],
                "created_at": row["created_at"],
            }
        )
