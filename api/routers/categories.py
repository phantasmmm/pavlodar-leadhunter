"""Dynamic business categories management router with Overture & OSM tag mappings."""

from __future__ import annotations

import json
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from api.schemas import CategoryCreateRequest, CategoryDTO, CategoryUpdateRequest
from database.connection import get_db
from database.models import Category, Company
from services.utils import safe_json_str_list as _load_list

router = APIRouter(prefix="/api/categories", tags=["categories"])

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify(name: str) -> str:
    lowered = name.lower().strip()
    translit = "".join(_TRANSLIT.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9]+", "-", translit).strip("-")
    return slug or f"cat-{uuid.uuid4().hex[:8]}"


def _to_dto(row: Category, count: int) -> CategoryDTO:
    return CategoryDTO(
        id=row.id,
        slug=row.slug,
        name=row.name,
        search_query=row.search_query,
        overture_categories=_load_list(row.overture_categories_json),
        osm_tags=_load_list(row.osm_tags_json),
        keywords=_load_list(row.keywords_json),
        is_default=row.is_default,
        is_active=row.is_active,
        company_count=count,
        created_at=row.created_at,
    )


@router.get("", response_model=list[CategoryDTO])
def list_categories(db: Session = Depends(get_db)) -> list[CategoryDTO]:
    counts = dict(
        db.query(Company.category_id, func.count(Company.id))
        .filter(Company.category_id.isnot(None))
        .group_by(Company.category_id)
        .all()
    )
    rows = db.query(Category).order_by(Category.is_default.desc(), Category.name.asc()).all()
    return [_to_dto(row, int(counts.get(row.id, 0))) for row in rows]


@router.post("", response_model=CategoryDTO, status_code=status.HTTP_201_CREATED)
def create_category(payload: CategoryCreateRequest, db: Session = Depends(get_db)) -> CategoryDTO:
    name = payload.name.strip()
    existing = db.query(Category).filter(func.lower(Category.name) == name.lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="Категория с таким названием уже существует.")

    base_slug = _slugify(name)
    slug = base_slug
    counter = 2
    while db.query(Category.id).filter(Category.slug == slug).first() is not None:
        slug = f"{base_slug}-{counter}"
        counter += 1

    keywords = [k.strip() for k in payload.keywords if k.strip()]
    if payload.search_query.strip() and payload.search_query.strip().lower() not in [k.lower() for k in keywords]:
        keywords.append(payload.search_query.strip().lower())

    cat = Category(
        slug=slug,
        name=name,
        search_query=payload.search_query.strip(),
        overture_categories_json=json.dumps(
            [c.strip().lower() for c in payload.overture_categories if c.strip()],
            ensure_ascii=False,
        ),
        osm_tags_json=json.dumps(
            [t.strip() for t in payload.osm_tags if t.strip()],
            ensure_ascii=False,
        ),
        keywords_json=json.dumps(keywords, ensure_ascii=False),
        is_default=False,
        is_active=payload.is_active,
    )
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return _to_dto(cat, 0)


@router.patch("/{category_id}", response_model=CategoryDTO)
def update_category(
    category_id: int,
    payload: CategoryUpdateRequest,
    db: Session = Depends(get_db),
) -> CategoryDTO:
    cat = db.query(Category).filter(Category.id == category_id).first()
    if cat is None:
        raise HTTPException(status_code=404, detail="Категория не найдена.")

    if payload.name is not None:
        new_name = payload.name.strip()
        dup = (
            db.query(Category)
            .filter(func.lower(Category.name) == new_name.lower(), Category.id != category_id)
            .first()
        )
        if dup:
            raise HTTPException(status_code=400, detail="Категория с таким названием уже существует.")
        cat.name = new_name

    if payload.search_query is not None:
        cat.search_query = payload.search_query.strip()
    if payload.overture_categories is not None:
        cat.overture_categories_json = json.dumps(
            [c.strip().lower() for c in payload.overture_categories if c.strip()],
            ensure_ascii=False,
        )
    if payload.osm_tags is not None:
        cat.osm_tags_json = json.dumps(
            [t.strip() for t in payload.osm_tags if t.strip()],
            ensure_ascii=False,
        )
    if payload.keywords is not None:
        cat.keywords_json = json.dumps(
            [k.strip() for k in payload.keywords if k.strip()],
            ensure_ascii=False,
        )
    if payload.is_active is not None:
        cat.is_active = payload.is_active

    db.commit()
    db.refresh(cat)
    count = db.query(func.count(Company.id)).filter(Company.category_id == cat.id).scalar() or 0
    return _to_dto(cat, int(count))


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(category_id: int, db: Session = Depends(get_db)) -> None:
    cat = db.query(Category).filter(Category.id == category_id).first()
    if cat is None:
        raise HTTPException(status_code=404, detail="Категория не найдена.")
    db.delete(cat)
    db.commit()
