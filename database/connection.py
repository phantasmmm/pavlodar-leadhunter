"""SQLite / SQLAlchemy database connection, schema migrations, and category seeding."""

from __future__ import annotations

import json
import logging
from collections.abc import Generator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from config.categories import DEFAULT_CATEGORIES
from config.settings import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative class for all ORM models."""


def _create_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    connect_args: dict[str, object] = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}

    eng = create_engine(url, connect_args=connect_args, future=True)

    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.close()

    return eng


engine: Engine = _create_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate_existing_sqlite_columns(target_engine: Engine) -> None:
    """Safely add any new columns to an existing SQLite database without losing data."""
    inspector = inspect(target_engine)
    existing_tables = set(inspector.get_table_names())

    migrations: dict[str, list[tuple[str, str]]] = {
        "categories": [
            ("overture_categories_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("osm_tags_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("keywords_json", "TEXT NOT NULL DEFAULT '[]'"),
        ],
        "companies": [
            ("merged_sources_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("alternate_names_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("primary_raw_category", "VARCHAR(200)"),
            ("secondary_categories_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("locality", "VARCHAR(160)"),
            ("source_url", "VARCHAR(500)"),
            ("confidence", "FLOAT"),
            ("operating_status", "VARCHAR(64)"),
            ("dataset_version", "VARCHAR(64)"),
            ("source_updated_at", "VARCHAR(64)"),
            ("raw_sources_json", "TEXT NOT NULL DEFAULT '[]'"),
        ],
        "search_sessions": [
            ("sources_json", "TEXT NOT NULL DEFAULT '[\"overture\", \"openstreetmap\"]'"),
            ("dataset_version", "VARCHAR(64)"),
            ("boundary_mode", "VARCHAR(32) NOT NULL DEFAULT 'admin_polygon'"),
            ("merged_count", "INTEGER NOT NULL DEFAULT 0"),
            ("error_count", "INTEGER NOT NULL DEFAULT 0"),
        ],
    }

    with target_engine.begin() as conn:
        for table_name, columns in migrations.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, col_ddl in columns:
                if col_name not in existing_cols:
                    logger.info("Migrating table %s: adding column %s", table_name, col_name)
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))


# Legacy v1 combined category slugs replaced by granular 19 categories
_LEGACY_REPLACED_SLUGS = {
    "cafes-restaurants",
    "coffee-shops",
    "beauty-barbershops",
    "dental-medical",
    "clothing-stores",
    "flower-shops",
    "fitness-clubs",
    "hotels",
    "construction-companies",
    "furniture-workshops",
    "education-centers",
}


def seed_default_categories(db: Session) -> None:
    """Seed all 19 default Pavlodar categories and upgrade legacy v1 defaults cleanly."""
    from database.models import Category, Company

    # Clean up unused legacy default slugs that have 0 companies attached
    legacy_rows = (
        db.query(Category)
        .filter(Category.is_default.is_(True), Category.slug.in_(_LEGACY_REPLACED_SLUGS))
        .all()
    )
    for old_cat in legacy_rows:
        attached = db.query(Company.id).filter(Company.category_id == old_cat.id).first()
        if attached is None:
            db.delete(old_cat)
    db.flush()

    existing_by_slug = {c.slug: c for c in db.query(Category).all()}
    existing_by_name = {c.name.lower(): c for c in existing_by_slug.values()}

    for item in DEFAULT_CATEGORIES:
        overture_json = json.dumps(item["overture_categories"], ensure_ascii=False)
        osm_json = json.dumps(item["osm_tags"], ensure_ascii=False)
        kw_json = json.dumps(item["keywords"], ensure_ascii=False)

        cat = existing_by_slug.get(item["slug"]) or existing_by_name.get(item["name"].lower())
        if cat is None:
            db.add(
                Category(
                    slug=item["slug"],
                    name=item["name"],
                    search_query=item["search_query"],
                    overture_categories_json=overture_json,
                    osm_tags_json=osm_json,
                    keywords_json=kw_json,
                    is_default=True,
                    is_active=True,
                )
            )
        else:
            cat.slug = item["slug"]
            cat.is_default = True
            cat.overture_categories_json = overture_json
            cat.osm_tags_json = osm_json
            cat.keywords_json = kw_json
            if not cat.search_query:
                cat.search_query = item["search_query"]

    db.commit()


def init_db(target_engine: Engine | None = None) -> None:
    """Create all tables, migrate existing columns safely, and seed 19 default categories."""
    import database.models  # noqa: F401

    active_engine = target_engine or engine
    Base.metadata.create_all(bind=active_engine)
    _migrate_existing_sqlite_columns(active_engine)

    session_factory = sessionmaker(bind=active_engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        seed_default_categories(db)
