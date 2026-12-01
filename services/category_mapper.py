"""Extensible category mapping engine between Overture Maps taxonomy, OSM tags, and app categories."""

from __future__ import annotations

from dataclasses import dataclass, field

from database.models import Category
from services.utils import safe_json_str_list

# More specific categories win ties against broader siblings
_SPECIFICITY_BONUS: dict[str, int] = {
    "coffee-shop": 8,
    "barbershop": 8,
    "dentistry": 8,
    "car-wash": 8,
    "fast-food": 6,
    "sto": 5,
    "flower-shop": 5,
    "furniture-workshop": 4,
    "local-services": -5,
}

# Non-commercial / public institutions excluded from commercial web-dev lead matching
EXCLUDED_NON_BUSINESS_CATEGORIES: frozenset[str] = frozenset(
    {
        "courthouse",
        "government_building",
        "public_service_and_government",
        "police_station",
        "fire_department",
        "post_office",
        "public_school",
        "elementary_school",
        "middle_school",
        "high_school",
        "college_university",
        "university",
        "library",
        "church",
        "mosque",
        "cathedral",
        "synagogue",
        "cemetery",
        "park",
        "playground",
        "monument",
        "memorial",
        "atm",
        "bank",
        "parking",
        "bus_station",
        "bus_stop",
        "train_station",
        "gas_station",
        "fuel",
        "pharmacy",
    }
)


@dataclass(slots=True)
class CategoryProfile:
    id: int
    slug: str
    name: str
    search_query: str
    overture_categories: set[str] = field(default_factory=set)
    osm_tags: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)


def build_category_profiles(categories: list[Category]) -> list[CategoryProfile]:
    profiles: list[CategoryProfile] = []
    for cat in categories:
        if not cat.is_active:
            continue
        ov = {x.lower() for x in safe_json_str_list(cat.overture_categories_json)}
        osm = safe_json_str_list(cat.osm_tags_json)
        kws = [x.lower() for x in safe_json_str_list(cat.keywords_json)]
        if cat.search_query:
            q_low = cat.search_query.strip().lower()
            if q_low and q_low not in kws:
                kws.append(q_low)
        profiles.append(
            CategoryProfile(
                id=cat.id,
                slug=cat.slug,
                name=cat.name,
                search_query=cat.search_query,
                overture_categories=ov,
                osm_tags=osm,
                keywords=kws,
            )
        )
    return profiles


def _osm_selector_matches(selector: str, tags: dict[str, str]) -> bool:
    """Evaluate single or compound OSM selector like 'amenity=cafe|cuisine=coffee_shop'."""
    parts = [p.strip() for p in selector.split("|") if p.strip()]
    if not parts:
        return False
    for part in parts:
        if "=" not in part:
            if part not in tags:
                return False
            continue
        key, expected = part.split("=", 1)
        key = key.strip()
        expected = expected.strip().lower()
        actual = str(tags.get(key) or "").strip().lower()
        if not actual:
            return False
        values = {v.strip() for v in actual.split(";")}
        if expected != "*" and expected not in values and expected not in actual:
            return False
    return True


def match_category(
    profiles: list[CategoryProfile],
    *,
    name: str,
    alternate_names: list[str] | None = None,
    primary_raw_category: str | None = None,
    basic_category: str | None = None,
    secondary_categories: list[str] | None = None,
    osm_tags: dict[str, str] | None = None,
) -> CategoryProfile | None:
    """Return the best matching commercial CategoryProfile for an Overture or OSM record."""
    if not profiles:
        return None

    primary = (primary_raw_category or "").strip().lower()
    basic = (basic_category or "").strip().lower()

    # Reject obvious non-commercial public institutions right away
    if primary in EXCLUDED_NON_BUSINESS_CATEGORIES or basic in EXCLUDED_NON_BUSINESS_CATEGORIES:
        return None

    secondary = {s.strip().lower() for s in (secondary_categories or []) if s and s.strip()}
    tags = {k.strip().lower(): str(v).strip() for k, v in (osm_tags or {}).items() if v is not None}

    if tags.get("amenity", "").lower() in {"courthouse", "police", "post_office", "school", "university", "bank", "atm", "fuel", "pharmacy", "place_of_worship", "parking"}:
        return None

    text_blob = " ".join(
        [name or ""] + list(alternate_names or []) + [tags.get("description", ""), tags.get("cuisine", "")]
    ).lower()

    best_profile: CategoryProfile | None = None
    best_score = 0

    for profile in profiles:
        score = 0

        # 1. Exact Overture primary / basic_category match
        if primary and primary in profile.overture_categories:
            score += 100
        elif basic and basic in profile.overture_categories:
            score += 85

        # 2. Overture alternate categories match
        if secondary:
            overlap = secondary & profile.overture_categories
            if overlap:
                score += 60 + min(15, 5 * len(overlap))

        # 3. Partial Overture category suffix match (e.g. 'russian_restaurant' -> 'restaurant')
        if score == 0 and (primary or basic):
            for candidate in (primary, basic):
                if not candidate:
                    continue
                for ov_cat in profile.overture_categories:
                    if len(ov_cat) >= 5 and (candidate.endswith(f"_{ov_cat}") or ov_cat in candidate):
                        score = max(score, 45)
                        break

        # 4. OpenStreetMap tags match
        if tags:
            for selector in profile.osm_tags:
                if _osm_selector_matches(selector, tags):
                    score = max(score, 110 if "|" in selector else 90)

        # 5. Keyword match in name / alternate names
        kw_hits = [kw for kw in profile.keywords if len(kw) >= 3 and kw in text_blob]
        if kw_hits:
            score += 35 if score > 0 else 40

        if score > 0:
            score += _SPECIFICITY_BONUS.get(profile.slug, 0)
            if score > best_score:
                best_score = score
                best_profile = profile

    return best_profile


def build_overpass_tag_clauses(profiles: list[CategoryProfile]) -> list[str]:
    """Generate unique Overpass selector clauses like '["amenity"="cafe"]' for selected categories."""
    seen: set[str] = set()
    clauses: list[str] = []
    for profile in profiles:
        for selector in profile.osm_tags:
            base_part = selector.split("|", 1)[0].strip()
            if "=" not in base_part:
                continue
            k, v = (x.strip() for x in base_part.split("=", 1))
            if not k or not v:
                continue
            clause = f'["{k}"="{v}"]' if v != "*" else f'["{k}"]'
            if clause not in seen:
                seen.add(clause)
                clauses.append(clause)
    return clauses
