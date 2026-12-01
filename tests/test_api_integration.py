import asyncio
import io
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.app import create_app
from database.connection import get_db, init_db
from database.models import Category, Company
from parsers.base import BaseOpenDataSource, ParsedCompany, SourceFetchResult
from services.boundary import build_custom_bbox_boundary
from services.search_manager import SearchManager


class FakeOpenDataSource(BaseOpenDataSource):
    def __init__(self, source_name: str, items: list[ParsedCompany], version: str) -> None:
        self.source_name = source_name
        self._items = items
        self._version = version

    async def fetch_places(
        self, *, boundary, target_categories, custom_query=None, max_results=500, force_refresh=False
    ):
        return SourceFetchResult(
            source=self.source_name,
            items=self._items,
            total_scanned=len(self._items),
            dataset_version=self._version,
            warnings=[],
        )


def test_end_to_end_overture_osm_merge_crm_and_exports(tmp_path: Path):
    db_file = tmp_path / "test_leadhunter.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    init_db(test_engine)

    # Verify all 19 default categories seeded
    with TestSessionLocal() as db:
        cats = db.query(Category).all()
        assert len(cats) == 19
        coffee_cat_id = next(c.id for c in cats if c.slug == "coffee-shop")

    boundary = build_custom_bbox_boundary((76.86, 52.19, 77.20, 52.45), city="Павлодар")

    # Overture returns 2 coffee shops (one without phone), OSM returns the same 1st shop WITH phone + 1 unique shop
    overture_items = [
        ParsedCompany(
            external_id="ov-001",
            source="overture",
            name="Кофейня Иртыш",
            alternate_names=["Irtysh Coffee"],
            primary_raw_category="coffee_shop",
            basic_category="coffee_shop",
            address="ул. Сатпаева, 10",
            locality="Павлодар",
            phone=None,
            website=None,
            socials=["https://instagram.com/irtysh_coffee"],
            latitude=52.2873,
            longitude=76.9674,
            confidence=0.88,
            operating_status="in_operation",
            raw_sources=[{"dataset": "meta", "record_id": "m-10"}],
        ),
        ParsedCompany(
            external_id="ov-002",
            source="overture",
            name="Кофейня Север",
            primary_raw_category="coffee_shop",
            address="ул. Ломова, 25",
            locality="Павлодар",
            phone="+7 7182 50 00 02",
            phones=["+7 7182 50 00 02"],
            website="https://sever-coffee.kz",
            websites=["https://sever-coffee.kz"],
            latitude=52.2750,
            longitude=76.9500,
            confidence=0.82,
            operating_status="in_operation",
            raw_sources=[{"dataset": "meta", "record_id": "m-20"}],
        ),
    ]
    osm_items = [
        # Duplicate of ov-001 within 15m -> must MERGE and enrich phone!
        ParsedCompany(
            external_id="node/99001",
            source="openstreetmap",
            name="Кофейня Иртыш",
            primary_raw_category="amenity=cafe",
            osm_tags={"amenity": "cafe", "cuisine": "coffee_shop"},
            address="ул. Сатпаева, 10",
            locality="Павлодар",
            phone="+7 (7182) 55-11-22",
            phones=["+7 (7182) 55-11-22"],
            source_url="https://www.openstreetmap.org/node/99001",
            latitude=52.28735,
            longitude=76.96745,
            raw_sources=[{"dataset": "OpenStreetMap", "record_id": "node/99001", "license": "ODbL 1.0"}],
        ),
        # Brand new unique OSM shop
        ParsedCompany(
            external_id="node/99002",
            source="openstreetmap",
            name="Кофе Точка",
            primary_raw_category="amenity=cafe",
            osm_tags={"amenity": "cafe", "cuisine": "coffee_shop"},
            address="ул. Абая, 100",
            phone="+7 701 333 44 55",
            phones=["+7 701 333 44 55"],
            source_url="https://www.openstreetmap.org/node/99002",
            latitude=52.2950,
            longitude=76.9800,
            raw_sources=[{"dataset": "OpenStreetMap", "record_id": "node/99002", "license": "ODbL 1.0"}],
        ),
    ]

    def factory(src: str):
        if src == "overture":
            return FakeOpenDataSource("overture", overture_items, "2026-11-18.0")
        return FakeOpenDataSource("openstreetmap", osm_items, "2026-11-30T00:00:00Z")

    manager = SearchManager(session_factory=TestSessionLocal)

    async def _run():
        sess = await manager.start_search(
            category_id=coffee_cat_id,
            sources=["overture", "openstreetmap"],
            max_results=100,
            auto_analyze=False,
            source_factory=factory,
            boundary_override=boundary,
        )
        await manager._tasks[sess.id]
        return sess.id

    sess_id = asyncio.run(_run())

    app = create_app()

    def override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    s_data = client.get(f"/api/search/sessions/{sess_id}").json()
    assert s_data["status"] == "completed"
    assert s_data["created_count"] == 3
    assert s_data["merged_count"] == 1
    assert "2026-11-18.0" in (s_data["dataset_version"] or "")

    # Check merged company got enriched with OSM phone & merged_sources
    companies = client.get("/api/companies?no_website_only=true&sort_by=lead_score&sort_dir=desc").json()
    assert companies["total"] == 2
    irtysh = next(c for c in companies["items"] if c["name"] == "Кофейня Иртыш")
    assert irtysh["phone"] == "+7 (7182) 55-11-22"
    assert set(irtysh["merged_sources"]) == {"overture", "openstreetmap"}
    assert irtysh["lead_score"] == 100

    # Update CRM & notes, verify detail card
    patched = client.patch(
        f"/api/companies/{irtysh['id']}",
        json={"crm_status": "ready", "notes": "Связаться с владельцем"},
    )
    assert patched.status_code == 200
    assert patched.json()["crm_status"] == "ready"

    detail = client.get(f"/api/companies/{irtysh['id']}").json()
    assert len(detail["raw_sources"]) == 2
    assert detail["confidence"] == 0.88

    # XLSX export includes ODbL attribution sheet
    xlsx_resp = client.get("/api/export?format=xlsx&scope=all")
    assert xlsx_resp.status_code == 200
    wb = load_workbook(io.BytesIO(xlsx_resp.content))
    assert "Лицензия и источники" in wb.sheetnames
    assert wb["Pavlodar Leads"].max_row == 4  # header + 3 companies

    # CSV export
    csv_resp = client.get("/api/export?format=csv&scope=no_website")
    assert csv_resp.status_code == 200
    assert "Кофейня Иртыш" in csv_resp.content.decode("utf-8-sig")

    # Selected rows JSON export
    json_resp = client.get(f"/api/export?format=json&ids={irtysh['id']}")
    assert json_resp.status_code == 200
    exported_json = json_resp.json()
    assert exported_json["count"] == 1
    assert exported_json["items"][0]["name"] == "Кофейня Иртыш"

    # Explicit deduplication endpoint
    dedup_resp = client.post("/api/companies/deduplicate")
    assert dedup_resp.status_code == 200
    assert dedup_resp.json()["removed"] == 0
    assert dedup_resp.json()["remaining"] == 3
