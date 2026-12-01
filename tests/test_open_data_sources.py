import asyncio
import json
from pathlib import Path

import httpx
from shapely.geometry import box

from database.models import Category
from parsers.openstreetmap import OpenStreetMapClient
from parsers.overture import OvertureMapsClient
from services.boundary import BoundaryManager, build_custom_bbox_boundary
from services.category_mapper import build_category_profiles, match_category


def test_overture_stac_dynamic_release_extraction():
    assert OvertureMapsClient._extract_release_from_stac({"latest": "2026-11-18.0"}) == "2026-11-18.0"
    fallback = OvertureMapsClient._extract_release_from_stac(
        {
            "links": [
                {"rel": "child", "href": "./2026-09-10.0/catalog.json"},
                {"rel": "child", "href": "./2026-11-18.0/catalog.json"},
            ]
        }
    )
    assert fallback == "2026-11-18.0"


def test_overture_parse_v2_and_v1_schema_rows():
    client = OvertureMapsClient()
    v2_row = {
        "id": "08f123456789abcd",
        "lon": 76.9674,
        "lat": 52.2873,
        "primary_name": "Aroma Coffee",
        "names_json": json.dumps({"primary": "Aroma Coffee", "common": {"ru": "Кофейня Арома"}}),
        "primary_category": "coffee_shop",
        "basic_category": "coffee_shop",
        "taxonomy_json": json.dumps(
            {"primary": "coffee_shop", "hierarchy": ["food_and_drink", "coffee_shop"], "alternates": ["cafe"]}
        ),
        "addresses_json": json.dumps([{"freeform": "ул. Сатпаева, 45", "locality": "Павлодар"}]),
        "phones_json": json.dumps(["+77182554433"]),
        "websites_json": json.dumps(["aroma-pvl.kz"]),
        "socials_json": json.dumps(["https://instagram.com/aroma_pvl"]),
        "emails_json": json.dumps(["hello@aroma-pvl.kz"]),
        "sources_json": json.dumps([{"dataset": "meta", "record_id": "m-1"}]),
        "confidence": 0.91,
        "operating_status": "in_operation",
    }
    parsed = client._parse_row(v2_row)
    assert parsed is not None
    assert parsed.external_id == "08f123456789abcd"
    # Russian common name promoted when primary is ASCII
    assert parsed.name == "Кофейня Арома"
    assert "Aroma Coffee" in parsed.alternate_names
    assert parsed.primary_raw_category == "coffee_shop"
    assert parsed.locality == "Павлодар"
    assert parsed.website == "https://aroma-pvl.kz"
    assert parsed.email == "hello@aroma-pvl.kz"
    assert parsed.confidence == 0.91
    assert parsed.operating_status == "in_operation"
    assert parsed.raw_sources[0]["dataset"] == "meta"


def test_boundary_manager_rejects_oblast_and_selects_city(tmp_path: Path):
    # Huge oblast polygon (~120,000 km²) vs Pavlodar city polygon (~400 km²)
    oblast_geom = box(73.0, 50.0, 79.0, 54.0).__geo_interface__
    city_geom = box(76.86, 52.19, 77.20, 52.45).__geo_interface__

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "osm_type": "relation",
                            "osm_id": 111,
                            "addresstype": "state",
                            "category": "boundary",
                            "type": "administrative",
                            "display_name": "Павлодарская область",
                        },
                        "geometry": oblast_geom,
                    },
                    {
                        "type": "Feature",
                        "properties": {
                            "osm_type": "way",
                            "osm_id": 170089891,
                            "addresstype": "city",
                            "category": "place",
                            "type": "city",
                            "display_name": "Павлодар, Казахстан",
                        },
                        "geometry": city_geom,
                    },
                ],
            },
        )

    mgr = BoundaryManager(boundary_file=tmp_path / "pavlodar_boundary.geojson")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await mgr.fetch_and_cache(client=http)

    area = asyncio.run(_run())
    assert area.is_exact_admin_boundary is True
    assert area.osm_id == "170089891"
    assert area.contains_point(76.9674, 52.2873) is True  # Inside Pavlodar
    assert area.contains_point(75.32, 51.72) is False  # Ekibastuz — outside Pavlodar!
    assert (tmp_path / "pavlodar_boundary.geojson").exists()


