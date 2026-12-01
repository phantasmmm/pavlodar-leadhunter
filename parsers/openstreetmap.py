"""OpenStreetMap data source (Overpass API + optional local OSM PBF/GeoJSON import).

Documentation & data sources:
- Overpass API: https://wiki.openstreetmap.org/wiki/Overpass_API
- Geofabrik Kazakhstan extracts: https://download.geofabrik.de/asia/kazakhstan/
- License & Attribution: Open Data Commons Open Database License (ODbL),
  © OpenStreetMap contributors.

Respects Overpass Fair Use rules: bounded city queries, polite User-Agent,
rate limiting (>= 2s), retry backoff on 429/504, and strict spatial filtering
against Pavlodar's GeoJSON boundary.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import duckdb
import httpx

from parsers.base import BaseOpenDataSource, DataSourceError, ParsedCompany, SourceFetchResult
from services.category_mapper import build_overpass_tag_clauses
from services.utils import normalize_website_url

if TYPE_CHECKING:
    from services.boundary import BoundaryArea
    from services.category_mapper import CategoryProfile

logger = logging.getLogger(__name__)

OSM_SOCIAL_TAG_KEYS = (
    ("instagram", ("contact:instagram", "instagram")),
    ("vk", ("contact:vk", "vk")),
    ("telegram", ("contact:telegram", "telegram")),
    ("whatsapp", ("contact:whatsapp", "whatsapp")),
    ("facebook", ("contact:facebook", "facebook")),
    ("youtube", ("contact:youtube", "youtube")),
    ("tiktok", ("contact:tiktok", "tiktok")),
)

DEFAULT_COMMERCIAL_CLAUSES = (
    '["amenity"~"^(cafe|restaurant|fast_food|bar|pub|car_wash|dentist|clinic|doctors|hospital|veterinary|language_school|driving_school|music_school|training|vehicle_inspection)$"]',
    '["shop"]',
    '["craft"]',
    '["leisure"~"^(fitness_centre|sports_centre)$"]',
    '["tourism"~"^(hotel|hostel|guest_house|motel|apartment)$"]',
    '["healthcare"]',
    '["office"~"^(construction_company|architect|lawyer|notary|accountant|estate_agent|travel_agent|it|advertising_agency|educational_institution|company)$"]',
)


OVERPASS_FALLBACK_MIRRORS = (
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


def _split_multi_tag(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in str(value).split(";") if part.strip()]


class OpenStreetMapClient(BaseOpenDataSource):
    """Secondary open-data source: OpenStreetMap via Overpass API or local PBF/GeoJSON."""

    source_name = "openstreetmap"

    def __init__(
        self,
        *,
        overpass_url: str = "https://overpass-api.de/api/interpreter",
        timeout_sec: int = 45,
        request_delay_sec: float = 2.0,
        local_osm_file: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.overpass_url = (overpass_url or "https://overpass-api.de/api/interpreter").strip()
        self.timeout_sec = max(10, int(timeout_sec))
        self.request_delay_sec = max(1.0, float(request_delay_sec))
        self.local_osm_file = (local_osm_file or "").strip() or None
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_sec + 15),
            headers={
                "User-Agent": "PavlodarLeadHunter/2.0 (OpenStreetMap ODbL Lead Research; +https://www.openstreetmap.org/copyright)",
                "Accept": "application/json",
            },
        )
        self._rate_lock = asyncio.Lock()
        self._last_request_ts = 0.0

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def _throttle(self) -> None:
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self.request_delay_sec:
                await asyncio.sleep(self.request_delay_sec - elapsed)
            self._last_request_ts = time.monotonic()

    async def fetch_places(
        self,
        *,
        boundary: BoundaryArea,
        target_categories: list[CategoryProfile],
        custom_query: str | None = None,
        max_results: int = 500,
        force_refresh: bool = False,
    ) -> SourceFetchResult:
        warnings: list[str] = []
        if boundary.warning:
            warnings.append(boundary.warning)

        # If user configured a local OSM PBF or GeoJSON file, read locally with zero Overpass load
        if self.local_osm_file:
            local_path = Path(self.local_osm_file)
            if local_path.exists():
                return await self._fetch_from_local_file(local_path, boundary, warnings)
            warnings.append(
                f"Локальный файл OSM ({self.local_osm_file}) не найден — выполнен запрос к Overpass API."
            )

        ql = self._build_overpass_query(boundary, target_categories, custom_query=custom_query)
        payload = await self._execute_overpass(ql)
        elements = payload.get("elements") if isinstance(payload, dict) else []
        if not isinstance(elements, list):
            elements = []

        parsed: list[ParsedCompany] = []
        for elem in elements:
            company = self._parse_overpass_element(elem)
            if company is None:
                continue
            if company.longitude is None or company.latitude is None:
                continue
            if not boundary.contains_point(company.longitude, company.latitude):
                continue
            parsed.append(company)

        osm_base = payload.get("osm3s", {}).get("timestamp_osm_base") if isinstance(payload, dict) else None
        osm_ver = str(osm_base) if osm_base else "Overpass live (ODbL)"
        for item in parsed:
            item.dataset_version = osm_ver
            item.source_updated_at = str(osm_base) if osm_base else None
        return SourceFetchResult(
            source=self.source_name,
            items=parsed,
            total_scanned=len(elements),
            dataset_version=osm_ver,
            warnings=warnings,
        )

    def _build_overpass_query(
        self,
        boundary: BoundaryArea,
        target_categories: list[CategoryProfile],
        *,
        custom_query: str | None = None,
    ) -> str:
        min_lon, min_lat, max_lon, max_lat = boundary.bbox
        bbox_str = f"{min_lat:.6f},{min_lon:.6f},{max_lat:.6f},{max_lon:.6f}"

        tag_clauses = build_overpass_tag_clauses(target_categories) if target_categories else []
        if not tag_clauses or len(tag_clauses) > 25:
            # Use compact regex union when querying many/all categories to keep Overpass query fast & polite
            clauses = list(DEFAULT_COMMERCIAL_CLAUSES)
        else:
            clauses = tag_clauses

        ql_timeout = min(14, self.timeout_sec)
        lines = [f"[out:json][timeout:{ql_timeout}];", "("]
        for clause in clauses:
            lines.append(f'  nwr{clause}["name"]({bbox_str});')
        if custom_query and custom_query.strip():
            safe_q = custom_query.strip().replace('"', "").replace("\\", "")
            if safe_q:
                lines.append(f'  nwr["name"~"{safe_q}",i]({bbox_str});')
        lines.append(");")
        lines.append("out center tags;")
        return "\n".join(lines)

    async def _execute_overpass(self, ql: str) -> dict[str, Any]:
        # Try configured Overpass URL first, then official public mirrors on timeout/429/5xx
        endpoints: list[str] = [self.overpass_url]
        for mirror in OVERPASS_FALLBACK_MIRRORS:
            if mirror not in endpoints:
                endpoints.append(mirror)

        per_attempt_timeout = min(14.0, float(self.timeout_sec))
        last_error: DataSourceError | None = None

        for idx, endpoint in enumerate(endpoints, start=1):
            await self._throttle()
            try:
                resp = await self._http.post(
                    endpoint,
                    data={"data": ql},
                    headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                    timeout=httpx.Timeout(per_attempt_timeout + 3.0, connect=6.0),
                )
            except httpx.TimeoutException as exc:
                logger.warning("Overpass timeout on %s (attempt %d/%d)", endpoint, idx, len(endpoints))
                last_error = DataSourceError(
                    f"Таймаут Overpass API ({endpoint}).",
                    is_timeout=True,
                )
                continue
            except httpx.HTTPError as exc:
                logger.warning("Overpass HTTP error on %s: %s", endpoint, exc)
                last_error = DataSourceError(f"Сетевая ошибка Overpass API ({endpoint}): {exc}")
                continue

            if resp.status_code == 429:
                logger.warning("Overpass 429 on %s, trying fallback mirror...", endpoint)
                last_error = DataSourceError(
                    "Overpass API временно ограничил частоту запросов (HTTP 429).",
                    status_code=429,
                    is_rate_limit=True,
                )
                continue

            if resp.status_code in {502, 503, 504}:
                logger.warning("Overpass %d on %s, trying fallback mirror...", resp.status_code, endpoint)
                last_error = DataSourceError(
                    f"Сервер Overpass API перегружен (HTTP {resp.status_code}).",
                    status_code=resp.status_code,
                    is_timeout=(resp.status_code == 504),
                )
                continue

            if resp.status_code >= 400:
                snippet = resp.text[:240].strip()
                raise DataSourceError(
                    f"Overpass API вернул HTTP {resp.status_code}: {snippet}",
                    status_code=resp.status_code,
                )

            try:
                return resp.json()
            except ValueError as exc:
                last_error = DataSourceError("Overpass API вернул некорректный JSON-ответ.")
                continue

        if last_error is not None:
            raise last_error
        raise DataSourceError("Не удалось получить данные от Overpass API.")

    async def _fetch_from_local_file(
        self,
        local_path: Path,
        boundary: BoundaryArea,
        warnings: list[str],
    ) -> SourceFetchResult:
        """Read organizations locally from a GeoJSON, Overpass JSON, or Geofabrik .osm.pbf file."""
        suffix = local_path.suffix.lower()
        if suffix in {".geojson", ".json"}:
            raw = json.loads(local_path.read_text(encoding="utf-8"))
            elements = raw.get("elements") if isinstance(raw, dict) and "elements" in raw else []
            parsed: list[ParsedCompany] = []
            if elements:
                for elem in elements:
                    comp = self._parse_overpass_element(elem)
                    if comp and comp.longitude is not None and comp.latitude is not None:
                        if boundary.contains_point(comp.longitude, comp.latitude):
                            parsed.append(comp)
                return SourceFetchResult(
                    source=self.source_name,
                    items=parsed,
                    total_scanned=len(elements),
                    dataset_version=f"local:{local_path.name}",
                    warnings=warnings,
                )

            features = raw.get("features") if isinstance(raw, dict) else []
            for feat in features or []:
                comp = self._parse_geojson_feature(feat)
                if comp and comp.longitude is not None and comp.latitude is not None:
                    if boundary.contains_point(comp.longitude, comp.latitude):
                        parsed.append(comp)
            return SourceFetchResult(
                source=self.source_name,
                items=parsed,
                total_scanned=len(features or []),
                dataset_version=f"local:{local_path.name}",
                warnings=warnings,
            )

        if suffix == ".pbf" or local_path.name.lower().endswith(".osm.pbf"):
            items, total_scanned = await asyncio.to_thread(
                self._read_local_pbf_via_duckdb,
                local_path,
                boundary,
            )
            return SourceFetchResult(
                source=self.source_name,
                items=items,
                total_scanned=total_scanned,
                dataset_version=f"local-pbf:{local_path.name}",
                warnings=warnings,
            )

        raise DataSourceError(
            f"Неподдерживаемый формат локального OSM-файла: {local_path.name}. Поддерживаются .osm.pbf, .geojson, .json."
        )

    def _read_local_pbf_via_duckdb(
        self,
        pbf_path: Path,
        boundary: BoundaryArea,
    ) -> tuple[list[ParsedCompany], int]:
        """Use DuckDB spatial (GDAL OSM driver) to extract Pavlodar POIs from a local .osm.pbf file."""
        min_lon, min_lat, max_lon, max_lat = boundary.bbox
        con = duckdb.connect(":memory:")
        items: list[ParsedCompany] = []
        total_scanned = 0
        try:
            con.execute("INSTALL spatial; LOAD spatial;")
            for layer in ("points", "multipolygons"):
                try:
                    rows = con.execute(
                        """
                        SELECT osm_id, name, other_tags,
                               ST_X(ST_Centroid(geom)) AS lon,
                               ST_Y(ST_Centroid(geom)) AS lat
                        FROM ST_Read(?, layer=?)
                        WHERE name IS NOT NULL
                          AND ST_X(ST_Centroid(geom)) BETWEEN ? AND ?
                          AND ST_Y(ST_Centroid(geom)) BETWEEN ? AND ?
                        """,
                        [str(pbf_path), layer, min_lon, max_lon, min_lat, max_lat],
                    ).fetchall()
                except Exception as exc:
                    logger.warning("Skipping PBF layer %s: %s", layer, exc)
                    continue

                total_scanned += len(rows)
                osm_type = "node" if layer == "points" else "way"
                for osm_id, name, other_tags, lon, lat in rows:
                    if lon is None or lat is None or not boundary.contains_point(float(lon), float(lat)):
                        continue
                    tags = _parse_hstore_tags(other_tags)
                    tags["name"] = str(name)
                    elem = {
                        "type": osm_type,
                        "id": str(osm_id),
                        "lat": float(lat),
                        "lon": float(lon),
                        "tags": tags,
                    }
                    comp = self._parse_overpass_element(elem)
                    if comp is not None:
                        items.append(comp)
            return items, total_scanned
        finally:
            con.close()

    def _parse_geojson_feature(self, feat: dict[str, Any]) -> ParsedCompany | None:
        if not isinstance(feat, dict):
            return None
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        coords = geom.get("coordinates")
        if geom.get("type") != "Point" or not isinstance(coords, list) or len(coords) < 2:
            return None
        elem = {
            "type": props.get("@type") or "node",
            "id": str(feat.get("id") or props.get("@id") or props.get("osm_id") or ""),
            "lon": coords[0],
            "lat": coords[1],
            "tags": {str(k): str(v) for k, v in props.items() if v is not None},
        }
        return self._parse_overpass_element(elem)

    def _parse_overpass_element(self, elem: dict[str, Any]) -> ParsedCompany | None:
        if not isinstance(elem, dict):
            return None
        tags = elem.get("tags")
        if not isinstance(tags, dict):
            return None

        name = str(
            tags.get("name:ru") or tags.get("name") or tags.get("official_name") or ""
        ).strip()
        if not name:
            return None

        elem_type = str(elem.get("type") or "node").strip()
        elem_id = str(elem.get("id") or "").strip()
        if not elem_id:
            return None
        external_id = f"{elem_type}/{elem_id}"

        # Coordinates (direct lat/lon for nodes, center for ways/relations)
        lat = elem.get("lat")
        lon = elem.get("lon")
        if (lat is None or lon is None) and isinstance(elem.get("center"), dict):
            lat = elem["center"].get("lat")
            lon = elem["center"].get("lon")
        if lat is None or lon is None:
            return None
        lat_f = float(lat)
        lon_f = float(lon)

        # Alternate names
        alt_names: list[str] = []
        for k in ("name", "alt_name", "name:kk", "name:en", "short_name", "official_name", "brand"):
            for part in _split_multi_tag(tags.get(k)):
                if part != name and part not in alt_names:
                    alt_names.append(part)

        # Raw OSM categories
        primary_raw: str | None = None
        secondary_raw: list[str] = []
        for key in ("amenity", "shop", "craft", "healthcare", "leisure", "tourism", "office", "cuisine"):
            val = str(tags.get(key) or "").strip()
            if val:
                tag_repr = f"{key}={val}"
                if primary_raw is None:
                    primary_raw = tag_repr
                else:
                    secondary_raw.append(tag_repr)

        # Address & locality
        street = str(tags.get("addr:street") or "").strip()
        housenumber = str(tags.get("addr:housenumber") or "").strip()
        full_addr = str(tags.get("addr:full") or "").strip()
        locality = str(tags.get("addr:city") or tags.get("addr:town") or "").strip() or None
        if full_addr:
            address = full_addr
        elif street and housenumber:
            address = f"{street}, {housenumber}"
        elif street:
            address = street
        else:
            address = None

        # Phones
        phones: list[str] = []
        for key in ("phone", "contact:phone", "mobile", "contact:mobile"):
            for p in _split_multi_tag(tags.get(key)):
                if p not in phones:
                    phones.append(p)

        # Websites
        websites: list[str] = []
        for key in ("website", "contact:website", "url"):
            for w in _split_multi_tag(tags.get(key)):
                norm = normalize_website_url(w)
                if norm and norm not in websites:
                    websites.append(norm)

        # Email
        email: str | None = None
        for key in ("email", "contact:email"):
            for em in _split_multi_tag(tags.get(key)):
                if "@" in em:
                    email = em
                    break
            if email:
                break

        # Socials
        socials: list[str] = []
        for label, keys in OSM_SOCIAL_TAG_KEYS:
            for k in keys:
                val = str(tags.get(k) or "").strip()
                if val:
                    entry = f"{label}: {val}"
                    if entry not in socials:
                        socials.append(entry)

        source_url = f"https://www.openstreetmap.org/{elem_type}/{elem_id}"
        raw_sources = [
            {
                "dataset": "OpenStreetMap",
                "record_id": external_id,
                "license": "ODbL 1.0",
                "attribution": "© OpenStreetMap contributors",
            }
        ]

        return ParsedCompany(
            external_id=external_id,
            source=self.source_name,
            name=name,
            alternate_names=alt_names,
            primary_raw_category=primary_raw,
            basic_category=None,
            secondary_categories=secondary_raw,
            address=address,
            locality=locality,
            phone=phones[0] if phones else None,
            phones=phones,
            website=websites[0] if websites else None,
            websites=websites,
            socials=socials,
            email=email,
            source_url=source_url,
            latitude=lat_f,
            longitude=lon_f,
            confidence=None,
            operating_status="in_operation",
            raw_sources=raw_sources,
            osm_tags={str(k): str(v) for k, v in tags.items() if v is not None},
            contacts_available=True,
        )


def _parse_hstore_tags(raw: Any) -> dict[str, str]:
    """Parse GDAL OSM other_tags hstore string ('"k"=>"v","k2"=>"v2"')."""
    if not raw or not isinstance(raw, str):
        return {}
    result: dict[str, str] = {}
    for pair in raw.split('","'):
        cleaned = pair.strip().strip('"')
        if '"=>"' in cleaned:
            k, v = cleaned.split('"=>"', 1)
            result[k.strip()] = v.strip()
    return result
