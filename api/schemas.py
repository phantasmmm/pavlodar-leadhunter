"""Pydantic schemas for Pavlodar LeadHunter API (Overture Maps + OpenStreetMap)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ScoreReasonDTO(BaseModel):
    code: str
    label: str
    points: int
    detail: str


class WebsiteAnalysisDTO(BaseModel):
    id: int
    url_checked: str
    final_url: str | None = None
    is_reachable: bool
    http_status: int | None = None
    error_message: str | None = None
    uses_https: bool
    response_time_ms: int | None = None
    page_size_kb: float | None = None
    has_viewport_meta: bool
    has_responsive_css: bool
    mobile_friendly: bool
    has_title: bool
    page_title: str | None = None
    has_main_sections: bool
    detected_sections: list[str] = Field(default_factory=list)
    navigation_score: int | None = None
    navigation_details: str | None = None
    has_contacts: bool
    detected_contacts: dict[str, Any] = Field(default_factory=dict)
    is_social_or_directory_only: bool
    lighthouse_used: bool
    lighthouse_performance: int | None = None
    lighthouse_mobile_score: int | None = None
    lighthouse_accessibility: int | None = None
    lighthouse_seo: int | None = None
    lighthouse_error: str | None = None
    quality_summary: str | None = None
    checked_at: datetime


class CompanyNoteDTO(BaseModel):
    id: int
    content: str
    created_at: datetime


class CompanySummaryDTO(BaseModel):
    id: int
    external_id: str
    source: str
    source_label: str
    merged_sources: list[str] = Field(default_factory=list)
    name: str
    alternate_names: list[str] = Field(default_factory=list)
    category_id: int | None = None
    category_name: str
    primary_raw_category: str | None = None
    address: str | None = None
    locality: str | None = None
    phone: str | None = None
    website: str | None = None
    source_url: str | None = None
    rating: float | None = None
    review_count: int | None = None
    confidence: float | None = None
    operating_status: str | None = None
    dataset_version: str | None = None
    source_updated_at: str | None = None
    contacts_available: bool
    website_status: str
    website_status_label: str
    lead_score: int
    lead_priority: str
    score_reasons: list[ScoreReasonDTO] = Field(default_factory=list)
    crm_status: str
    crm_status_label: str
    notes: str
    discovered_at: datetime
    updated_at: datetime
    last_analyzed_at: datetime | None = None


class CompanyDetailDTO(CompanySummaryDTO):
    secondary_categories: list[str] = Field(default_factory=list)
    rubrics: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    websites: list[str] = Field(default_factory=list)
    socials: list[str] = Field(default_factory=list)
    email: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    raw_sources: list[dict[str, Any]] = Field(default_factory=list)
    latest_analysis: WebsiteAnalysisDTO | None = None
    analyses: list[WebsiteAnalysisDTO] = Field(default_factory=list)
    note_entries: list[CompanyNoteDTO] = Field(default_factory=list)


class PaginatedCompaniesDTO(BaseModel):
    items: list[CompanySummaryDTO]
    total: int
    page: int
    page_size: int
    total_pages: int


class CompanyUpdateRequest(BaseModel):
    crm_status: str | None = None
    notes: str | None = None
    website: str | None = None
    phone: str | None = None
    email: str | None = None
    category_id: int | None = None


class NoteCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class BatchAnalyzeRequest(BaseModel):
    company_ids: list[int] | None = None
    only_unanalyzed: bool = True


class CategoryDTO(BaseModel):
    id: int
    slug: str
    name: str
    search_query: str
    overture_categories: list[str] = Field(default_factory=list)
    osm_tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    is_default: bool
    is_active: bool
    company_count: int = 0
    created_at: datetime


class CategoryCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    search_query: str = Field(min_length=2, max_length=240)
    overture_categories: list[str] = Field(default_factory=list)
    osm_tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    is_active: bool = True


class CategoryUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    search_query: str | None = Field(default=None, min_length=2, max_length=240)
    overture_categories: list[str] | None = None
    osm_tags: list[str] | None = None
    keywords: list[str] | None = None
    is_active: bool | None = None


class SearchStartRequest(BaseModel):
    category_id: int | None = None
    custom_query: str | None = Field(default=None, max_length=200)
    sources: list[str] = Field(default_factory=lambda: ["overture", "openstreetmap"])
    max_results: int = Field(default=500, ge=1, le=5000)
    auto_analyze: bool | None = None
    force_refresh: bool = False


class SearchSessionDTO(BaseModel):
    id: int
    source: str
    sources: list[str] = Field(default_factory=list)
    dataset_version: str | None = None
    boundary_mode: str = "admin_polygon"
    category_id: int | None = None
    category_name: str
    query: str
    city: str
    region_id: str | None = None
    status: str
    is_live_running: bool = False
    max_results: int
    page_size: int
    current_page: int
    total_available: int | None = None
    processed_count: int
    created_count: int
    updated_count: int
    merged_count: int = 0
    skipped_duplicates: int
    error_count: int = 0
    auto_analyze: bool
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    started_at: datetime
    finished_at: datetime | None = None
    updated_at: datetime


class BoundaryStatusDTO(BaseModel):
    available: bool
    city: str
    mode: str
    is_exact_admin_boundary: bool
    display_name: str
    source: str | None = None
    osm_type: str | None = None
    osm_id: str | None = None
    bbox: list[float] | None = None
    area_km2: float | None = None
    fetched_at: str | None = None
    age_days: int | None = None
    is_stale: bool = False
    warning: str | None = None
    geojson_path: str | None = None


class OvertureCheckResponse(BaseModel):
    ok: bool
    latest_release: str | None = None
    parquet_uri: str | None = None
    cloud_provider: str
    message: str


class SettingsDTO(BaseModel):
    city_name: str
    country_name: str
    overture_stac_url: str
    overture_cloud_provider: str
    overture_min_confidence: float
    overture_include_closed: bool
    overture_timeout_sec: int
    overpass_url: str
    overpass_timeout_sec: int
    overpass_request_delay_sec: float
    nominatim_url: str
    osm_local_file: str
    custom_bbox: str
    use_custom_bbox: bool
    boundary: BoundaryStatusDTO
    analyzer_timeout_sec: int
    analyzer_use_lighthouse: bool
    analyzer_lighthouse_timeout_sec: int
    analyzer_auto_analyze_on_search: bool
    lighthouse_available: bool
    lighthouse_status_message: str
    data_sources: list[dict[str, str]]


class SettingsUpdateRequest(BaseModel):
    city_name: str | None = None
    country_name: str | None = None
    overture_stac_url: str | None = None
    overture_cloud_provider: str | None = None
    overture_min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    overture_include_closed: bool | None = None
    overture_timeout_sec: int | None = Field(default=None, ge=15, le=300)
    overpass_url: str | None = None
    overpass_timeout_sec: int | None = Field(default=None, ge=10, le=180)
    overpass_request_delay_sec: float | None = Field(default=None, ge=1.0, le=15.0)
    nominatim_url: str | None = None
    osm_local_file: str | None = None
    custom_bbox: str | None = None
    use_custom_bbox: bool | None = None
    analyzer_timeout_sec: int | None = Field(default=None, ge=3, le=60)
    analyzer_use_lighthouse: bool | None = None
    analyzer_lighthouse_timeout_sec: int | None = Field(default=None, ge=15, le=120)
    analyzer_auto_analyze_on_search: bool | None = None


class CategoryStatDTO(BaseModel):
    category_id: int | None
    category_name: str
    total: int
    no_website: int
    problematic: int
    high_priority: int
    avg_score: float


class DashboardDTO(BaseModel):
    city: str
    boundary: BoundaryStatusDTO
    total_companies: int
    no_website_count: int
    problematic_websites_count: int
    unreachable_websites_count: int
    modern_websites_count: int
    high_priority_count: int
    avg_lead_score: float
    last_data_update_at: datetime | None = None
    latest_dataset_version: str | None = None
    source_stats: list[dict[str, Any]]
    category_stats: list[CategoryStatDTO]
    crm_stats: list[dict[str, Any]]
    website_status_stats: list[dict[str, Any]]
    recent_sessions: list[SearchSessionDTO]
