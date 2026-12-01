"""Dashboard analytics router."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from api.schemas import BoundaryStatusDTO, CategoryStatDTO, DashboardDTO
from api.serializers import serialize_search_session
from config.settings import get_settings
from database.connection import get_db
from database.models import (
    CRM_STATUSES,
    CRM_STATUS_LABELS,
    SOURCE_LABELS,
    WEBSITE_STATUSES,
    WEBSITE_STATUS_LABELS,
    Company,
    SearchSession,
)
from services.boundary import boundary_manager

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardDTO)
def get_dashboard(db: Session = Depends(get_db)) -> DashboardDTO:
    settings = get_settings()
    boundary_status = BoundaryStatusDTO(**boundary_manager.get_status_sync(settings))

    # Single aggregate SQL query for all KPIs + data freshness (replaces 7 table scans)
    agg = (
        db.query(
            func.count(Company.id).label("total"),
            func.sum(case((Company.website_status == "no_website", 1), else_=0)).label("no_website"),
            func.sum(case((Company.website_status == "unreachable", 1), else_=0)).label("unreachable"),
            func.sum(case((Company.website_status == "needs_review", 1), else_=0)).label("needs_review"),
            func.sum(case((Company.website_status == "modern_working", 1), else_=0)).label("modern"),
            func.sum(case((Company.lead_score >= 70, 1), else_=0)).label("high_priority"),
            func.avg(Company.lead_score).label("avg_score"),
            func.max(Company.updated_at).label("last_update"),
        )
        .one()
    )

    total_companies = int(agg.total or 0)
    no_website_count = int(agg.no_website or 0)
    unreachable_count = int(agg.unreachable or 0)
    needs_review_count = int(agg.needs_review or 0)
    modern_count = int(agg.modern or 0)
    high_priority_count = int(agg.high_priority or 0)
    avg_lead_score = round(float(agg.avg_score), 1) if agg.avg_score is not None else 0.0
    last_data_update_at = agg.last_update

    latest_completed = (
        db.query(SearchSession.dataset_version)
        .filter(SearchSession.dataset_version.isnot(None), SearchSession.dataset_version != "")
        .order_by(SearchSession.started_at.desc())
        .first()
    )
    latest_dataset_version = latest_completed[0] if latest_completed else None

    # Source breakdown
    src_counts_raw = dict(
        db.query(Company.source, func.count(Company.id)).group_by(Company.source).all()
    )
    source_stats = [
        {
            "source": src,
            "label": SOURCE_LABELS.get(src, src),
            "count": int(cnt),
        }
        for src, cnt in src_counts_raw.items()
    ]

    # Category breakdown
    cat_rows = (
        db.query(
            Company.category_id,
            Company.category_name,
            func.count(Company.id).label("total"),
            func.sum(case((Company.website_status == "no_website", 1), else_=0)).label("no_website"),
            func.sum(
                case(
                    (Company.website_status.in_(["unreachable", "needs_review"]), 1),
                    else_=0,
                )
            ).label("problematic"),
            func.sum(case((Company.lead_score >= 70, 1), else_=0)).label("high_priority"),
            func.avg(Company.lead_score).label("avg_score"),
        )
        .group_by(Company.category_id, Company.category_name)
        .order_by(func.count(Company.id).desc())
        .all()
    )
    category_stats = [
        CategoryStatDTO(
            category_id=row.category_id,
            category_name=row.category_name,
            total=int(row.total or 0),
            no_website=int(row.no_website or 0),
            problematic=int(row.problematic or 0),
            high_priority=int(row.high_priority or 0),
            avg_score=round(float(row.avg_score or 0.0), 1),
        )
        for row in cat_rows
    ]

    crm_counts_raw = dict(
        db.query(Company.crm_status, func.count(Company.id)).group_by(Company.crm_status).all()
    )
    crm_stats = [
        {
            "status": status,
            "label": CRM_STATUS_LABELS[status],
            "count": int(crm_counts_raw.get(status, 0)),
        }
        for status in CRM_STATUSES
    ]

    ws_counts_raw = dict(
        db.query(Company.website_status, func.count(Company.id))
        .group_by(Company.website_status)
        .all()
    )
    website_status_stats = [
        {
            "status": status,
            "label": WEBSITE_STATUS_LABELS[status],
            "count": int(ws_counts_raw.get(status, 0)),
        }
        for status in WEBSITE_STATUSES
    ]

    recent_sessions_rows = (
        db.query(SearchSession).order_by(SearchSession.started_at.desc()).limit(8).all()
    )
    recent_sessions = [serialize_search_session(s) for s in recent_sessions_rows]

    return DashboardDTO(
        city=settings.city_name,
        boundary=boundary_status,
        total_companies=int(total_companies),
        no_website_count=int(no_website_count),
        problematic_websites_count=int(unreachable_count + needs_review_count),
        unreachable_websites_count=int(unreachable_count),
        modern_websites_count=int(modern_count),
        high_priority_count=high_priority_count,
        avg_lead_score=avg_lead_score,
        last_data_update_at=last_data_update_at,
        latest_dataset_version=latest_dataset_version,
        source_stats=source_stats,
        category_stats=category_stats,
        crm_stats=crm_stats,
        website_status_stats=website_status_stats,
        recent_sessions=recent_sessions,
    )
