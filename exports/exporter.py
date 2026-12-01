"""CSV, XLSX, and JSON export module for Pavlodar LeadHunter."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from typing import Literal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from database.models import SOURCE_LABELS, WEBSITE_STATUS_LABELS, Company
from services.utils import safe_json_list, safe_json_str_list

ExportScope = Literal["all", "no_website", "high_priority", "category", "selected"]

ATTRIBUTION_TEXT = (
    "Источники данных: Overture Maps Foundation (https://overturemaps.org, CDLA Permissive 2.0 / ODbL) "
    "и © OpenStreetMap contributors (https://www.openstreetmap.org/copyright, ODbL 1.0)."
)

EXPORT_HEADERS = [
    "ID (GERS / OSM)",
    "Источник",
    "Источники (объед.)",
    "Компания",
    "Альт. названия",
    "Категория",
    "Исходная категория",
    "Доп. категории",
    "Телефон",
    "Сайт",
    "Email",
    "Соцсети",
    "Адрес",
    "Населённый пункт",
    "Статус сайта",
    "Lead Score",
    "Причины оценки",
    "Confidence",
    "Статус работы",
    "Ссылка на карту",
    "Широта",
    "Долгота",
    "Дата данных источника",
    "Происхождение записи",
    "Дата парсинга",
]


def query_companies_for_export(
    db: Session,
    *,
    scope: ExportScope = "all",
    category_id: int | None = None,
    ids: list[int] | None = None,
) -> list[Company]:
    query = db.query(Company)
    if ids:
        query = query.filter(Company.id.in_(ids))
    elif scope == "no_website":
        query = query.filter(Company.website_status == "no_website")
    elif scope == "high_priority":
        query = query.filter(Company.lead_score >= 70)
    elif scope == "category":
        if category_id is None:
            raise ValueError("Для экспорта по категории необходимо указать category_id.")
        query = query.filter(Company.category_id == category_id)
    return query.order_by(Company.lead_score.desc(), Company.discovered_at.desc()).all()


def _format_dt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def _format_reasons(reasons_json: str | None) -> str:
    parts = []
    for item in safe_json_list(reasons_json):
        if isinstance(item, dict):
            label = item.get("label", "")
            pts = item.get("points", 0)
            sign = f"+{pts}" if isinstance(pts, (int, float)) and pts > 0 else f"{pts}"
            parts.append(f"{label} ({sign})" if pts else str(label))
    return "; ".join(parts)


def _format_list(raw_json: str | None) -> str:
    return ", ".join(safe_json_str_list(raw_json))


def _format_raw_sources(raw_json: str | None) -> str:
    parts = []
    for entry in safe_json_list(raw_json):
        if isinstance(entry, dict):
            ds = entry.get("dataset") or ""
            rid = entry.get("record_id") or ""
            parts.append(f"{ds}:{rid}" if rid else str(ds))
    return "; ".join(p for p in parts if p)


def _company_to_row(company: Company) -> list[object]:
    merged_raw = _format_list(company.merged_sources_json) or company.source
    return [
        company.external_id,
        SOURCE_LABELS.get(company.source, company.source),
        merged_raw,
        company.name,
        _format_list(company.alternate_names_json),
        company.category_name,
        company.primary_raw_category or "",
        _format_list(company.secondary_categories_json),
        company.phone or "",
        company.website or "",
        company.email or "",
        _format_list(company.socials_json),
        company.address or "",
        company.locality or "",
        WEBSITE_STATUS_LABELS.get(company.website_status, company.website_status),
        company.lead_score,
        _format_reasons(company.score_reasons_json),
        round(company.confidence, 2) if company.confidence is not None else "",
        company.operating_status or "",
        company.source_url or company.twogis_url or "",
        company.latitude if company.latitude is not None else "",
        company.longitude if company.longitude is not None else "",
        company.source_updated_at or company.dataset_version or "",
        _format_raw_sources(company.raw_sources_json),
        _format_dt(company.discovered_at),
    ]


def export_companies_csv(companies: list[Company]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(EXPORT_HEADERS)
    for company in companies:
        writer.writerow(_company_to_row(company))
    return buf.getvalue().encode("utf-8-sig")


def export_companies_json(companies: list[Company]) -> bytes:
    payload = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "count": len(companies),
        "attribution": ATTRIBUTION_TEXT,
        "items": [
            {
                "external_id": c.external_id,
                "source": c.source,
                "merged_sources": safe_json_str_list(c.merged_sources_json) or [c.source],
                "name": c.name,
                "alternate_names": safe_json_str_list(c.alternate_names_json),
                "category": c.category_name,
                "primary_raw_category": c.primary_raw_category,
                "secondary_categories": safe_json_str_list(c.secondary_categories_json),
                "phone": c.phone,
                "phones": safe_json_str_list(c.phones_json),
                "website": c.website,
                "websites": safe_json_str_list(c.websites_json),
                "email": c.email,
                "socials": safe_json_str_list(c.socials_json),
                "address": c.address,
                "locality": c.locality,
                "website_status": c.website_status,
                "lead_score": c.lead_score,
                "score_reasons": safe_json_list(c.score_reasons_json),
                "confidence": c.confidence,
                "operating_status": c.operating_status,
                "source_url": c.source_url,
                "latitude": c.latitude,
                "longitude": c.longitude,
                "source_updated_at": c.source_updated_at,
                "dataset_version": c.dataset_version,
                "raw_sources": safe_json_list(c.raw_sources_json),
                "discovered_at": _format_dt(c.discovered_at),
            }
            for c in companies
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def export_companies_xlsx(companies: list[Company]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Pavlodar Leads"

    # Monochrome dark header styling matching the desktop UI
    header_fill = PatternFill(start_color="18181B", end_color="18181B", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, color="18181B")

    ws.append(EXPORT_HEADERS)
    for col_idx in range(1, len(EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 24

    for row_idx, company in enumerate(companies, start=2):
        row = _company_to_row(company)
        ws.append(row)
        for col_idx in range(1, len(EXPORT_HEADERS) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = body_font
            cell.alignment = Alignment(vertical="top", wrap_text=(col_idx in {13, 17, 24}))

    ws.freeze_panes = "A2"
    if companies:
        last_col = get_column_letter(len(EXPORT_HEADERS))
        ws.auto_filter.ref = f"A1:{last_col}{len(companies) + 1}"

    ws_attr = wb.create_sheet(title="Лицензия и источники")
    ws_attr.append(["Атрибуция и лицензии открытых данных"])
    ws_attr.cell(row=1, column=1).font = Font(name="Calibri", size=12, bold=True)
    ws_attr.append([ATTRIBUTION_TEXT])
    ws_attr.append(["Дата выгрузки", datetime.now().strftime("%Y-%m-%d %H:%M")])
    ws_attr.append(["Количество записей", len(companies)])
    ws_attr.column_dimensions["A"].width = 95
    ws_attr.column_dimensions["B"].width = 24

    widths = [
        24, 16, 22, 30, 24, 22, 22, 24, 20, 28, 22, 24, 30, 16, 24, 12, 42, 12, 18, 34, 12, 12, 20, 28, 18
    ]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()
