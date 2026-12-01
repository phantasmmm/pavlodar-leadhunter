"""Pluggable registry of free open-data sources (Overture Maps + OpenStreetMap)."""

from __future__ import annotations

from config.settings import Settings, get_settings
from parsers.base import BaseOpenDataSource
from parsers.openstreetmap import OpenStreetMapClient
from parsers.overture import OvertureMapsClient


def list_data_sources() -> list[dict[str, str]]:
    return [
        {
            "id": "overture",
            "name": "Overture Maps Places (основной)",
            "description": "Публичные GeoParquet-данные (AWS S3 / Azure) через DuckDB. API-ключ не требуется.",
            "docs_url": "https://docs.overturemaps.org/guides/places/",
            "license": "CDLA Permissive 2.0 / ODbL (Overture Maps Foundation)",
        },
        {
            "id": "openstreetmap",
            "name": "OpenStreetMap (дополнительный)",
            "description": "Публичный Overpass API или локальный .osm.pbf/.geojson файл Казахстана.",
            "docs_url": "https://wiki.openstreetmap.org/wiki/Overpass_API",
            "license": "© OpenStreetMap contributors (ODbL 1.0)",
        },
    ]


def get_data_source(source: str, settings: Settings | None = None) -> BaseOpenDataSource:
    cfg = settings or get_settings()
    if source == "overture":
        return OvertureMapsClient(
            stac_url=cfg.overture_stac_url,
            cloud_provider=cfg.overture_cloud_provider,
            min_confidence=cfg.overture_min_confidence,
            include_closed=cfg.overture_include_closed,
            timeout_sec=cfg.overture_timeout_sec,
        )
    if source == "openstreetmap":
        return OpenStreetMapClient(
            overpass_url=cfg.overpass_url,
            timeout_sec=cfg.overpass_timeout_sec,
            request_delay_sec=cfg.overpass_request_delay_sec,
            local_osm_file=cfg.osm_local_file or None,
        )
    raise ValueError(f"Неизвестный источник данных: {source}")