def test_osm_overpass_strict_polygon_filter():
    boundary = build_custom_bbox_boundary((76.86, 52.19, 77.20, 52.45), city="Павлодар")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "osm3s": {"timestamp_osm_base": "2026-11-30T00:00:00Z"},
                "elements": [
                    {
                        "type": "node",
                        "id": 10001,
                        "lat": 52.2873,
                        "lon": 76.9674,
                        "tags": {
                            "name": "Стоматология Улыбка",
                            "amenity": "dentist",
                            "phone": "+7 7182 60 10 20",
                            "addr:street": "ул. Ломова",
                            "addr:housenumber": "15",
                        },
                    },
                    {
                        "type": "node",
                        "id": 10002,
                        "lat": 51.72,  # Outside Pavlodar!
                        "lon": 75.32,
                        "tags": {"name": "Чужая фирма", "amenity": "dentist"},
                    },
                ],
            },
        )

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = OpenStreetMapClient(request_delay_sec=1.0, http_client=http)
            return await client.fetch_places(boundary=boundary, target_categories=[])

    res = asyncio.run(_run())
    assert len(res.items) == 1
    assert res.items[0].name == "Стоматология Улыбка"
    assert res.items[0].external_id == "node/10001"
    assert res.items[0].source_url == "https://www.openstreetmap.org/node/10001"
    assert res.items[0].raw_sources[0]["license"] == "ODbL 1.0"


def test_category_mapper_specificity():
    from config.categories import DEFAULT_CATEGORIES

    cats = [
        Category(
            id=idx + 1,
            slug=c["slug"],
            name=c["name"],
            search_query=c["search_query"],
            overture_categories_json=json.dumps(c["overture_categories"]),
            osm_tags_json=json.dumps(c["osm_tags"]),
            keywords_json=json.dumps(c["keywords"]),
            is_default=True,
            is_active=True,
        )
        for idx, c in enumerate(DEFAULT_CATEGORIES)
    ]
    profiles = build_category_profiles(cats)

    m1 = match_category(profiles, name="Coffee Boom", primary_raw_category="coffee_shop", secondary_categories=["cafe"])
    assert m1 is not None and m1.slug == "coffee-shop"

    m2 = match_category(profiles, name="Barber King", osm_tags={"shop": "hairdresser", "male": "yes"})
    assert m2 is not None and m2.slug == "barbershop"

    m3 = match_category(profiles, name="Дента Люкс", osm_tags={"amenity": "dentist"})
    assert m3 is not None and m3.slug == "dentistry"

    m4 = match_category(profiles, name="Автомойка Кристалл", primary_raw_category="car_wash")
    assert m4 is not None and m4.slug == "car-wash"

    # Non-commercial public institutions must be excluded from commercial lead lists
    assert match_category(profiles, name="Павлодарский городской суд", primary_raw_category="courthouse") is None
    assert match_category(profiles, name="СОШ №15", primary_raw_category="public_school", secondary_categories=["education"]) is None
    assert match_category(profiles, name="Аптека", primary_raw_category="pharmacy") is None
    assert match_category(profiles, name="АЗС", osm_tags={"amenity": "fuel"}) is None


def test_overture_offline_fallback_uses_local_parquet_cache(tmp_path: Path):
    import duckdb

    boundary = build_custom_bbox_boundary((76.86, 52.19, 77.20, 52.45), city="Павлодар")
    from parsers.overture import _bbox_cache_key

    bkey = _bbox_cache_key(boundary.bbox)
    cache_file = tmp_path / f"overture_2026-11-18.0_{bkey}.parquet"
    con = duckdb.connect(":memory:")
    con.execute(
        f"""
        COPY (
            SELECT
                'ov-cached-1' AS id,
                76.9674::DOUBLE AS lon,
                52.2873::DOUBLE AS lat,
                'Кофейня Кэш' AS primary_name,
                '{{"primary":"Кофейня Кэш"}}' AS names_json,
                'coffee_shop' AS primary_category,
                '{{"primary":"coffee_shop"}}' AS taxonomy_json,
                'coffee_shop' AS basic_category,
                '[]' AS addresses_json,
                '["+77182550000"]' AS phones_json,
                '[]' AS websites_json,
                '[]' AS socials_json,
                '[]' AS emails_json,
                '[{{"dataset":"meta","update_time":"2026-11-01"}}]' AS sources_json,
                0.85::DOUBLE AS confidence,
                'in_operation' AS operating_status
        ) TO '{cache_file.as_posix()}' (FORMAT PARQUET)
        """
    )
    con.close()

    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("No internet connection")

    import parsers.overture as ov_mod

    orig_cache_dir = ov_mod._CACHE_DIR
    ov_mod._CACHE_DIR = tmp_path
    ov_mod._RELEASE_CACHE.clear()
    try:
        async def _run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(offline_handler)) as http:
                client = OvertureMapsClient(cache_dir=tmp_path, http_client=http)
                return await client.fetch_places(boundary=boundary, target_categories=[])

        res = asyncio.run(_run())
        assert res.dataset_version == "2026-11-18.0"
        assert len(res.items) == 1
        assert res.items[0].name == "Кофейня Кэш"
        assert res.items[0].source_updated_at == "2026-11-01"
        assert any("локальный кэш" in w for w in res.warnings)
    finally:
        ov_mod._CACHE_DIR = orig_cache_dir

