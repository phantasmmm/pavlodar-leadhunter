"""CSV, XLSX, and JSON export endpoints (supports filters and selected row IDs)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from database.connection import get_db
from exports.exporter import (
    ExportScope,
    export_companies_csv,
    export_companies_json,
    export_companies_xlsx,
    query_companies_for_export,
)

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("")
def export_leads(
    format: Literal["csv", "xlsx", "json"] = Query(default="xlsx"),
    scope: ExportScope = Query(default="all"),
    category_id: int | None = Query(default=None),
    ids: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    parsed_ids: list[int] | None = None
    if ids and ids.strip():
        try:
            parsed_ids = [int(x.strip()) for x in ids.split(",") if x.strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный список ID для экспорта.") from exc

    try:
        companies = query_companies_for_export(
            db,
            scope=scope,
            category_id=category_id,
            ids=parsed_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    label = "selected" if parsed_ids else scope
    filename_base = f"pavlodar_parsed_{label}_{stamp}"

    if format == "csv":
        payload = export_companies_csv(companies)
        return Response(
            content=payload,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename_base}.csv"',
                "X-Export-Count": str(len(companies)),
            },
        )

    if format == "json":
        payload = export_companies_json(companies)
        return Response(
            content=payload,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename_base}.json"',
                "X-Export-Count": str(len(companies)),
            },
        )

    payload = export_companies_xlsx(companies)
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename_base}.xlsx"',
            "X-Export-Count": str(len(companies)),
        },
    )
