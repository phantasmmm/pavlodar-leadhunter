"""Administrative boundary manager for Pavlodar, Kazakhstan.

Fetches the actual city boundary geometry from OpenStreetMap (Nominatim) once,
caches it locally as GeoJSON (data/pavlodar_boundary.geojson), and provides
strict spatial containment checks for both Overture Maps and OpenStreetMap.

If the exact boundary cannot be retrieved, it NEVER disguises an approximate
bounding box as an administrative boundary — instead it emits a clear warning
and allows an explicit user-configured custom search area (CUSTOM_BBOX).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from shapely.geometry import Point, box, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.prepared import PreparedGeometry, prep

from config.settings import BOUNDARY_FILE, Settings, get_settings, parse_bbox_string

logger = logging.getLogger(__name__)


class BoundaryUnavailableError(Exception):
    """Raised when neither exact Pavlodar GeoJSON nor custom user bbox is available."""


@dataclass(slots=True)
class BoundaryArea:
    city: str
    mode: str  # "admin_polygon" | "custom_bbox"
    is_exact_admin_boundary: bool
    geometry: BaseGeometry
    prepared: PreparedGeometry
    geojson_geometry: dict[str, Any]
    bbox: tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)
    area_km2: float
    display_name: str
    source: str
    osm_type: str | None = None
    osm_id: str | None = None
    fetched_at: str | None = None
    warning: str | None = None

    def contains_point(self, lon: float, lat: float) -> bool:
        """Exact point-in-polygon check (inclusive of boundary)."""
        min_lon, min_lat, max_lon, max_lat = self.bbox
        if not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
            return False
        return bool(self.prepared.covers(Point(lon, lat)))

    def geojson_geometry_str(self) -> str:
        return json.dumps(self.geojson_geometry, separators=(",", ":"))

    def to_status_dict(self) -> dict[str, Any]:
        age_days: int | None = None
        is_stale = False
        warning = self.warning
        if self.fetched_at:
            try:
                fetched_dt = datetime.fromisoformat(self.fetched_at.replace("Z", "+00:00"))
                age_days = max(0, (datetime.now(timezone.utc) - fetched_dt).days)
                if age_days > 30:
                    is_stale = True
                    if not warning:
                        warning = (
                            f"Кэш границы обновлялся {age_days} дн. назад. "
                            "Рекомендуется обновить границу Павлодара из OpenStreetMap в Настройках."
                        )
            except ValueError:
                pass
        return {
            "available": True,
            "city": self.city,
            "mode": self.mode,
            "is_exact_admin_boundary": self.is_exact_admin_boundary,
            "display_name": self.display_name,
            "source": self.source,
            "osm_type": self.osm_type,
            "osm_id": self.osm_id,
            "bbox": [round(v, 6) for v in self.bbox],
            "area_km2": round(self.area_km2, 2),
            "fetched_at": self.fetched_at,
            "age_days": age_days,
            "is_stale": is_stale,
            "warning": warning,
            "geojson_path": str(BOUNDARY_FILE),
        }


def estimate_area_km2(geom: BaseGeometry) -> float:
    """Approximate planar area in km² for WGS84 polygon using cosine latitude scaling."""
    min_lon, min_lat, max_lon, max_lat = geom.bounds
    mid_lat_rad = math.radians((min_lat + max_lat) / 2.0)
    km_per_deg_lat = 111.32
    km_per_deg_lon = 111.32 * math.cos(mid_lat_rad)
    return abs(float(geom.area)) * km_per_deg_lat * km_per_deg_lon


def _build_boundary_from_feature(feature: dict[str, Any], *, fallback_city: str) -> BoundaryArea:
    geom_dict = feature.get("geometry")
    if not isinstance(geom_dict, dict) or geom_dict.get("type") not in {"Polygon", "MultiPolygon"}:
        raise ValueError("GeoJSON не содержит полигональную геометрию (Polygon/MultiPolygon).")
    geom = shape(geom_dict)
    if not geom.is_valid:
        geom = geom.buffer(0)
    props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
    area_km2 = float(props.get("area_km2") or estimate_area_km2(geom))
    min_lon, min_lat, max_lon, max_lat = geom.bounds
    is_exact = bool(props.get("is_exact_admin_boundary", True))

    return BoundaryArea(
        city=str(props.get("city") or fallback_city),
        mode="admin_polygon" if is_exact else "custom_bbox",
        is_exact_admin_boundary=is_exact,
        geometry=geom,
        prepared=prep(geom),
        geojson_geometry=geom_dict,
        bbox=(min_lon, min_lat, max_lon, max_lat),
        area_km2=area_km2,
        display_name=str(props.get("display_name") or fallback_city),
        source=str(props.get("source") or "OpenStreetMap Nominatim"),
        osm_type=str(props.get("osm_type")) if props.get("osm_type") else None,
        osm_id=str(props.get("osm_id")) if props.get("osm_id") else None,
        fetched_at=str(props.get("fetched_at")) if props.get("fetched_at") else None,
        warning=None if is_exact else str(props.get("warning") or "Используется неадминистративная область."),
    )


def build_custom_bbox_boundary(
    bbox_tuple: tuple[float, float, float, float],
    *,
    city: str = "Павлодар",
    reason_warning: str | None = None,
) -> BoundaryArea:
    """Create an explicit user-configured custom bounding box area (never presented as admin boundary)."""
    min_lon, min_lat, max_lon, max_lat = bbox_tuple
    geom = box(min_lon, min_lat, max_lon, max_lat)
    geom_dict = mapping(geom)
    warn = reason_warning or (
        "Внимание: используется пользовательский прямоугольник поиска (CUSTOM_BBOX), "
        "а не точная административная граница Павлодара."
    )
    return BoundaryArea(
        city=city,
        mode="custom_bbox",
        is_exact_admin_boundary=False,
        geometry=geom,
        prepared=prep(geom),
        geojson_geometry=geom_dict,
        bbox=(min_lon, min_lat, max_lon, max_lat),
        area_km2=estimate_area_km2(geom),
        display_name=f"Пользовательская область ({city})",
        source="Пользовательский CUSTOM_BBOX",
        osm_type=None,
        osm_id=None,
        fetched_at=None,
        warning=warn,
    )


class BoundaryManager:
    """Loads, fetches, and caches Pavlodar's exact city boundary GeoJSON."""

    def __init__(self, boundary_file: Path | None = None) -> None:
        self.boundary_file = boundary_file or BOUNDARY_FILE
        self._cached: BoundaryArea | None = None

    def load_cached(self, settings: Settings | None = None) -> BoundaryArea | None:
        cfg = settings or get_settings()
        if self._cached is not None and self.boundary_file.exists():
            return self._cached
        if not self.boundary_file.exists():
            return None
        try:
            raw = json.loads(self.boundary_file.read_text(encoding="utf-8"))
            feature = raw["features"][0] if raw.get("type") == "FeatureCollection" else raw
            area = _build_boundary_from_feature(feature, fallback_city=cfg.city_name)
            self._cached = area
            return area
        except Exception as exc:
            logger.warning("Failed to read cached boundary GeoJSON %s: %s", self.boundary_file, exc)
            return None

    async def fetch_and_cache(
        self,
        *,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> BoundaryArea:
        """Fetch actual city boundary polygon from OpenStreetMap Nominatim and save as GeoJSON."""
        cfg = settings or get_settings()
        headers = {
            "User-Agent": "PavlodarLeadHunter/2.0 (Open Data Lead Research; +https://www.openstreetmap.org/copyright)",
            "Accept": "application/json",
            "Accept-Language": "ru,kk,en",
        }
        params = {
            "city": cfg.city_name,
            "country": cfg.country_name,
            "format": "geojson",
            "polygon_geojson": "1",
            "addressdetails": "1",
            "limit": "8",
        }

        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=httpx.Timeout(25.0))
        try:
            resp = await http.get(cfg.nominatim_url, params=params, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            raise BoundaryUnavailableError(
                f"Не удалось получить точную границу города «{cfg.city_name}» из OpenStreetMap Nominatim: {exc}"
            ) from exc
        finally:
            if owns_client:
                await http.aclose()

        features = payload.get("features") if isinstance(payload, dict) else []
        if not features:
            raise BoundaryUnavailableError(
                f"OpenStreetMap Nominatim не вернул геометрию для города «{cfg.city_name}, {cfg.country_name}»."
            )

        best_feature = self._select_city_polygon(features)
        if best_feature is None:
            raise BoundaryUnavailableError(
                f"В ответе OpenStreetMap для «{cfg.city_name}» не найден полигон территории города "
                "(найдены только точки или слишком крупная область)."
            )

        geom = shape(best_feature["geometry"])
        if not geom.is_valid:
            geom = geom.buffer(0)
        area_km2 = estimate_area_km2(geom)
        props = best_feature.get("properties") or {}
        now_iso = datetime.now(timezone.utc).isoformat()

        stored_feature = {
            "type": "Feature",
            "properties": {
                "city": cfg.city_name,
                "country": cfg.country_name,
                "display_name": props.get("display_name") or cfg.city_name,
                "osm_type": props.get("osm_type"),
                "osm_id": str(props.get("osm_id")) if props.get("osm_id") is not None else None,
                "addresstype": props.get("addresstype"),
                "is_exact_admin_boundary": True,
                "area_km2": round(area_km2, 2),
                "bbox": [round(v, 6) for v in geom.bounds],
                "source": "OpenStreetMap Nominatim",
                "attribution": "© OpenStreetMap contributors (ODbL)",
                "fetched_at": now_iso,
            },
            "geometry": mapping(geom),
        }

        self.boundary_file.parent.mkdir(parents=True, exist_ok=True)
        self.boundary_file.write_text(
            json.dumps(stored_feature, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        area = _build_boundary_from_feature(stored_feature, fallback_city=cfg.city_name)
        self._cached = area
        logger.info(
            "Saved exact city boundary GeoJSON for %s: osm=%s/%s area=%.1f km² bbox=%s",
            area.city,
            area.osm_type,
            area.osm_id,
            area.area_km2,
            [round(v, 4) for v in area.bbox],
        )
        return area

    def _select_city_polygon(self, features: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Pick the actual city polygon and explicitly reject region/oblast polygons (> 2500 km²)."""
        candidates: list[tuple[int, float, dict[str, Any]]] = []
        for feat in features:
            geom_dict = feat.get("geometry")
            if not isinstance(geom_dict, dict) or geom_dict.get("type") not in {"Polygon", "MultiPolygon"}:
                continue
            try:
                geom = shape(geom_dict)
                area_km2 = estimate_area_km2(geom)
            except Exception:
                continue
            # Reject tiny buildings (< 2 km²) and entire Oblasts/regions (> 2500 km²)
            if area_km2 < 2.0 or area_km2 > 2500.0:
                continue

            props = feat.get("properties") or {}
            addr_type = str(props.get("addresstype") or "").lower()
            category = str(props.get("category") or props.get("class") or "").lower()
            ftype = str(props.get("type") or "").lower()

            score = 0
            if addr_type in {"city", "town", "municipality"}:
                score += 50
            if category == "boundary" and ftype == "administrative":
                score += 30
            if category == "place" and ftype == "city":
                score += 40
            # Prefer compact urban territory (~50..900 km² for Pavlodar)
            if 30.0 <= area_km2 <= 1000.0:
                score += 20
            candidates.append((score, -abs(area_km2 - 400.0), feat))

        if not candidates:
            return None
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return candidates[0][2]

    async def get_active_boundary(
        self,
        *,
        settings: Settings | None = None,
        allow_fetch: bool = True,
    ) -> BoundaryArea:
        """Return active boundary: user custom bbox if explicitly enabled, else exact GeoJSON (cached or fetched)."""
        cfg = settings or get_settings()

        if cfg.use_custom_bbox:
            custom = cfg.parsed_custom_bbox()
            if custom is not None:
                return build_custom_bbox_boundary(custom, city=cfg.city_name)

        cached = self.load_cached(cfg)
        if cached is not None:
            return cached

        if allow_fetch:
            try:
                return await self.fetch_and_cache(settings=cfg)
            except BoundaryUnavailableError as exc:
                custom = cfg.parsed_custom_bbox()
                if custom is not None:
                    return build_custom_bbox_boundary(
                        custom,
                        city=cfg.city_name,
                        reason_warning=(
                            f"{exc} Используется настроенная пользователем область CUSTOM_BBOX "
                            "(не является административной границей)."
                        ),
                    )
                raise

        custom = cfg.parsed_custom_bbox()
        if custom is not None:
            return build_custom_bbox_boundary(
                custom,
                city=cfg.city_name,
                reason_warning=(
                    "Локальный GeoJSON административной границы Павлодара ещё не загружен. "
                    "Используется пользовательский CUSTOM_BBOX."
                ),
            )

        raise BoundaryUnavailableError(
            "Точная административная граница Павлодара ещё не загружена. "
            "Нажмите «Загрузить границу Павлодара из OSM» в Настройках или укажите пользовательскую область поиска."
        )

    def get_status_sync(self, settings: Settings | None = None) -> dict[str, Any]:
        """Non-blocking boundary status for Settings/Dashboard endpoints."""
        cfg = settings or get_settings()
        if cfg.use_custom_bbox:
            custom = parse_bbox_string(cfg.custom_bbox)
            if custom is not None:
                return build_custom_bbox_boundary(custom, city=cfg.city_name).to_status_dict()

        cached = self.load_cached(cfg)
        if cached is not None:
            return cached.to_status_dict()

        custom = parse_bbox_string(cfg.custom_bbox)
        if custom is not None:
            return build_custom_bbox_boundary(
                custom,
                city=cfg.city_name,
                reason_warning=(
                    "Точная граница Павлодара не загружена — сейчас доступна только пользовательская область CUSTOM_BBOX."
                ),
            ).to_status_dict()

        return {
            "available": False,
            "city": cfg.city_name,
            "mode": "missing",
            "is_exact_admin_boundary": False,
            "display_name": cfg.city_name,
            "source": None,
            "osm_type": None,
            "osm_id": None,
            "bbox": None,
            "area_km2": None,
            "fetched_at": None,
            "warning": (
                "Точная административная граница Павлодара ещё не загружена локально. "
                "Она автоматически скачается при первом поиске или по кнопке «Обновить границу» в Настройках."
            ),
            "geojson_path": str(self.boundary_file),
        }


boundary_manager = BoundaryManager()
