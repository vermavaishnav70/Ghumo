from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.core.logging import get_logger, log_event
from app.dependencies import get_access_token, get_current_user, get_planner_store
from app.domains.journals.schemas import (
    DeleteResourceData,
    DeleteResourceResponseEnvelope,
    PlannerJournalListResponseEnvelope,
    PlannerJournalResponseEnvelope,
    PlannerJournalUpsertRequest,
    SavedPlaceListResponseEnvelope,
    SavedPlaceResponseEnvelope,
    SavedPlaceUpsertRequest,
)
from app.domains.journals.store import PlannerStoreError, SupabasePlannerStore
from app.schemas.auth import AuthenticatedUser

router = APIRouter(prefix="/api/planner", tags=["planner-journals"])
logger = get_logger("wanderlust.journals")


@router.get("/journals", response_model=PlannerJournalListResponseEnvelope)
async def list_planner_journals(
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> PlannerJournalListResponseEnvelope | JSONResponse:
    try:
        items = await store.list_journals(user=current_user, access_token=access_token)
        return PlannerJournalListResponseEnvelope(success=True, data=items)
    except PlannerStoreError as error:
        log_event(logger, "error", "list_journals_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=PlannerJournalListResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.get("/journals/{journal_id}", response_model=PlannerJournalResponseEnvelope)
async def get_planner_journal(
    journal_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> PlannerJournalResponseEnvelope | JSONResponse:
    try:
        item = await store.get_journal(
            user=current_user,
            access_token=access_token,
            journal_id=journal_id,
        )
        if not item:
            return JSONResponse(
                status_code=404,
                content=PlannerJournalResponseEnvelope(
                    success=False, data=None, error="Planner journal not found."
                ).model_dump(mode="json"),
            )
        return PlannerJournalResponseEnvelope(success=True, data=item)
    except PlannerStoreError as error:
        log_event(logger, "error", "get_journal_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=PlannerJournalResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.post(
    "/journals",
    response_model=PlannerJournalResponseEnvelope,
    status_code=status.HTTP_200_OK,
)
async def upsert_planner_journal(
    payload: PlannerJournalUpsertRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> PlannerJournalResponseEnvelope | JSONResponse:
    try:
        item = await store.upsert_journal(
            user=current_user,
            access_token=access_token,
            payload=payload,
        )
        return PlannerJournalResponseEnvelope(success=True, data=item)
    except PlannerStoreError as error:
        log_event(logger, "error", "upsert_journal_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=PlannerJournalResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.delete(
    "/journals/{journal_id}",
    response_model=DeleteResourceResponseEnvelope,
)
async def delete_planner_journal(
    journal_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> DeleteResourceResponseEnvelope | JSONResponse:
    try:
        deleted = await store.delete_journal(
            user=current_user,
            access_token=access_token,
            journal_id=journal_id,
        )
        if not deleted:
            return JSONResponse(
                status_code=404,
                content=DeleteResourceResponseEnvelope(
                    success=False, data=None, error="Planner journal not found."
                ).model_dump(mode="json"),
            )
        return DeleteResourceResponseEnvelope(
            success=True,
            data=DeleteResourceData(deleted=True, id=journal_id),
        )
    except PlannerStoreError as error:
        log_event(logger, "error", "delete_journal_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=DeleteResourceResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.get("/saved-places", response_model=SavedPlaceListResponseEnvelope)
async def list_saved_places(
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> SavedPlaceListResponseEnvelope | JSONResponse:
    try:
        items = await store.list_saved_places(
            user=current_user, access_token=access_token
        )
        return SavedPlaceListResponseEnvelope(success=True, data=items)
    except PlannerStoreError as error:
        log_event(logger, "error", "list_saved_places_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=SavedPlaceListResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.post("/saved-places", response_model=SavedPlaceResponseEnvelope)
async def upsert_saved_place(
    payload: SavedPlaceUpsertRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> SavedPlaceResponseEnvelope | JSONResponse:
    try:
        item = await store.upsert_saved_place(
            user=current_user,
            access_token=access_token,
            payload=payload,
        )
        return SavedPlaceResponseEnvelope(success=True, data=item)
    except PlannerStoreError as error:
        log_event(logger, "error", "upsert_saved_place_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=SavedPlaceResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )


@router.delete(
    "/saved-places/{place_key}",
    response_model=DeleteResourceResponseEnvelope,
)
async def delete_saved_place(
    place_key: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access_token: str = Depends(get_access_token),
    store: SupabasePlannerStore = Depends(get_planner_store),
) -> DeleteResourceResponseEnvelope | JSONResponse:
    try:
        deleted = await store.delete_saved_place(
            user=current_user,
            access_token=access_token,
            place_key=place_key,
        )
        return DeleteResourceResponseEnvelope(
            success=True,
            data=DeleteResourceData(deleted=deleted, id=place_key),
        )
    except PlannerStoreError as error:
        log_event(logger, "error", "delete_saved_place_failed", detail=error.user_message)
        return JSONResponse(
            status_code=error.status_code,
            content=DeleteResourceResponseEnvelope(
                success=False, data=None, error=error.user_message
            ).model_dump(mode="json"),
        )
