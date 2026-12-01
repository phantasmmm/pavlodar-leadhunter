"""Search sessions and free open-data collection endpoints (Overture Maps + OpenStreetMap)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.schemas import SearchSessionDTO, SearchStartRequest
from api.serializers import serialize_search_session
from database.connection import get_db
from database.models import SearchSession
from services.search_manager import search_manager

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("/sessions", response_model=list[SearchSessionDTO])
def list_search_sessions(limit: int = 30, db: Session = Depends(get_db)) -> list[SearchSessionDTO]:
    safe_limit = max(1, min(100, limit))
    rows = (
        db.query(SearchSession)
        .order_by(SearchSession.started_at.desc())
        .limit(safe_limit)
        .all()
    )
    return [serialize_search_session(row) for row in rows]


@router.get("/sessions/{session_id}", response_model=SearchSessionDTO)
def get_search_session(session_id: int, db: Session = Depends(get_db)) -> SearchSessionDTO:
    row = db.query(SearchSession).filter(SearchSession.id == session_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Сессия поиска не найдена.")
    return serialize_search_session(row)


@router.post("/start", response_model=SearchSessionDTO, status_code=status.HTTP_201_CREATED)
async def start_search(payload: SearchStartRequest) -> SearchSessionDTO:
    try:
        session = await search_manager.start_search(
            category_id=payload.category_id,
            custom_query=payload.custom_query,
            sources=payload.sources,
            max_results=payload.max_results,
            auto_analyze=payload.auto_analyze,
            force_refresh=payload.force_refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_search_session(session)


@router.post("/sessions/{session_id}/stop", response_model=SearchSessionDTO)
async def stop_search(session_id: int) -> SearchSessionDTO:
    try:
        session = await search_manager.stop_search(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serialize_search_session(session)


@router.post("/sessions/{session_id}/resume", response_model=SearchSessionDTO)
async def resume_search(session_id: int) -> SearchSessionDTO:
    try:
        session = await search_manager.resume_search(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return serialize_search_session(session)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_search_session(session_id: int, db: Session = Depends(get_db)) -> None:
    if search_manager.is_running(session_id):
        raise HTTPException(
            status_code=400,
            detail="Сначала остановите активную сессию поиска перед удалением.",
        )
    row = db.query(SearchSession).filter(SearchSession.id == session_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Сессия поиска не найдена.")
    db.delete(row)
    db.commit()
