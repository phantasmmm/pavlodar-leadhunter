"""Application configuration loaded from .env with live update support.

Uses free public open-data sources (Overture Maps Places & OpenStreetMap)
requiring zero paid API keys.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, set_key
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
ENV_FILE = BASE_DIR / ".env"
BOUNDARY_FILE = DATA_DIR / "pavlodar_boundary.geojson"
FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"


def _ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)


def _read_env_map() -> dict[str, str]:
    merged: dict[str, str] = {}
    if ENV_FILE.exists():
        raw = dotenv_values(ENV_FILE)
        for key, value in raw.items():
            if value is not None:
                merged[key] = value
    known_keys = [
        "CITY_NAME",
        "COUNTRY_NAME",
        "OVERTURE_STAC_URL",
        "OVERTURE_CLOUD_PROVIDER",
        "OVERTURE_MIN_CONFIDENCE",
        "OVERTURE_INCLUDE_CLOSED",
        "OVERTURE_TIMEOUT_SEC",
        "OVERPASS_URL",
        "OVERPASS_TIMEOUT_SEC",
        "OVERPASS_REQUEST_DELAY_SEC",
        "NOMINATIM_URL",
        "OSM_LOCAL_FILE",
        "CUSTOM_BBOX",
        "USE_CUSTOM_BBOX",
        "ANALYZER_TIMEOUT_SEC",
        "ANALYZER_USE_LIGHTHOUSE",
        "ANALYZER_LIGHTHOUSE_TIMEOUT_SEC",
        "ANALYZER_AUTO_ANALYZE_ON_SEARCH",
        "APP_HOST",
        "APP_PORT",
        "APP_OPEN_BROWSER",
        "LOG_LEVEL",
        "DATABASE_URL",
    ]
    for key in list(merged.keys()) + known_keys:
        env_val = os.environ.get(key)
        if env_val is not None and key not in merged:
            merged[key] = env_val
    return merged


def _as_bool(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: Any, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _as_float(value: Any, default: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def parse_bbox_string(raw: str | None) -> tuple[float, float, float, float] | None:
    """Parse 'min_lon,min_lat,max_lon,max_lat' into validated 4-tuple or None."""
    if not raw or not raw.strip():
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        return None
    try:
        min_lon, min_lat, max_lon, max_lat = (float(p) for p in parts)
    except ValueError:
        return None
    if not (-180 <= min_lon < max_lon <= 180 and -90 <= min_lat < max_lat <= 90):
        return None
    return (min_lon, min_lat, max_lon, max_lat)


class Settings(BaseModel):
    """Runtime settings for Pavlodar LeadHunter."""

    city_name: str = Field(default="Павлодар")
    country_name: str = Field(default="Kazakhstan")

    overture_stac_url: str = Field(default="https://stac.overturemaps.org/catalog.json")
    overture_cloud_provider: str = Field(default="s3")  # s3 | azure
    overture_min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    overture_include_closed: bool = Field(default=False)
    overture_timeout_sec: int = Field(default=90, ge=15, le=300)

    overpass_url: str = Field(default="https://overpass-api.de/api/interpreter")
    overpass_timeout_sec: int = Field(default=45, ge=10, le=180)
    overpass_request_delay_sec: float = Field(default=2.0, ge=1.0, le=15.0)
    nominatim_url: str = Field(default="https://nominatim.openstreetmap.org/search")
    osm_local_file: str = Field(default="")

    custom_bbox: str = Field(default="")
    use_custom_bbox: bool = Field(default=False)

    analyzer_timeout_sec: int = Field(default=12, ge=3, le=60)
    analyzer_use_lighthouse: bool = Field(default=True)
    analyzer_lighthouse_timeout_sec: int = Field(default=45, ge=15, le=120)
    analyzer_auto_analyze_on_search: bool = Field(default=False)

    app_host: str = Field(default="127.0.0.1")
    app_port: int = Field(default=8000, ge=1024, le=65535)
    app_open_browser: bool = Field(default=True)
    log_level: str = Field(default="INFO")
    database_url: str = Field(default="")

    def parsed_custom_bbox(self) -> tuple[float, float, float, float] | None:
        return parse_bbox_string(self.custom_bbox)


def get_settings() -> Settings:
    """Load current settings from .env and process environment."""
    _ensure_directories()
    env_map = _read_env_map()
    default_db = f"sqlite:///{(DATA_DIR / 'leadhunter.db').as_posix()}"

    provider = env_map.get("OVERTURE_CLOUD_PROVIDER", "s3").strip().lower()
    if provider not in {"s3", "azure"}:
        provider = "s3"

    return Settings(
        city_name=env_map.get("CITY_NAME", "Павлодар").strip() or "Павлодар",
        country_name=env_map.get("COUNTRY_NAME", "Kazakhstan").strip() or "Kazakhstan",
        overture_stac_url=(
            env_map.get("OVERTURE_STAC_URL", "https://stac.overturemaps.org/catalog.json").strip()
            or "https://stac.overturemaps.org/catalog.json"
        ),
        overture_cloud_provider=provider,
        overture_min_confidence=_as_float(env_map.get("OVERTURE_MIN_CONFIDENCE"), 0.0, 0.0, 1.0),
        overture_include_closed=_as_bool(env_map.get("OVERTURE_INCLUDE_CLOSED"), False),
        overture_timeout_sec=_as_int(env_map.get("OVERTURE_TIMEOUT_SEC"), 90, 15, 300),
        overpass_url=(
            env_map.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter").strip()
            or "https://overpass-api.de/api/interpreter"
        ),
        overpass_timeout_sec=_as_int(env_map.get("OVERPASS_TIMEOUT_SEC"), 45, 10, 180),
        overpass_request_delay_sec=_as_float(env_map.get("OVERPASS_REQUEST_DELAY_SEC"), 2.0, 1.0, 15.0),
        nominatim_url=(
            env_map.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search").strip()
            or "https://nominatim.openstreetmap.org/search"
        ),
        osm_local_file=env_map.get("OSM_LOCAL_FILE", "").strip(),
        custom_bbox=env_map.get("CUSTOM_BBOX", "").strip(),
        use_custom_bbox=_as_bool(env_map.get("USE_CUSTOM_BBOX"), False),
        analyzer_timeout_sec=_as_int(env_map.get("ANALYZER_TIMEOUT_SEC"), 12, 3, 60),
        analyzer_use_lighthouse=_as_bool(env_map.get("ANALYZER_USE_LIGHTHOUSE"), True),
        analyzer_lighthouse_timeout_sec=_as_int(env_map.get("ANALYZER_LIGHTHOUSE_TIMEOUT_SEC"), 45, 15, 120),
        analyzer_auto_analyze_on_search=_as_bool(env_map.get("ANALYZER_AUTO_ANALYZE_ON_SEARCH"), False),
        app_host=env_map.get("APP_HOST", "127.0.0.1").strip() or "127.0.0.1",
        app_port=_as_int(env_map.get("APP_PORT"), 8000, 1024, 65535),
        app_open_browser=_as_bool(env_map.get("APP_OPEN_BROWSER"), True),
        log_level=(env_map.get("LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        database_url=env_map.get("DATABASE_URL", "").strip() or default_db,
    )


def update_env_values(updates: dict[str, Any]) -> Settings:
    """Persist setting updates cleanly into .env and return refreshed Settings."""
    _ensure_directories()
    if not ENV_FILE.exists():
        example = BASE_DIR / ".env.example"
        if example.exists():
            ENV_FILE.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            ENV_FILE.write_text("", encoding="utf-8")

    for env_key, raw_value in updates.items():
        if raw_value is None:
            continue
        if isinstance(raw_value, bool):
            serialized = "true" if raw_value else "false"
        else:
            serialized = str(raw_value).strip()
        set_key(str(ENV_FILE), env_key, serialized, quote_mode="never")
        os.environ[env_key] = serialized

    return get_settings()
