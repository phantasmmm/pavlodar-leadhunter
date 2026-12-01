"""Companies CRUD, CRM status/notes management, and website analysis endpoints."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import asc, desc, or_
from sqlalchemy.orm import Session, selectinload

from api.schemas import (
    BatchAnalyzeRequest,
    CompanyDetailDTO,
    CompanyNoteDTO,
    CompanyUpdateRequest,
    NoteCreateRequest,
    PaginatedCompaniesDTO,
)
from api.serializers import serialize_company_detail, serialize_company_summary
from database.connection import get_db
from database.models import CRM_STATUSES, Category, Company, CompanyNote, utcnow
from services.lead_scorer import apply_scoring_to_company
from services.search_manager import search_manager

router = APIRouter(prefix="/api/companies", tags=["companies"])


@router.get("", response_model=PaginatedCompaniesDTO)
def list_companies(
    search: str | None = Query(default=None),
    category_id: int | None = Query(default=None),
    source: str | None = Query(default=None),
    website_status: str | None = Query(default=None),
    no_website_only: bool = Query(default=False),
    crm_status: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    sort_by: str = Query(default="lead_score"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
) -> PaginatedCompaniesDTO:
    query = db.query(Company)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Company.name.ilike(pattern),
                Company.alternate_names_json.ilike(pattern),
                Company.address.ilike(pattern),
                Company.phone.ilike(pattern),
                Company.website.ilike(pattern),
                Company.category_name.ilike(pattern),
            )
        )

    if category_id is not None:
        query = query.filter(Company.category_id == category_id)

    if source and source.strip():
        src_val = source.strip()
        query = query.filter(
            or_(Company.source == src_val, Company.merged_sources_json.ilike(f'%"{src_val}"%'))
        )

    if no_website_only:
        query = query.filter(Company.website_status == "no_website")
    elif website_status and website_status.strip():
        query = query.filter(Company.website_status == website_status.strip())

    if crm_status and crm_status.strip():
        query = query.filter(Company.crm_status == crm_status.strip())

    if min_score is not None:
        query = query.filter(Company.lead_score >= min_score)

    sort_map = {
        "lead_score": Company.lead_score,
        "discovered_at": Company.discovered_at,
        "updated_at": Company.updated_at,
        "name": Company.name,
        "rating": Company.rating,
    }
    sort_col = sort_map.get(sort_by, Company.lead_score)
    order_fn = asc if sort_dir.lower() == "asc" else desc

    total = query.count()
    total_pages = max(1, math.ceil(total / page_size)) if total else 1
    offset = (page - 1) * page_size

    rows = (
        query.order_by(order_fn(sort_col), Company.id.desc())
        .offset(offset)
        .limit(page_size)
        .all()
    )

    return PaginatedCompaniesDTO(
        items=[serialize_company_summary(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/analyze-batch/status")
def get_batch_analysis_status() -> dict[str, object]:
    return search_manager.get_batch_analysis_status()


@router.post("/analyze-batch")
async def start_batch_analysis(payload: BatchAnalyzeRequest) -> dict[str, object]:
    return await search_manager.start_batch_analysis(
        company_ids=payload.company_ids,
        only_unanalyzed=payload.only_unanalyzed,
    )


@router.post("/deduplicate")
def deduplicate_companies(db: Session = Depends(get_db)) -> dict[str, int]:
    return search_manager.deduplicate_database(db)


@router.post("/delete-batch")
def delete_companies_batch(payload: dict[str, list[int]], db: Session = Depends(get_db)) -> dict[str, int]:
    ids = payload.get("ids") or []
    if not ids:
        return {"deleted": 0}
    deleted = db.query(Company).filter(Company.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    return {"deleted": int(deleted)}


@router.get("/{company_id}", response_model=CompanyDetailDTO)
def get_company(company_id: int, db: Session = Depends(get_db)) -> CompanyDetailDTO:
    company = (
        db.query(Company)
        .options(selectinload(Company.analyses), selectinload(Company.note_entries))
        .filter(Company.id == company_id)
        .first()
    )
    if company is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")
    return serialize_company_detail(company)


@router.patch("/{company_id}", response_model=CompanyDetailDTO)
def update_company(
    company_id: int,
    payload: CompanyUpdateRequest,
    db: Session = Depends(get_db),
) -> CompanyDetailDTO:
    company = (
        db.query(Company)
        .options(selectinload(Company.analyses), selectinload(Company.note_entries))
        .filter(Company.id == company_id)
        .first()
    )
    if company is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")

    should_rescore = False

    if payload.crm_status is not None:
        if payload.crm_status not in CRM_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Недопустимый CRM-статус: {payload.crm_status}.",
            )
        company.crm_status = payload.crm_status

    if payload.notes is not None:
        company.notes = payload.notes

    if payload.website is not None:
        new_site = payload.website.strip() or None
        if new_site != company.website:
            company.website = new_site
            company.contacts_available = True
            should_rescore = True

    if payload.phone is not None:
        company.phone = payload.phone.strip() or None
        should_rescore = True

    if payload.email is not None:
        company.email = payload.email.strip() or None

    if payload.category_id is not None:
        cat = db.query(Category).filter(Category.id == payload.category_id).first()
        if cat is None:
            raise HTTPException(status_code=404, detail="Выбранная категория не найдена.")
        company.category_id = cat.id
        company.category_name = cat.name

    if should_rescore:
        latest = company.analyses[0] if company.analyses and company.website else None
        if latest and company.website and latest.url_checked.rstrip("/") != company.website.rstrip("/"):
            latest = None
        apply_scoring_to_company(company, latest_analysis=latest)

    company.updated_at = utcnow()
    db.commit()
    db.refresh(company)
    return serialize_company_detail(company)


@router.post("/{company_id}/analyze", response_model=CompanyDetailDTO)
async def analyze_company(company_id: int, db: Session = Depends(get_db)) -> CompanyDetailDTO:
    exists = db.query(Company.id).filter(Company.id == company_id).first()
    if exists is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")

    await search_manager.analyze_company_by_id(company_id)

    db.expire_all()
    company = (
        db.query(Company)
        .options(selectinload(Company.analyses), selectinload(Company.note_entries))
        .filter(Company.id == company_id)
        .first()
    )
    if company is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")
    return serialize_company_detail(company)


@router.post("/{company_id}/notes", response_model=CompanyNoteDTO, status_code=status.HTTP_201_CREATED)
def add_company_note(
    company_id: int,
    payload: NoteCreateRequest,
    db: Session = Depends(get_db),
) -> CompanyNoteDTO:
    company = db.query(Company).filter(Company.id == company_id).first()
    if company is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")

    note = CompanyNote(company_id=company.id, content=payload.content.strip())
    db.add(note)
    company.updated_at = utcnow()
    db.commit()
    db.refresh(note)
    return CompanyNoteDTO(id=note.id, content=note.content, created_at=note.created_at)


@router.delete("/{company_id}/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_company_note(company_id: int, note_id: int, db: Session = Depends(get_db)) -> None:
    note = (
        db.query(CompanyNote)
        .filter(CompanyNote.id == note_id, CompanyNote.company_id == company_id)
        .first()
    )
    if note is None:
        raise HTTPException(status_code=404, detail="Заметка не найдена.")
    db.delete(note)
    db.commit()


@router.delete("/{company_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_company(company_id: int, db: Session = Depends(get_db)) -> None:
    company = db.query(Company).filter(Company.id == company_id).first()
    if company is None:
        raise HTTPException(status_code=404, detail="Компания не найдена.")
    db.delete(company)
    db.commit()
