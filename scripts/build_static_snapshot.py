"""Build a real static JSON snapshot of Pavlodar Overture Maps Places for GitHub Pages.

Runs during GitHub Actions deploy (and weekly cron) using the exact same
BoundaryManager, OvertureMapsClient (DuckDB + STAC latest release),
CategoryMapper, and LeadScorer as the local backend — zero fake data.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from config.categories import DEFAULT_CATEGORIES
from config.settings import get_settings
from database.models import WEBSITE_STATUS_LABELS, Category
from parsers.overture import OvertureMapsClient
from services.boundary import boundary_manager
from services.category_mapper import (
    EXCLUDED_NON_BUSINESS_CATEGORIES,
    build_category_profiles,
    match_category,
)
from services.lead_scorer import calculate_lead_score


def _build_default_category_models() -> list[Category]:
    return [
        Category(
            id=idx + 1,
            slug=c["slug"],
            name=c["name"],
            search_query=c["search_query"],
            overture_categories_json=json.dumps(c["overture_categories"], ensure_ascii=False),
            osm_tags_json=json.dumps(c["osm_tags"], ensure_ascii=False),
            keywords_json=json.dumps(c["keywords"], ensure_ascii=False),
            is_default=True,
            is_active=True,
        )
        for idx, c in enumerate(DEFAULT_CATEGORIES)
    ]


async def build_snapshot(output_path: Path) -> None:
    settings = get_settings()
    boundary = await boundary_manager.get_active_boundary(settings=settings, allow_fetch=True)
    cat_models = _build_default_category_models()
    profiles = build_category_profiles(cat_models)

    client = OvertureMapsClient(
        stac_url=settings.overture_stac_url,
        cloud_provider=settings.overture_cloud_provider,
        min_confidence=settings.overture_min_confidence,
        include_closed=settings.overture_include_closed,
    )
    try:
        fetch_res = await client.fetch_places(boundary=boundary, target_categories=profiles)
    finally:
        await client.close()

    now_iso = datetime.now(timezone.utc).isoformat()
    records = []
    cat_counts: dict[int, int] = {}

    for item in fetch_res.items:
        raw_cat = (item.primary_raw_category or "").lower()
        if raw_cat in EXCLUDED_NON_BUSINESS_CATEGORIES:
            continue

        matched = match_category(
            profiles,
            name=item.name,
            alternate_names=item.alternate_names,
            primary_raw_category=item.primary_raw_category,
            basic_category=item.basic_category,
            secondary_categories=item.secondary_categories,
        )

        score_res = calculate_lead_score(
            website=item.website,
            contacts_available=True,
            phone=item.phone,
            socials=item.socials,
            confidence=item.confidence,
            operating_status=item.operating_status,
            analysis=None,
        )
        if matched is not None:
            cat_counts[matched.id] = cat_counts.get(matched.id, 0) + 1

        records.append(
            {
                "id": len(records) + 1,
                "external_id": item.external_id,
                "source": "overture",
                "source_label": "Overture Maps",
                "merged_sources": ["overture"],
                "name": item.name,
                "alternate_names": item.alternate_names,
                "category_id": matched.id if matched is not None else None,
                "category_name": matched.name if matched is not None else "Прочее",
                "primary_raw_category": item.primary_raw_category,
                "secondary_categories": item.secondary_categories,
                "address": item.address,
                "locality": item.locality,
                "phone": item.phone,
                "phones": item.phones,
                "website": item.website,
                "websites": item.websites,
                "socials": item.socials,
                "email": item.email,
                "source_url": item.source_url,
                "latitude": item.latitude,
                "longitude": item.longitude,
                "confidence": item.confidence,
                "operating_status": item.operating_status,
                "dataset_version": fetch_res.dataset_version,
                "source_updated_at": item.source_updated_at,
                "raw_sources": item.raw_sources,
                "website_status": score_res.website_status,
                "website_status_label": WEBSITE_STATUS_LABELS.get(
                    score_res.website_status, score_res.website_status
                ),
                "lead_score": score_res.score,
                "lead_priority": score_res.priority,
                "score_reasons": [
                    {
                        "code": r.code,
                        "label": r.label,
                        "points": r.points,
                        "detail": r.detail,
                    }
                    for r in score_res.reasons
                ],
                "discovered_at": now_iso,
                "updated_at": now_iso,
                "last_analyzed_at": None,
                "latest_analysis": None,
            }
        )

    categories_payload = [
        {
            "id": idx + 1,
            "slug": c["slug"],
            "name": c["name"],
            "search_query": c["search_query"],
            "overture_categories": c["overture_categories"],
            "osm_tags": c["osm_tags"],
            "keywords": c["keywords"],
            "is_default": True,
            "is_active": True,
            "company_count": cat_counts.get(idx + 1, 0),
        }
        for idx, c in enumerate(DEFAULT_CATEGORIES)
    ]

    snapshot = {
        "generated_at": now_iso,
        "dataset_version": fetch_res.dataset_version,
        "city": settings.city_name,
        "boundary": boundary.to_status_dict(),
        "categories": categories_payload,
        "items": records,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    print(
        f"Built static Overture snapshot: {output_path} | release={fetch_res.dataset_version} "
        f"| records={len(records)} | size={output_path.stat().st_size // 1024} KB"
    )


if __name__ == "__main__":
    out = ROOT_DIR / "frontend" / "public" / "snapshot.json"
    asyncio.run(build_snapshot(out))
