"""Application settings, Overture STAC release probe, and Pavlodar GeoJSON boundary router."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import (
    BoundaryStatusDTO,
    OvertureCheckResponse,
    SettingsDTO,
    SettingsUpdateRequest,
)
from config.settings import get_settings, parse_bbox_string, update_env_values
from parsers.base import DataSourceError
from parsers.overture import OvertureMapsClient
from parsers.registry import list_data_sources
from services.boundary import BoundaryUnavailableError, boundary_manager
from services.utils import is_valid_http_url
from services.website_analyzer import detect_lighthouse_environment

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _build_settings_dto() -> SettingsDTO:
    cfg = get_settings()
    lh = detect_lighthouse_environment()
    boundary_status = BoundaryStatusDTO(**boundary_manager.get_status_sync(cfg))
    return SettingsDTO(
        city_name=cfg.city_name,
        country_name=cfg.country_name,
        overture_stac_url=cfg.overture_stac_url,
        overture_cloud_provider=cfg.overture_cloud_provider,
        overture_min_confidence=cfg.overture_min_confidence,
        overture_include_closed=cfg.overture_include_closed,
        overture_timeout_sec=cfg.overture_timeout_sec,
        overpass_url=cfg.overpass_url,
        overpass_timeout_sec=cfg.overpass_timeout_sec,
        overpass_request_delay_sec=cfg.overpass_request_delay_sec,
        nominatim_url=cfg.nominatim_url,
        osm_local_file=cfg.osm_local_file,
        custom_bbox=cfg.custom_bbox,
        use_custom_bbox=cfg.use_custom_bbox,
        boundary=boundary_status,
        analyzer_timeout_sec=cfg.analyzer_timeout_sec,
        analyzer_use_lighthouse=cfg.analyzer_use_lighthouse,
        analyzer_lighthouse_timeout_sec=cfg.analyzer_lighthouse_timeout_sec,
        analyzer_auto_analyze_on_search=cfg.analyzer_auto_analyze_on_search,
        lighthouse_available=lh.available,
        lighthouse_status_message=lh.reason,
        data_sources=list_data_sources(),
    )


@router.get("", response_model=SettingsDTO)
def read_settings() -> SettingsDTO:
    return _build_settings_dto()


@router.put("", response_model=SettingsDTO)
def save_settings(payload: SettingsUpdateRequest) -> SettingsDTO:
    if payload.custom_bbox is not None and payload.custom_bbox.strip():
        if parse_bbox_string(payload.custom_bbox) is None:
            raise HTTPException(
                status_code=400,
                detail="Некорректный формат CUSTOM_BBOX. Укажите 4 числа через запятую: min_lon,min_lat,max_lon,max_lat (например: 76.86,52.19,77.20,52.45).",
            )

    if payload.overture_cloud_provider is not None and payload.overture_cloud_provider not in {"s3", "azure"}:
        raise HTTPException(
            status_code=400,
            detail="Недопустимый облачный провайдер Overture: выберите 's3' или 'azure'.",
        )

    for url_field, label in (
        ("overture_stac_url", "URL STAC-каталога Overture"),
        ("overpass_url", "URL Overpass API"),
        ("nominatim_url", "URL Nominatim"),
    ):
        url_val = getattr(payload, url_field)
        if url_val is not None and url_val.strip() and not is_valid_http_url(url_val):
            raise HTTPException(
                status_code=400,
                detail=f"{label} должен начинаться с http:// или https:// и содержать корректный домен.",
            )

    mapping = {
        "city_name": "CITY_NAME",
        "country_name": "COUNTRY_NAME",
        "overture_stac_url": "OVERTURE_STAC_URL",
        "overture_cloud_provider": "OVERTURE_CLOUD_PROVIDER",
        "overture_min_confidence": "OVERTURE_MIN_CONFIDENCE",
        "overture_include_closed": "OVERTURE_INCLUDE_CLOSED",
        "overture_timeout_sec": "OVERTURE_TIMEOUT_SEC",
        "overpass_url": "OVERPASS_URL",
        "overpass_timeout_sec": "OVERPASS_TIMEOUT_SEC",
        "overpass_request_delay_sec": "OVERPASS_REQUEST_DELAY_SEC",
        "nominatim_url": "NOMINATIM_URL",
        "osm_local_file": "OSM_LOCAL_FILE",
        "custom_bbox": "CUSTOM_BBOX",
        "use_custom_bbox": "USE_CUSTOM_BBOX",
        "analyzer_timeout_sec": "ANALYZER_TIMEOUT_SEC",
        "analyzer_use_lighthouse": "ANALYZER_USE_LIGHTHOUSE",
        "analyzer_lighthouse_timeout_sec": "ANALYZER_LIGHTHOUSE_TIMEOUT_SEC",
        "analyzer_auto_analyze_on_search": "ANALYZER_AUTO_ANALYZE_ON_SEARCH",
    }

    updates: dict[str, object] = {}
    for field_name, env_key in mapping.items():
        val = getattr(payload, field_name)
        if val is not None:
            updates[env_key] = val

    if updates:
        update_env_values(updates)

    return _build_settings_dto()


@router.post("/check-overture", response_model=OvertureCheckResponse)
async def check_overture_release() -> OvertureCheckResponse:
    cfg = get_settings()
    client = OvertureMapsClient(
        stac_url=cfg.overture_stac_url,
        cloud_provider=cfg.overture_cloud_provider,
    )
    try:
        release = await client.resolve_latest_release(force_refresh=True)
        uri = client.build_parquet_uri(release)
        return OvertureCheckResponse(
            ok=True,
            latest_release=release,
            parquet_uri=uri,
            cloud_provider=cfg.overture_cloud_provider,
            message=f"Доступен актуальный релиз Overture Maps Places: {release}. API-ключ не требуется.",
        )
    except DataSourceError as exc:
        return OvertureCheckResponse(
            ok=False,
            latest_release=None,
            parquet_uri=None,
            cloud_provider=cfg.overture_cloud_provider,
            message=exc.message,
        )
    finally:
        await client.close()


@router.post("/refresh-boundary", response_model=BoundaryStatusDTO)
async def refresh_city_boundary() -> BoundaryStatusDTO:
    cfg = get_settings()
    try:
        area = await boundary_manager.fetch_and_cache(settings=cfg)
        return BoundaryStatusDTO(**area.to_status_dict())
    except BoundaryUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
