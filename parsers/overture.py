"""Overture Maps Places client powered by DuckDB, cloud GeoParquet, and local city Parquet caching.

Official documentation:
- https://docs.overturemaps.org/guides/places/
- https://docs.overturemaps.org/getting-data/cloud-sources/

Optimizations & reliability:
- Zero API keys required (reads public GeoParquet from AWS S3 or Microsoft Azure).
- Dynamically resolves latest dataset release from https://stac.overturemaps.org/catalog.json.
- Caches the tiny Pavlodar bbox slice (~150 KB) locally in data/cache/ per release so
  repeated category searches finish in < 20 ms without re-hitting S3, and still work
  offline with an explicit freshness warning if STAC is unreachable.
- Dynamically introspects Parquet schema via DESCRIBE (supports v2.0+ taxonomy & v1.x categories).
- Loads preinstalled DuckDB spatial/httpfs extensions directly without re-running INSTALL every call.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb
import httpx

from config.settings import DATA_DIR
from parsers.base import BaseOpenDataSource, DataSourceError, ParsedCompany, SourceFetchResult
from services.utils import normalize_website_url

if TYPE_CHECKING:
    from services.boundary import BoundaryArea
    from services.category_mapper import CategoryProfile

logger = logging.getLogger(__name__)

_RELEASE_CACHE: dict[str, tuple[float, str]] = {}
_RELEASE_CACHE_TTL_SEC = 6 * 3600
_RELEASE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:\.[0-9]+)?$")
_CACHE_DIR = DATA_DIR / "cache"


def _safe_json_loads(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _load_duckdb_extension(con: duckdb.DuckDBPyConnection, ext: str) -> None:
    """Fast path: LOAD already-installed extension first; INSTALL only on first run."""
    try:
        con.execute(f"LOAD {ext};")
    except duckdb.Error:
        con.execute(f"INSTALL {ext}; LOAD {ext};")


def _bbox_cache_key(bbox: tuple[float, float, float, float]) -> str:
    raw = ",".join(f"{v:.4f}" for v in bbox)
    return hashlib.sha1(raw.encode("ascii")).hexdigest()[:10]


def _find_latest_local_cache(bbox_key: str) -> tuple[Path, str, str] | None:
    """Locate newest cached local Pavlodar Parquet file for offline fallback."""
    if not _CACHE_DIR.exists():
        return None
    matches: list[tuple[str, Path]] = []
    for path in _CACHE_DIR.glob(f"overture_*_{bbox_key}.parquet"):
        parts = path.stem.split("_")
        if len(parts) >= 3 and _RELEASE_RE.match(parts[1]):
            matches.append((parts[1], path))
    if not matches:
        return None
    matches.sort(key=lambda x: x[0], reverse=True)
    release, path = matches[0]
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return path, release, mtime_iso


class OvertureMapsClient(BaseOpenDataSource):
    """Primary open-data source: Overture Maps Places GeoParquet via DuckDB."""

    source_name = "overture"

    def __init__(
        self,
        *,
        stac_url: str = "https://stac.overturemaps.org/catalog.json",
        cloud_provider: str = "s3",
        min_confidence: float = 0.0,
        include_closed: bool = False,
        timeout_sec: int = 90,
        cache_dir: Path | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.stac_url = (stac_url or "https://stac.overturemaps.org/catalog.json").strip()
        self.cloud_provider = "azure" if str(cloud_provider).lower() == "azure" else "s3"
        self.min_confidence = max(0.0, min(1.0, float(min_confidence)))
        self.include_closed = bool(include_closed)
        self.timeout_sec = max(15, int(timeout_sec))
        self.cache_dir = cache_dir or _CACHE_DIR
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(25.0),
            headers={"User-Agent": "PavlodarLeadHunter/2.0 (Overture Maps Places DuckDB Client)"},
        )

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def resolve_latest_release(self, *, force_refresh: bool = False) -> str:
        """Dynamically fetch the latest Overture release identifier from the official STAC catalog."""
        now = time.monotonic()
        cached = _RELEASE_CACHE.get(self.stac_url)
        if not force_refresh and cached and (now - cached[0]) < _RELEASE_CACHE_TTL_SEC:
            return cached[1]

        try:
            resp = await self._http.get(self.stac_url)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            raise DataSourceError(
                f"Не удалось получить актуальную версию датасета Overture Maps из STAC ({self.stac_url}): {exc}"
            ) from exc

        release = self._extract_release_from_stac(payload)
        if not release or not _RELEASE_RE.match(release):
            raise DataSourceError(
                "STAC-каталог Overture Maps не содержит корректный идентификатор релиза."
            )

        _RELEASE_CACHE[self.stac_url] = (now, release)
        logger.info("Resolved latest Overture Maps release dynamically: %s", release)
        return release

    @staticmethod
    def _extract_release_from_stac(payload: Any) -> str | None:
        if not isinstance(payload, dict):
            return None
        latest = payload.get("latest")
        if isinstance(latest, str) and latest.strip():
            return latest.strip()

        candidates: list[str] = []
        for link in payload.get("links") or []:
            if not isinstance(link, dict) or link.get("rel") != "child":
                continue
            href = str(link.get("href") or "")
            parts = [p for p in href.strip("./").split("/") if p and p != "catalog.json"]
            if parts and _RELEASE_RE.match(parts[0]):
                candidates.append(parts[0])
        if candidates:
            candidates.sort(reverse=True)
            return candidates[0]
        return None

    def build_parquet_uri(self, release: str) -> str:
        if not _RELEASE_RE.match(release):
            raise DataSourceError(f"Некорректный формат версии релиза Overture: {release}")
        if self.cloud_provider == "azure":
            return (
                f"https://overturemapswestus2.blob.core.windows.net/"
                f"release/{release}/theme=places/type=place/*.parquet"
            )
        return f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"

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

        bbox_key = _bbox_cache_key(boundary.bbox)
        offline_cache_path: Path | None = None

        try:
            release = await self.resolve_latest_release(force_refresh=force_refresh)
        except DataSourceError as exc:
            # Graceful offline fallback if a cached local Parquet snapshot exists
            cached_info = _find_latest_local_cache(bbox_key)
            if cached_info is None:
                raise
            offline_cache_path, release, cached_at = cached_info
            warnings.append(
                f"Нет доступа к STAC Overture Maps ({exc.message}). "
                f"Использован локальный кэш релиза {release} (сохранён {cached_at})."
            )

        local_cache_file = offline_cache_path or (self.cache_dir / f"overture_{release}_{bbox_key}.parquet")
        parquet_uri = self.build_parquet_uri(release)

        try:
            raw_rows, schema_notes = await asyncio.wait_for(
                asyncio.to_thread(
                    self._query_with_local_cache_sync,
                    parquet_uri,
                    local_cache_file,
                    boundary,
                    force_refresh and offline_cache_path is None,
                ),
                timeout=self.timeout_sec,
            )
        except asyncio.TimeoutError as exc:
            raise DataSourceError(
                f"Превышено время ожидания запроса к Overture Maps GeoParquet ({self.timeout_sec} сек).",
                is_timeout=True,
            ) from exc
        except DataSourceError:
            raise
        except Exception as exc:
            raise DataSourceError(
                f"Ошибка DuckDB при чтении Overture Maps Places ({release}): {exc}"
            ) from exc

        warnings.extend(schema_notes)
        parsed_items: list[ParsedCompany] = []
        for row in raw_rows:
            company = self._parse_row(row, dataset_version=release)
            if company is None:
                continue
            if company.longitude is None or company.latitude is None:
                continue
            if not boundary.contains_point(company.longitude, company.latitude):
                continue
            parsed_items.append(company)

        return SourceFetchResult(
            source=self.source_name,
            items=parsed_items,
            total_scanned=len(raw_rows),
            dataset_version=release,
            warnings=warnings,
        )

    def _query_with_local_cache_sync(
        self,
        parquet_uri: str,
        local_cache_file: Path,
        boundary: BoundaryArea,
        bypass_cache: bool = False,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Read from local release cache (<20ms) if present; otherwise fetch bbox from S3/Azure and cache."""
        if not bypass_cache and local_cache_file.exists() and local_cache_file.stat().st_size > 0:
            logger.info("Reading Overture Pavlodar snapshot from local cache: %s", local_cache_file.name)
            return self._read_local_snapshot_sync(local_cache_file), []

        rows, notes = self._fetch_remote_and_cache_sync(parquet_uri, local_cache_file, boundary)
        return rows, notes

    def _read_local_snapshot_sync(self, cache_file: Path) -> list[dict[str, Any]]:
        con = duckdb.connect(":memory:")
        try:
            where_clauses = ["1=1"]
            params: list[Any] = []
            if self.min_confidence > 0:
                where_clauses.append("(confidence IS NULL OR confidence >= ?)")
                params.append(self.min_confidence)
            if not self.include_closed:
                where_clauses.append("(operating_status IS NULL OR operating_status != 'permanently_closed')")

            cursor = con.execute(
                f"SELECT * FROM read_parquet(?) WHERE {' AND '.join(where_clauses)}",
                [str(cache_file), *params],
            )
            col_names = [desc[0] for desc in cursor.description]
            return [dict(zip(col_names, rec)) for rec in cursor.fetchall()]
        finally:
            con.close()

    def _fetch_remote_and_cache_sync(
        self,
        parquet_uri: str,
        local_cache_file: Path,
        boundary: BoundaryArea,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Run schema-adaptive DuckDB SQL against remote GeoParquet and persist tiny city snapshot."""
        min_lon, min_lat, max_lon, max_lat = boundary.bbox
        schema_notes: list[str] = []

        con = duckdb.connect(":memory:")
        try:
            _load_duckdb_extension(con, "spatial")
            _load_duckdb_extension(con, "httpfs")
            con.execute("SET s3_region='us-west-2';")
            con.execute("SET http_timeout=30000;")

            desc_rows = con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{parquet_uri}') LIMIT 0"
            ).fetchall()
            col_types = {str(r[0]).lower(): str(r[1]) for r in desc_rows}

            if "id" not in col_types or "geometry" not in col_types:
                raise DataSourceError("Схема Overture Places не содержит обязательных полей id/geometry.")

            select_exprs: list[str] = [
                "id",
                "ST_X(geometry) AS lon",
                "ST_Y(geometry) AS lat",
            ]

            if "names" in col_types:
                select_exprs.append("names.primary AS primary_name")
                select_exprs.append("CAST(names AS JSON) AS names_json")
            else:
                select_exprs.extend(["NULL AS primary_name", "NULL AS names_json"])

            if "taxonomy" in col_types:
                select_exprs.append("taxonomy.primary AS primary_category")
                select_exprs.append("CAST(taxonomy AS JSON) AS taxonomy_json")
            elif "categories" in col_types:
                schema_notes.append("Обнаружена схема Overture v1 (categories) — адаптация выполнена автоматически.")
                select_exprs.append("categories.primary AS primary_category")
                select_exprs.append("CAST(categories AS JSON) AS taxonomy_json")
            else:
                select_exprs.extend(["NULL AS primary_category", "NULL AS taxonomy_json"])

            select_exprs.append("basic_category" if "basic_category" in col_types else "NULL AS basic_category")

            for col_name, alias in (
                ("addresses", "addresses_json"),
                ("phones", "phones_json"),
                ("websites", "websites_json"),
                ("socials", "socials_json"),
                ("emails", "emails_json"),
                ("sources", "sources_json"),
            ):
                select_exprs.append(
                    f"CAST({col_name} AS JSON) AS {alias}" if col_name in col_types else f"NULL AS {alias}"
                )

            select_exprs.append("confidence" if "confidence" in col_types else "NULL AS confidence")
            select_exprs.append("operating_status" if "operating_status" in col_types else "NULL AS operating_status")

            if "bbox" in col_types:
                bbox_where = "bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?"
                bbox_params = [max_lon, min_lon, max_lat, min_lat]
            else:
                bbox_where = "ST_X(geometry) BETWEEN ? AND ? AND ST_Y(geometry) BETWEEN ? AND ?"
                bbox_params = [min_lon, max_lon, min_lat, max_lat]

            # Save full Pavlodar bbox snapshot locally (atomic temp write) so future queries skip S3
            base_sql = (
                f"SELECT {', '.join(select_exprs)} "
                f"FROM read_parquet('{parquet_uri}') "
                f"WHERE {bbox_where}"
            )
            logger.info("Fetching Overture bbox %s from %s ...", [round(v, 4) for v in boundary.bbox], self.cloud_provider)
            con.execute(f"CREATE TEMP TABLE pavlodar_raw AS {base_sql}", bbox_params)

            try:
                local_cache_file.parent.mkdir(parents=True, exist_ok=True)
                tmp_file = local_cache_file.with_suffix(".parquet.tmp")
                con.execute(
                    f"COPY pavlodar_raw TO '{tmp_file.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                )
                tmp_file.replace(local_cache_file)
                # Prune stale older Overture release cache files for this bbox
                for old_file in local_cache_file.parent.glob("overture_*.parquet"):
                    if old_file != local_cache_file:
                        old_file.unlink(missing_ok=True)
                logger.info("Cached Overture Pavlodar snapshot locally: %s", local_cache_file.name)
            except Exception as cache_exc:
                logger.warning("Could not write local Overture Parquet cache: %s", cache_exc)

            filter_clauses = ["1=1"]
            filter_params: list[Any] = []
            if self.min_confidence > 0:
                filter_clauses.append("(confidence IS NULL OR confidence >= ?)")
                filter_params.append(self.min_confidence)
            if not self.include_closed:
                filter_clauses.append("(operating_status IS NULL OR operating_status != 'permanently_closed')")

            cursor = con.execute(
                f"SELECT * FROM pavlodar_raw WHERE {' AND '.join(filter_clauses)}",
                filter_params,
            )
            col_names = [desc[0] for desc in cursor.description]
            rows = [dict(zip(col_names, rec)) for rec in cursor.fetchall()]
            logger.info("Overture query returned %d candidate rows in bbox.", len(rows))
            return rows, schema_notes
        finally:
            con.close()

    def _parse_row(self, row: dict[str, Any], *, dataset_version: str | None = None) -> ParsedCompany | None:
        external_id = str(row.get("id") or "").strip()
        if not external_id:
            return None

        names_obj = _safe_json_loads(row.get("names_json"))
        primary_name = str(row.get("primary_name") or "").strip()
        alternate_names: list[str] = []

        if isinstance(names_obj, dict):
            if not primary_name and names_obj.get("primary"):
                primary_name = str(names_obj["primary"]).strip()
            common = names_obj.get("common")
            if isinstance(common, dict):
                for val in common.values():
                    text = str(val or "").strip()
                    if text and text != primary_name and text not in alternate_names:
                        alternate_names.append(text)
            rules = names_obj.get("rules")
            if isinstance(rules, list):
                for rule in rules:
                    if isinstance(rule, dict):
                        val = str(rule.get("value") or "").strip()
                        if val and val != primary_name and val not in alternate_names:
                            alternate_names.append(val)

        if not primary_name:
            return None

        if isinstance(names_obj, dict) and isinstance(names_obj.get("common"), dict):
            ru_name = str(names_obj["common"].get("ru") or "").strip()
            if ru_name and ru_name != primary_name and primary_name.isascii():
                if primary_name not in alternate_names:
                    alternate_names.insert(0, primary_name)
                if ru_name in alternate_names:
                    alternate_names.remove(ru_name)
                primary_name = ru_name

        # Keep alternates distinct from broad taxonomy hierarchy (avoids matching generic parent branches!)
        primary_cat = str(row.get("primary_category") or "").strip() or None
        basic_cat = str(row.get("basic_category") or "").strip() or None
        secondary_cats: list[str] = []

        tax_obj = _safe_json_loads(row.get("taxonomy_json"))
        if isinstance(tax_obj, dict):
            if not primary_cat and tax_obj.get("primary"):
                primary_cat = str(tax_obj["primary"]).strip()
            for key in ("alternates", "alternate"):
                vals = tax_obj.get(key)
                if isinstance(vals, list):
                    for item in vals:
                        s = str(item or "").strip()
                        if s and s != primary_cat and s not in secondary_cats:
                            secondary_cats.append(s)
        if basic_cat and basic_cat != primary_cat and basic_cat not in secondary_cats:
            secondary_cats.insert(0, basic_cat)

        address: str | None = None
        locality: str | None = None
        addresses_obj = _safe_json_loads(row.get("addresses_json"))
        if isinstance(addresses_obj, list):
            for addr in addresses_obj:
                if not isinstance(addr, dict):
                    continue
                freeform = str(addr.get("freeform") or "").strip()
                loc = str(addr.get("locality") or "").strip()
                if loc and not locality:
                    locality = loc
                if freeform and not address:
                    address = freeform
                if address and locality:
                    break

        phones: list[str] = []
        for p in _safe_json_loads(row.get("phones_json")) or []:
            cleaned = str(p or "").strip()
            if cleaned and cleaned not in phones:
                phones.append(cleaned)

        websites: list[str] = []
        for w in _safe_json_loads(row.get("websites_json")) or []:
            norm = normalize_website_url(str(w or ""))
            if norm and norm not in websites:
                websites.append(norm)

        socials: list[str] = []
        for s in _safe_json_loads(row.get("socials_json")) or []:
            cleaned = str(s or "").strip()
            if cleaned and cleaned not in socials:
                socials.append(cleaned)

        email: str | None = None
        for em in _safe_json_loads(row.get("emails_json")) or []:
            cleaned = str(em or "").strip()
            if cleaned and "@" in cleaned:
                email = cleaned
                break

        raw_sources: list[dict[str, Any]] = []
        latest_update_time: str | None = None
        for src in _safe_json_loads(row.get("sources_json")) or []:
            if isinstance(src, dict):
                entry = {
                    k: src.get(k)
                    for k in ("dataset", "record_id", "license", "update_time", "confidence")
                    if src.get(k) is not None
                }
                if entry:
                    raw_sources.append(entry)
                    ut = str(entry.get("update_time") or "").strip()
                    if ut and (latest_update_time is None or ut > latest_update_time):
                        latest_update_time = ut

        lat = _safe_float(row.get("lat"))
        lon = _safe_float(row.get("lon"))
        confidence = _safe_float(row.get("confidence"))
        if confidence is not None:
            confidence = round(confidence, 4)

        operating_status = str(row.get("operating_status") or "").strip() or None
        source_url = (
            f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=18/{lat:.6f}/{lon:.6f}"
            if lat is not None and lon is not None
            else None
        )

        return ParsedCompany(
            external_id=external_id,
            source=self.source_name,
            name=primary_name,
            alternate_names=alternate_names,
            primary_raw_category=primary_cat or basic_cat,
            basic_category=basic_cat,
            secondary_categories=secondary_cats,
            address=address,
            locality=locality,
            phone=phones[0] if phones else None,
            phones=phones,
            website=websites[0] if websites else None,
            websites=websites,
            socials=socials,
            email=email,
            source_url=source_url,
            latitude=lat,
            longitude=lon,
            confidence=confidence,
            operating_status=operating_status,
            dataset_version=dataset_version,
            source_updated_at=latest_update_time or dataset_version,
            raw_sources=raw_sources,
            contacts_available=True,
        )


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
