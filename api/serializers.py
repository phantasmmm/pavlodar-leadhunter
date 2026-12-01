"""Shared ORM-to-DTO serializers for FastAPI routers."""

from __future__ import annotations

import json
from typing import Any

from api.schemas import (
    CompanyDetailDTO,
    CompanyNoteDTO,
    CompanySummaryDTO,
    ScoreReasonDTO,
    SearchSessionDTO,
    WebsiteAnalysisDTO,
)
from database.models import (
    CRM_STATUS_LABELS,
    SOURCE_LABELS,
    WEBSITE_STATUS_LABELS,
    Company,
    SearchSession,
    WebsiteAnalysis,
)
from services.search_manager import search_manager
from services.utils import safe_json_dict as _safe_json_dict
from services.utils import safe_json_list as _safe_json_list


def serialize_analysis(analysis: WebsiteAnalysis) -> WebsiteAnalysisDTO:
    return WebsiteAnalysisDTO(
        id=analysis.id,
        url_checked=analysis.url_checked,
        final_url=analysis.final_url,
        is_reachable=analysis.is_reachable,
        http_status=analysis.http_status,
        error_message=analysis.error_message,
        uses_https=analysis.uses_https,
        response_time_ms=analysis.response_time_ms,
        page_size_kb=analysis.page_size_kb,
        has_viewport_meta=analysis.has_viewport_meta,
        has_responsive_css=analysis.has_responsive_css,
        mobile_friendly=analysis.mobile_friendly,
        has_title=analysis.has_title,
        page_title=analysis.page_title,
        has_main_sections=analysis.has_main_sections,
        detected_sections=[str(s) for s in _safe_json_list(analysis.detected_sections_json)],
        navigation_score=analysis.navigation_score,
        navigation_details=analysis.navigation_details,
        has_contacts=analysis.has_contacts,
        detected_contacts=_safe_json_dict(analysis.detected_contacts_json),
        is_social_or_directory_only=analysis.is_social_or_directory_only,
        lighthouse_used=analysis.lighthouse_used,
        lighthouse_performance=analysis.lighthouse_performance,
        lighthouse_mobile_score=analysis.lighthouse_mobile_score,
        lighthouse_accessibility=analysis.lighthouse_accessibility,
        lighthouse_seo=analysis.lighthouse_seo,
        lighthouse_error=analysis.lighthouse_error,
        quality_summary=analysis.quality_summary,
        checked_at=analysis.checked_at,
    )


def serialize_company_summary(company: Company) -> CompanySummaryDTO:
    reasons = [
        ScoreReasonDTO(**item)
        for item in _safe_json_list(company.score_reasons_json)
        if isinstance(item, dict) and "label" in item
    ]
    merged_sources = [str(x) for x in _safe_json_list(company.merged_sources_json)] or [company.source]
    return CompanySummaryDTO(
        id=company.id,
        external_id=company.external_id,
        source=company.source,
        source_label=SOURCE_LABELS.get(company.source, company.source),
        merged_sources=merged_sources,
        name=company.name,
        alternate_names=[str(x) for x in _safe_json_list(company.alternate_names_json)],
        category_id=company.category_id,
        category_name=company.category_name,
        primary_raw_category=company.primary_raw_category,
        address=company.address,
        locality=company.locality,
        phone=company.phone,
        website=company.website,
        source_url=company.source_url or company.twogis_url,
        rating=company.rating,
        review_count=company.review_count,
        confidence=company.confidence,
        operating_status=company.operating_status,
        dataset_version=company.dataset_version,
        source_updated_at=company.source_updated_at,
        contacts_available=company.contacts_available,
        website_status=company.website_status,
        website_status_label=WEBSITE_STATUS_LABELS.get(company.website_status, company.website_status),
        lead_score=company.lead_score,
        lead_priority=company.lead_priority,
        score_reasons=reasons,
        crm_status=company.crm_status,
        crm_status_label=CRM_STATUS_LABELS.get(company.crm_status, company.crm_status),
        notes=company.notes or "",
        discovered_at=company.discovered_at,
        updated_at=company.updated_at,
        last_analyzed_at=company.last_analyzed_at,
    )


def serialize_company_detail(company: Company) -> CompanyDetailDTO:
    summary = serialize_company_summary(company)
    analyses = [serialize_analysis(a) for a in company.analyses]
    note_entries = [
        CompanyNoteDTO(id=n.id, content=n.content, created_at=n.created_at)
        for n in company.note_entries
    ]
    raw_sources = [
        item for item in _safe_json_list(company.raw_sources_json) if isinstance(item, dict)
    ]
    return CompanyDetailDTO(
        **summary.model_dump(),
        secondary_categories=[str(x) for x in _safe_json_list(company.secondary_categories_json)],
        rubrics=[str(x) for x in _safe_json_list(company.rubrics_json)],
        phones=[str(x) for x in _safe_json_list(company.phones_json)],
        websites=[str(x) for x in _safe_json_list(company.websites_json)],
        socials=[str(x) for x in _safe_json_list(company.socials_json)],
        email=company.email,
        latitude=company.latitude,
        longitude=company.longitude,
        raw_sources=raw_sources,
        latest_analysis=analyses[0] if analyses else None,
        analyses=analyses,
        note_entries=note_entries,
    )


def serialize_search_session(session: SearchSession) -> SearchSessionDTO:
    sources = [str(s) for s in _safe_json_list(session.sources_json)] or [session.source]
    return SearchSessionDTO(
        id=session.id,
        source=session.source,
        sources=sources,
        dataset_version=session.dataset_version,
        boundary_mode=session.boundary_mode,
        category_id=session.category_id,
        category_name=session.category_name,
        query=session.query,
        city=session.city,
        region_id=session.region_id,
        status=session.status,
        is_live_running=search_manager.is_running(session.id),
        max_results=session.max_results,
        page_size=session.page_size,
        current_page=session.current_page,
        total_available=session.total_available,
        processed_count=session.processed_count,
        created_count=session.created_count,
        updated_count=session.updated_count,
        merged_count=session.merged_count,
        skipped_duplicates=session.skipped_duplicates,
        error_count=session.error_count or 0,
        auto_analyze=session.auto_analyze,
        error_message=session.error_message,
        warnings=[str(w) for w in _safe_json_list(session.warnings_json)],
        started_at=session.started_at,
        finished_at=session.finished_at,
        updated_at=session.updated_at,
    )
