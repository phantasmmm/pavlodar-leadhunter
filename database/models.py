"""SQLAlchemy ORM models for Pavlodar LeadHunter (Overture Maps + OpenStreetMap)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.connection import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


WEBSITE_STATUSES: tuple[str, ...] = (
    "no_website",
    "needs_review",
    "unreachable",
    "modern_working",
)

WEBSITE_STATUS_LABELS: dict[str, str] = {
    "no_website": "Нет сайта",
    "needs_review": "Сайт найден — требуется проверка",
    "unreachable": "Сайт не открывается",
    "modern_working": "Современный и рабочий сайт",
    "contacts_unavailable": "Контакты не указаны в источнике",
}

CRM_STATUSES: tuple[str, ...] = (
    "new",
    "research",
    "ready",
    "contacted",
    "replied",
    "negotiation",
    "client",
    "rejected",
)

CRM_STATUS_LABELS: dict[str, str] = {
    "new": "Новый",
    "research": "Требует изучения",
    "ready": "Готов к контакту",
    "contacted": "Связался",
    "replied": "Ответил",
    "negotiation": "Переговоры",
    "client": "Клиент",
    "rejected": "Отказ",
}

SOURCE_LABELS: dict[str, str] = {
    "overture": "Overture Maps",
    "openstreetmap": "OpenStreetMap",
}


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    search_query: Mapped[str] = mapped_column(String(255), nullable=False)
    overture_categories_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    osm_tags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    keywords_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    companies: Mapped[list["Company"]] = relationship("Company", back_populates="category")


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_companies_source_external_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(64), default="overture", nullable=False, index=True)
    merged_sources_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    alternate_names_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    category_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    category_name: Mapped[str] = mapped_column(String(200), default="Другие локальные услуги", nullable=False, index=True)
    primary_raw_category: Mapped[str | None] = mapped_column(String(200), nullable=True)
    secondary_categories_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    rubrics_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    locality: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phones_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    websites_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    socials_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    twogis_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    operating_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_updated_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_sources_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    contacts_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    website_status: Mapped[str] = mapped_column(
        String(40), default="no_website", nullable=False, index=True
    )
    lead_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    lead_priority: Mapped[str] = mapped_column(String(20), default="low", nullable=False, index=True)
    score_reasons_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    crm_status: Mapped[str] = mapped_column(String(32), default="new", nullable=False, index=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    last_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    category: Mapped[Category | None] = relationship("Category", back_populates="companies")
    analyses: Mapped[list["WebsiteAnalysis"]] = relationship(
        "WebsiteAnalysis",
        back_populates="company",
        cascade="all, delete-orphan",
        order_by="desc(WebsiteAnalysis.checked_at)",
    )
    note_entries: Mapped[list["CompanyNote"]] = relationship(
        "CompanyNote",
        back_populates="company",
        cascade="all, delete-orphan",
        order_by="desc(CompanyNote.created_at)",
    )


class WebsiteAnalysis(Base):
    __tablename__ = "website_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )

    url_checked: Mapped[str] = mapped_column(String(500), nullable=False)
    final_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_reachable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    uses_https: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    response_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_size_kb: Mapped[float | None] = mapped_column(Float, nullable=True)

    has_viewport_meta: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_responsive_css: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mobile_friendly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    has_title: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    page_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    has_main_sections: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    detected_sections_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    navigation_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    navigation_details: Mapped[str | None] = mapped_column(Text, nullable=True)

    has_contacts: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    detected_contacts_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    is_social_or_directory_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    lighthouse_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lighthouse_performance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lighthouse_mobile_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lighthouse_accessibility: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lighthouse_seo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lighthouse_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    quality_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    company: Mapped[Company] = relationship("Company", back_populates="analyses")


class CompanyNote(Base):
    __tablename__ = "company_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    company: Mapped[Company] = relationship("Company", back_populates="note_entries")


class SearchSession(Base):
    __tablename__ = "search_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64), default="overture+openstreetmap", nullable=False)
    sources_json: Mapped[str] = mapped_column(Text, default='["overture", "openstreetmap"]', nullable=False)
    dataset_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    boundary_mode: Mapped[str] = mapped_column(String(32), default="admin_polygon", nullable=False)

    category_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )
    category_name: Mapped[str] = mapped_column(String(200), nullable=False)
    query: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="Павлодар", nullable=False)
    region_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    max_results: Mapped[int] = mapped_column(Integer, default=200, nullable=False)
    page_size: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    current_page: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_available: Mapped[int | None] = mapped_column(Integer, nullable=True)

    processed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    merged_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_duplicates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    auto_analyze: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    contacts_accessible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
