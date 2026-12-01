"""Multi-source background search & cross-source deduplication manager.

Orchestrates free open-data collection from:
1. Overture Maps Places (primary, DuckDB + GeoParquet)
2. OpenStreetMap (secondary, Overpass API / local PBF or GeoJSON)

Strictly filters all records to Pavlodar's GeoJSON boundary, maps categories
via services.category_mapper, deduplicates both by (source, external_id) and
across sources (spatial proximity + name/phone/domain matching), and preserves
CRM status and user notes on updates.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import math
import re
from dataclasses import dataclass
from typing import Callable

import httpx
from sqlalchemy.orm import Session, sessionmaker

from config.settings import get_settings
from database.connection import SessionLocal
from database.models import Category, Company, SearchSession, WebsiteAnalysis, utcnow
from parsers.base import BaseOpenDataSource, DataSourceError, ParsedCompany
from parsers.registry import get_data_source
from services.boundary import BoundaryArea, BoundaryManager, BoundaryUnavailableError, boundary_manager
from services.category_mapper import CategoryProfile, build_category_profiles, match_category
from services.lead_scorer import apply_scoring_to_company
from services.utils import extract_domain, safe_json_str_list
from services.website_analyzer import WebsiteAnalyzer

logger = logging.getLogger(__name__)

VALID_SOURCES = ("overture", "openstreetmap")
ANALYSIS_CONCURRENCY = 5


@dataclass(slots=True)
class _CompanyIndexEntry:
    id: int
    source: str
    external_id: str
    name: str
    norm_name: str
    latitude: float | None
    longitude: float | None


def _append_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _normalize_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\s]+", " ", (name or "").lower())
    cleaned = re.sub(r"\b(тоо|ип|ооо|ао|кафе|ресторан|сто|салон|магазин|кофейня)\b", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalize_phone_digits(phone: str | None) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else ""


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


class SearchManager:
    """Orchestrates open-data Pavlodar searches, cross-source merging, and website analysis."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None = None,
        boundary_mgr: BoundaryManager | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._boundary_mgr = boundary_mgr or boundary_manager
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._stop_events: dict[int, asyncio.Event] = {}
        self._batch_analysis_task: asyncio.Task[None] | None = None
        self._batch_analysis_status: dict[str, object] = {
            "running": False,
            "total": 0,
            "completed": 0,
            "current_company": None,
        }

    def recover_interrupted_sessions(self) -> None:
        with self._session_factory() as db:
            stale = (
                db.query(SearchSession)
                .filter(SearchSession.status.in_(["running", "pending"]))
                .all()
            )
            for sess in stale:
                sess.status = "stopped"
                warnings = _load_json_list(sess.warnings_json)
                _append_unique(
                    warnings,
                    "Сессия была прервана при остановке сервера и может быть запущена повторно.",
                )
                sess.warnings_json = json.dumps(warnings, ensure_ascii=False)
                sess.finished_at = utcnow()
            if stale:
                db.commit()

    def is_running(self, session_id: int) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    async def start_search(
        self,
        *,
        category_id: int | None = None,
        custom_query: str | None = None,
        sources: list[str] | None = None,
        max_results: int = 500,
        auto_analyze: bool | None = None,
        force_refresh: bool = False,
        source_factory: Callable[[str], BaseOpenDataSource] | None = None,
        boundary_override: BoundaryArea | None = None,
    ) -> SearchSession:
        settings = get_settings()
        selected_sources = [s for s in (sources or ["overture", "openstreetmap"]) if s in VALID_SOURCES]
        if not selected_sources:
            raise ValueError("Выберите хотя бы один источник данных: Overture Maps или OpenStreetMap.")

        eff_max_results = max(1, min(5000, int(max_results)))
        eff_auto_analyze = (
            settings.analyzer_auto_analyze_on_search if auto_analyze is None else bool(auto_analyze)
        )

        with self._session_factory() as db:
            category: Category | None = None
            if category_id is not None:
                category = db.query(Category).filter(Category.id == category_id).first()
                if category is None:
                    raise ValueError(f"Категория с ID={category_id} не найдена.")

            clean_query = (custom_query or "").strip()
            if category is not None:
                category_name = category.name
                query_label = clean_query or category.search_query
            elif clean_query:
                category_name = f"Запрос: {clean_query}"
                query_label = clean_query
            else:
                category_name = "Все категории"
                query_label = "*"

            session = SearchSession(
                source="+".join(selected_sources),
                sources_json=json.dumps(selected_sources, ensure_ascii=False),
                category_id=category.id if category else None,
                category_name=category_name,
                query=query_label,
                city=settings.city_name,
                status="running",
                max_results=eff_max_results,
                page_size=len(selected_sources),
                current_page=0,
                auto_analyze=eff_auto_analyze,
                contacts_accessible=True,
                error_count=0,
            )
            db.add(session)
            db.commit()
            db.refresh(session)
            session_id = session.id

        self._launch_task(
            session_id,
            force_refresh=force_refresh,
            source_factory=source_factory,
            boundary_override=boundary_override,
        )
        return session

    async def resume_search(
        self,
        session_id: int,
        *,
        source_factory: Callable[[str], BaseOpenDataSource] | None = None,
        boundary_override: BoundaryArea | None = None,
    ) -> SearchSession:
        if self.is_running(session_id):
            with self._session_factory() as db:
                existing = db.query(SearchSession).filter(SearchSession.id == session_id).first()
                if existing is None:
                    raise ValueError("Сессия поиска не найдена.")
                return existing

        with self._session_factory() as db:
            session = db.query(SearchSession).filter(SearchSession.id == session_id).first()
            if session is None:
                raise ValueError("Сессия поиска не найдена.")
            if session.status == "completed":
                raise ValueError("Эта сессия уже полностью завершена.")
            session.status = "running"
            session.error_message = None
            session.finished_at = None
            db.commit()
            db.refresh(session)

        self._launch_task(
            session_id,
            source_factory=source_factory,
            boundary_override=boundary_override,
        )
        return session

    async def stop_search(self, session_id: int) -> SearchSession:
        event = self._stop_events.get(session_id)
        if event is not None:
            event.set()
        with self._session_factory() as db:
            session = db.query(SearchSession).filter(SearchSession.id == session_id).first()
            if session is None:
                raise ValueError("Сессия поиска не найдена.")
            if not self.is_running(session_id) and session.status == "running":
                session.status = "stopped"
                session.finished_at = utcnow()
                db.commit()
                db.refresh(session)
            return session

    def _launch_task(
        self,
        session_id: int,
        *,
        force_refresh: bool = False,
        source_factory: Callable[[str], BaseOpenDataSource] | None = None,
        boundary_override: BoundaryArea | None = None,
    ) -> None:
        stop_event = asyncio.Event()
        self._stop_events[session_id] = stop_event
        task = asyncio.create_task(
            self._run_search_loop(
                session_id,
                stop_event,
                force_refresh=force_refresh,
                source_factory=source_factory,
                boundary_override=boundary_override,
            ),
            name=f"search-session-{session_id}",
        )
        self._tasks[session_id] = task

        def _cleanup(_t: asyncio.Task[None]) -> None:
            self._tasks.pop(session_id, None)
            self._stop_events.pop(session_id, None)

        task.add_done_callback(_cleanup)

    async def _run_search_loop(
        self,
        session_id: int,
        stop_event: asyncio.Event,
        *,
        force_refresh: bool = False,
        source_factory: Callable[[str], BaseOpenDataSource] | None = None,
        boundary_override: BoundaryArea | None = None,
    ) -> None:
        settings = get_settings()
        with self._session_factory() as db:
            session = db.query(SearchSession).filter(SearchSession.id == session_id).first()
            if session is None:
                return
            sources = _load_json_list(session.sources_json) or ["overture"]
            start_source_idx = min(len(sources), max(0, session.current_page))
            category_id = session.category_id
            query = session.query
            max_results = session.max_results
            auto_analyze = session.auto_analyze
            processed_so_far = session.processed_count

            all_categories = db.query(Category).filter(Category.is_active.is_(True)).all()
            all_profiles = build_category_profiles(all_categories)
            target_profile = next((p for p in all_profiles if p.id == category_id), None)

        target_profiles = [target_profile] if target_profile else all_profiles
        custom_query = None if (target_profile or query == "*") else query

        try:
            boundary = (
                boundary_override
                if boundary_override is not None
                else await self._boundary_mgr.get_active_boundary(settings=settings, allow_fetch=True)
            )
            with self._session_factory() as db:
                s = db.query(SearchSession).filter(SearchSession.id == session_id).first()
                if s:
                    s.boundary_mode = boundary.mode
                    s.region_id = f"osm:{boundary.osm_type}/{boundary.osm_id}" if boundary.osm_id else boundary.mode
                    if boundary.warning:
                        w = _load_json_list(s.warnings_json)
                        _append_unique(w, boundary.warning)
                        s.warnings_json = json.dumps(w, ensure_ascii=False)
                    db.commit()
        except BoundaryUnavailableError as exc:
            self._mark_session(session_id, status="failed", error_message=str(exc), error_inc=1)
            return

        companies_to_analyze: list[int] = []
        versions_collected: list[str] = []
        source_errors: list[str] = []
        pending_sources = sources[start_source_idx:]

        # Fetch all selected sources concurrently for faster parsing
        async def _fetch_one_source(src_name: str):
            client = (
                source_factory(src_name)
                if source_factory is not None
                else get_data_source(src_name, settings=settings)
            )
            try:
                return src_name, await client.fetch_places(
                    boundary=boundary,
                    target_categories=target_profiles,
                    custom_query=custom_query,
                    max_results=max_results,
                    force_refresh=force_refresh,
                ), None
            except DataSourceError as exc:
                logger.error("Source %s failed in session %s: %s", src_name, session_id, exc.message)
                return src_name, None, exc.message
            except Exception as exc:
                logger.exception("Unexpected error in source %s", src_name)
                return src_name, None, str(exc)
            finally:
                await client.close()

        source_tasks = [asyncio.create_task(_fetch_one_source(sn)) for sn in pending_sources]
        completed_sources = 0

        for done_fut in asyncio.as_completed(source_tasks):
            if stop_event.is_set() or processed_so_far >= max_results:
                for pending_t in source_tasks:
                    if not pending_t.done():
                        pending_t.cancel()
                break

            src_name, fetch_res, err_msg = await done_fut
            completed_sources += 1
            idx = start_source_idx + completed_sources - 1

            if err_msg is not None or fetch_res is None:
                source_errors.append(f"{src_name}: {err_msg}")
                self._append_warning(session_id, f"Ошибка источника «{src_name}»: {err_msg}", error_inc=1)
                continue

            if fetch_res.dataset_version:
                versions_collected.append(f"{src_name}:{fetch_res.dataset_version}")

            # Filter & classify records against target categories / custom query
            matched_pairs: list[tuple[ParsedCompany, CategoryProfile | None]] = []
            for item in fetch_res.items:
                if custom_query:
                    haystack = " ".join(
                        [item.name]
                        + item.alternate_names
                        + [item.primary_raw_category or "", item.basic_category or ""]
                        + item.secondary_categories
                        + list(item.osm_tags.values())
                    ).lower()
                    if custom_query.lower() not in haystack:
                        continue
                    best_cat = match_category(
                        all_profiles,
                        name=item.name,
                        alternate_names=item.alternate_names,
                        primary_raw_category=item.primary_raw_category,
                        basic_category=item.basic_category,
                        secondary_categories=item.secondary_categories,
                        osm_tags=item.osm_tags,
                    )
                    matched_pairs.append((item, best_cat))
                else:
                    best_cat = match_category(
                        all_profiles,
                        name=item.name,
                        alternate_names=item.alternate_names,
                        primary_raw_category=item.primary_raw_category,
                        basic_category=item.basic_category,
                        secondary_categories=item.secondary_categories,
                        osm_tags=item.osm_tags,
                    )
                    if target_profile is not None:
                        if best_cat is None or best_cat.id != target_profile.id:
                            continue
                    else:
                        if best_cat is None:
                            continue
                    matched_pairs.append((item, best_cat))

            remaining = max(0, max_results - processed_so_far)
            slice_pairs = matched_pairs[:remaining]

            created_inc = 0
            updated_inc = 0
            merged_inc = 0
            skipped_inc = 0

            with self._session_factory() as db:
                # Memory-light deduplication index: load only scalar columns instead of full ORM objects
                raw_index_rows = (
                    db.query(
                        Company.id,
                        Company.source,
                        Company.external_id,
                        Company.name,
                        Company.phone,
                        Company.website,
                        Company.latitude,
                        Company.longitude,
                    ).all()
                )
                index_entries: list[_CompanyIndexEntry] = []
                by_ext: dict[tuple[str, str], _CompanyIndexEntry] = {}
                by_phone: dict[str, list[_CompanyIndexEntry]] = {}
                by_domain: dict[str, list[_CompanyIndexEntry]] = {}

                for cid, src, ext_id, cname, cphone, csite, clat, clon in raw_index_rows:
                    entry = _CompanyIndexEntry(
                        id=cid,
                        source=src,
                        external_id=ext_id,
                        name=cname,
                        norm_name=_normalize_name(cname),
                        latitude=clat,
                        longitude=clon,
                    )
                    index_entries.append(entry)
                    by_ext[(src, ext_id)] = entry
                    p = _normalize_phone_digits(cphone)
                    if p:
                        by_phone.setdefault(p, []).append(entry)
                    d = extract_domain(csite)
                    if d:
                        by_domain.setdefault(d, []).append(entry)

                for parsed, cat_profile in slice_pairs:
                    if stop_event.is_set():
                        break
                    cat_id_val = cat_profile.id if cat_profile else category_id
                    cat_name_val = cat_profile.name if cat_profile else (
                        target_profile.name if target_profile else "Другие локальные услуги"
                    )

                    company, outcome = self._upsert_or_merge(
                        db,
                        parsed=parsed,
                        category_id=cat_id_val,
                        category_name=cat_name_val,
                        by_ext=by_ext,
                        by_phone=by_phone,
                        by_domain=by_domain,
                        index_entries=index_entries,
                    )
                    if outcome == "created":
                        created_inc += 1
                    elif outcome == "merged":
                        merged_inc += 1
                    elif outcome == "updated":
                        updated_inc += 1
                    else:
                        skipped_inc += 1

                    if auto_analyze and company.website and company.last_analyzed_at is None:
                        companies_to_analyze.append(company.id)

                s = db.query(SearchSession).filter(SearchSession.id == session_id).first()
                if s:
                    s.current_page = idx + 1
                    s.total_available = (s.total_available or 0) + len(matched_pairs)
                    s.processed_count += len(slice_pairs)
                    s.created_count += created_inc
                    s.updated_count += updated_inc
                    s.merged_count += merged_inc
                    s.skipped_duplicates += skipped_inc
                    if versions_collected:
                        s.dataset_version = " | ".join(versions_collected)
                    warnings = _load_json_list(s.warnings_json)
                    for w in fetch_res.warnings:
                        _append_unique(warnings, w)
                    s.warnings_json = json.dumps(warnings, ensure_ascii=False)
                    processed_so_far = s.processed_count
                db.commit()

        # If ALL selected sources failed with errors and nothing was processed, mark failed
        if len(source_errors) == len(sources) - start_source_idx and processed_so_far == 0 and source_errors:
            self._mark_session(session_id, status="failed", error_message=" ; ".join(source_errors))
            return

        if auto_analyze and companies_to_analyze and not stop_event.is_set():
            await self._analyze_ids_concurrently(companies_to_analyze, stop_event=stop_event)

        if stop_event.is_set():
            self._mark_session(session_id, status="stopped")
        else:
            self._mark_session(session_id, status="completed")

    async def _analyze_ids_concurrently(
        self,
        company_ids: list[int],
        *,
        stop_event: asyncio.Event | None = None,
        on_progress: Callable[[int, str | None], None] | None = None,
    ) -> None:
        """Analyze multiple company websites concurrently (bounded semaphore + shared HTTP pool)."""
        settings = get_settings()
        sem = asyncio.Semaphore(ANALYSIS_CONCURRENCY)
        completed_count = 0

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.analyzer_timeout_sec),
            follow_redirects=True,
            max_redirects=6,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        ) as shared_http:
            analyzer = WebsiteAnalyzer(
                timeout_sec=settings.analyzer_timeout_sec,
                use_lighthouse=settings.analyzer_use_lighthouse,
                lighthouse_timeout_sec=settings.analyzer_lighthouse_timeout_sec,
                client=shared_http,
            )

            async def _run_one(cid: int) -> None:
                nonlocal completed_count
                if stop_event is not None and stop_event.is_set():
                    return
                async with sem:
                    if stop_event is not None and stop_event.is_set():
                        return
                    try:
                        await self.analyze_company_by_id(cid, analyzer=analyzer)
                    except Exception as exc:
                        logger.warning("Website analysis failed for company_id=%s: %s", cid, exc)
                    completed_count += 1
                    if on_progress is not None:
                        on_progress(completed_count, None)

            await asyncio.gather(*(_run_one(cid) for cid in company_ids))

    def _upsert_or_merge(
        self,
        db: Session,
        *,
        parsed: ParsedCompany,
        category_id: int | None,
        category_name: str,
        by_ext: dict[tuple[str, str], _CompanyIndexEntry],
        by_phone: dict[str, list[_CompanyIndexEntry]],
        by_domain: dict[str, list[_CompanyIndexEntry]],
        index_entries: list[_CompanyIndexEntry],
    ) -> tuple[Company, str]:
        """Deduplicate by (source, external_id) AND cross-source entity matching."""
        # 1. Exact same source + external_id
        ext_entry = by_ext.get((parsed.source, parsed.external_id))
        if ext_entry is not None:
            existing = db.query(Company).filter(Company.id == ext_entry.id).first()
            if existing is not None:
                changed = self._enrich_existing(existing, parsed, is_cross_source=False)
                if changed:
                    db.flush()
                    return existing, "updated"
                return existing, "skipped"

        # 2. Cross-source duplicate check (e.g., OSM matching an Overture company)
        cross_entry = self._find_cross_source_match(
            parsed,
            by_phone=by_phone,
            by_domain=by_domain,
            index_entries=index_entries,
        )
        if cross_entry is not None:
            cross_match = db.query(Company).filter(Company.id == cross_entry.id).first()
            if cross_match is not None:
                self._enrich_existing(cross_match, parsed, is_cross_source=True)
                db.flush()
                return cross_match, "merged"

        # 3. Brand new company
        rubrics = [c for c in ([parsed.primary_raw_category] + parsed.secondary_categories) if c]
        company = Company(
            external_id=parsed.external_id,
            source=parsed.source,
            merged_sources_json=json.dumps([parsed.source], ensure_ascii=False),
            name=parsed.name,
            alternate_names_json=json.dumps(parsed.alternate_names, ensure_ascii=False),
            category_id=category_id,
            category_name=category_name,
            primary_raw_category=parsed.primary_raw_category,
            secondary_categories_json=json.dumps(parsed.secondary_categories, ensure_ascii=False),
            rubrics_json=json.dumps(rubrics, ensure_ascii=False),
            address=parsed.address,
            locality=parsed.locality,
            phone=parsed.phone,
            phones_json=json.dumps(parsed.phones, ensure_ascii=False),
            website=parsed.website,
            websites_json=json.dumps(parsed.websites, ensure_ascii=False),
            socials_json=json.dumps(parsed.socials, ensure_ascii=False),
            email=parsed.email,
            source_url=parsed.source_url,
            latitude=parsed.latitude,
            longitude=parsed.longitude,
            confidence=parsed.confidence,
            operating_status=parsed.operating_status,
            dataset_version=parsed.dataset_version,
            source_updated_at=parsed.source_updated_at,
            raw_sources_json=json.dumps(parsed.raw_sources, ensure_ascii=False),
            contacts_available=parsed.contacts_available,
            crm_status="new",
            notes="",
        )
        apply_scoring_to_company(company, latest_analysis=None)
        db.add(company)
        db.flush()

        new_entry = _CompanyIndexEntry(
            id=company.id,
            source=company.source,
            external_id=company.external_id,
            name=company.name,
            norm_name=_normalize_name(company.name),
            latitude=company.latitude,
            longitude=company.longitude,
        )
        by_ext[(company.source, company.external_id)] = new_entry
        index_entries.append(new_entry)
        p_norm = _normalize_phone_digits(company.phone)
        if p_norm:
            by_phone.setdefault(p_norm, []).append(new_entry)
        d_norm = extract_domain(company.website)
        if d_norm:
            by_domain.setdefault(d_norm, []).append(new_entry)

        return company, "created"

    def _find_cross_source_match(
        self,
        parsed: ParsedCompany,
        *,
        by_phone: dict[str, list[_CompanyIndexEntry]],
        by_domain: dict[str, list[_CompanyIndexEntry]],
        index_entries: list[_CompanyIndexEntry],
    ) -> _CompanyIndexEntry | None:
        p_norm = _normalize_phone_digits(parsed.phone)
        if p_norm and p_norm in by_phone:
            for cand in by_phone[p_norm]:
                if cand.source == parsed.source:
                    continue
                if _is_within_distance(cand, parsed, 500.0):
                    return cand

        d_norm = extract_domain(parsed.website)
        if d_norm and d_norm in by_domain and not any(
            s in d_norm for s in ("instagram.com", "vk.com", "t.me", "wa.me", "facebook.com", "taplink")
        ):
            for cand in by_domain[d_norm]:
                if cand.source != parsed.source:
                    return cand

        if parsed.latitude is None or parsed.longitude is None:
            return None
        norm_new = _normalize_name(parsed.name)
        if len(norm_new) < 3:
            return None

        for cand in index_entries:
            if cand.source == parsed.source:
                continue
            if cand.latitude is None or cand.longitude is None:
                continue
            if abs(cand.latitude - parsed.latitude) > 0.0012 or abs(cand.longitude - parsed.longitude) > 0.002:
                continue
            dist = _haversine_meters(cand.latitude, cand.longitude, parsed.latitude, parsed.longitude)
            if dist > 85.0:
                continue
            if not cand.norm_name:
                continue
            ratio = difflib.SequenceMatcher(None, norm_new, cand.norm_name).ratio()
            if ratio >= 0.80 or (len(norm_new) >= 5 and (norm_new in cand.norm_name or cand.norm_name in norm_new)):
                return cand
        return None

    def _enrich_existing(self, existing: Company, parsed: ParsedCompany, *, is_cross_source: bool) -> bool:
        """Merge fresh fields into an existing company without overwriting CRM status or user notes."""
        changed = False

        merged_sources = _load_json_list(existing.merged_sources_json) or [existing.source]
        if parsed.source not in merged_sources:
            merged_sources.append(parsed.source)
            existing.merged_sources_json = json.dumps(merged_sources, ensure_ascii=False)
            changed = True

        # Merge alternate names
        alt_names = _load_json_list(existing.alternate_names_json)
        for nm in ([parsed.name] if is_cross_source and parsed.name != existing.name else []) + parsed.alternate_names:
            if nm and nm != existing.name and nm not in alt_names:
                alt_names.append(nm)
                changed = True
        existing.alternate_names_json = json.dumps(alt_names, ensure_ascii=False)

        if parsed.address and not existing.address:
            existing.address = parsed.address
            changed = True
        if parsed.locality and not existing.locality:
            existing.locality = parsed.locality
            changed = True
        if parsed.phone and not existing.phone:
            existing.phone = parsed.phone
            changed = True
        if parsed.phones:
            phones = _load_json_list(existing.phones_json)
            for p in parsed.phones:
                if p not in phones:
                    phones.append(p)
                    changed = True
            existing.phones_json = json.dumps(phones, ensure_ascii=False)

        if parsed.website and not existing.website:
            existing.website = parsed.website
            changed = True
        if parsed.websites:
            websites = _load_json_list(existing.websites_json)
            for w in parsed.websites:
                if w not in websites:
                    websites.append(w)
                    changed = True
            existing.websites_json = json.dumps(websites, ensure_ascii=False)

        if parsed.socials:
            socials = _load_json_list(existing.socials_json)
            for s in parsed.socials:
                if s not in socials:
                    socials.append(s)
                    changed = True
            existing.socials_json = json.dumps(socials, ensure_ascii=False)

        if parsed.email and not existing.email:
            existing.email = parsed.email
            changed = True

        if parsed.confidence is not None and existing.confidence is None:
            existing.confidence = parsed.confidence
            changed = True

        if parsed.operating_status and not existing.operating_status:
            existing.operating_status = parsed.operating_status
            changed = True

        if parsed.dataset_version and parsed.dataset_version != existing.dataset_version:
            existing.dataset_version = parsed.dataset_version
            changed = True

        if parsed.source_updated_at and (
            not existing.source_updated_at or parsed.source_updated_at > existing.source_updated_at
        ):
            existing.source_updated_at = parsed.source_updated_at
            changed = True

        if parsed.source_url and (not existing.source_url or parsed.source == "openstreetmap"):
            existing.source_url = parsed.source_url
            changed = True

        # Merge raw_sources provenance
        if parsed.raw_sources:
            try:
                cur_raw = json.loads(existing.raw_sources_json or "[]")
                if not isinstance(cur_raw, list):
                    cur_raw = []
            except ValueError:
                cur_raw = []
            for entry in parsed.raw_sources:
                if entry not in cur_raw:
                    cur_raw.append(entry)
                    changed = True
            existing.raw_sources_json = json.dumps(cur_raw, ensure_ascii=False)

        if changed:
            latest_analysis = existing.analyses[0] if existing.analyses else None
            apply_scoring_to_company(existing, latest_analysis=latest_analysis)
            existing.updated_at = utcnow()
        return changed

    async def analyze_company_by_id(
        self,
        company_id: int,
        *,
        analyzer: WebsiteAnalyzer | None = None,
    ) -> WebsiteAnalysis | None:
        settings = get_settings()
        active_analyzer = analyzer or WebsiteAnalyzer(
            timeout_sec=settings.analyzer_timeout_sec,
            use_lighthouse=settings.analyzer_use_lighthouse,
            lighthouse_timeout_sec=settings.analyzer_lighthouse_timeout_sec,
        )

        with self._session_factory() as db:
            company = db.query(Company).filter(Company.id == company_id).first()
            if company is None:
                raise ValueError(f"Компания ID={company_id} не найдена.")
            website_url = (company.website or "").strip()

            if not website_url:
                apply_scoring_to_company(company, latest_analysis=None)
                company.last_analyzed_at = utcnow()
                company.updated_at = utcnow()
                db.commit()
                return None

        analysis_result = await active_analyzer.analyze(website_url)

        with self._session_factory() as db:
            company = db.query(Company).filter(Company.id == company_id).first()
            if company is None:
                return None

            record = WebsiteAnalysis(
                company_id=company.id,
                url_checked=analysis_result.url_checked,
                final_url=analysis_result.final_url,
                is_reachable=analysis_result.is_reachable,
                http_status=analysis_result.http_status,
                error_message=analysis_result.error_message,
                uses_https=analysis_result.uses_https,
                response_time_ms=analysis_result.response_time_ms,
                page_size_kb=analysis_result.page_size_kb,
                has_viewport_meta=analysis_result.has_viewport_meta,
                has_responsive_css=analysis_result.has_responsive_css,
                mobile_friendly=analysis_result.mobile_friendly,
                has_title=analysis_result.has_title,
                page_title=analysis_result.page_title,
                has_main_sections=analysis_result.has_main_sections,
                detected_sections_json=json.dumps(analysis_result.detected_sections, ensure_ascii=False),
                navigation_score=analysis_result.navigation_score,
                navigation_details=analysis_result.navigation_details,
                has_contacts=analysis_result.has_contacts,
                detected_contacts_json=json.dumps(analysis_result.detected_contacts, ensure_ascii=False),
                is_social_or_directory_only=analysis_result.is_social_or_directory_only,
                lighthouse_used=analysis_result.lighthouse_used,
                lighthouse_performance=analysis_result.lighthouse_performance,
                lighthouse_mobile_score=analysis_result.lighthouse_mobile_score,
                lighthouse_accessibility=analysis_result.lighthouse_accessibility,
                lighthouse_seo=analysis_result.lighthouse_seo,
                lighthouse_error=analysis_result.lighthouse_error,
                quality_summary=analysis_result.quality_summary,
                checked_at=utcnow(),
            )
            db.add(record)
            db.flush()

            apply_scoring_to_company(company, latest_analysis=record)
            company.last_analyzed_at = record.checked_at
            company.updated_at = utcnow()
            db.commit()
            db.refresh(record)
            return record

    async def start_batch_analysis(
        self, company_ids: list[int] | None = None, only_unanalyzed: bool = True
    ) -> dict[str, object]:
        if self._batch_analysis_task and not self._batch_analysis_task.done():
            return dict(self._batch_analysis_status)

        with self._session_factory() as db:
            q = db.query(Company.id, Company.name).filter(
                Company.website.isnot(None), Company.website != ""
            )
            if company_ids:
                q = q.filter(Company.id.in_(company_ids))
            elif only_unanalyzed:
                q = q.filter(Company.last_analyzed_at.is_(None))
            targets = q.all()

        if not targets:
            self._batch_analysis_status = {
                "running": False,
                "total": 0,
                "completed": 0,
                "current_company": None,
            }
            return dict(self._batch_analysis_status)

        self._batch_analysis_status = {
            "running": True,
            "total": len(targets),
            "completed": 0,
            "current_company": targets[0][1],
        }

        async def _worker() -> None:
            target_ids = [cid for cid, _ in targets]

            def _on_progress(done: int, cname: str | None) -> None:
                self._batch_analysis_status["completed"] = done
                if cname:
                    self._batch_analysis_status["current_company"] = cname

            try:
                await self._analyze_ids_concurrently(target_ids, on_progress=_on_progress)
            finally:
                self._batch_analysis_status["running"] = False
                self._batch_analysis_status["current_company"] = None

        self._batch_analysis_task = asyncio.create_task(_worker(), name="batch-website-analysis")
        return dict(self._batch_analysis_status)

    def get_batch_analysis_status(self) -> dict[str, object]:
        return dict(self._batch_analysis_status)

    def _mark_session(
        self,
        session_id: int,
        *,
        status: str,
        error_message: str | None = None,
        error_inc: int = 0,
    ) -> None:
        with self._session_factory() as db:
            s = db.query(SearchSession).filter(SearchSession.id == session_id).first()
            if s:
                s.status = status
                if error_message is not None:
                    s.error_message = error_message
                if error_inc:
                    s.error_count = (s.error_count or 0) + error_inc
                s.finished_at = utcnow()
                db.commit()

    def _append_warning(self, session_id: int, warning: str, *, error_inc: int = 0) -> None:
        with self._session_factory() as db:
            s = db.query(SearchSession).filter(SearchSession.id == session_id).first()
            if s:
                warnings = _load_json_list(s.warnings_json)
                _append_unique(warnings, warning)
                s.warnings_json = json.dumps(warnings, ensure_ascii=False)
                if error_inc:
                    s.error_count = (s.error_count or 0) + error_inc
                db.commit()

    def deduplicate_database(self, db: Session) -> dict[str, int]:
        """Find and merge duplicate records across stored companies without data loss."""
        rows = db.query(Company).order_by(Company.lead_score.desc(), Company.id.asc()).all()
        kept: list[tuple[Company, str, str, str]] = []
        removed = 0

        for comp in rows:
            norm_name = _normalize_name(comp.name)
            norm_phone = _normalize_phone_digits(comp.phone)
            norm_domain = extract_domain(comp.website)

            dup_target: Company | None = None
            for target, t_name, t_phone, t_domain in kept:
                if norm_phone and t_phone and norm_phone == t_phone:
                    if (
                        comp.latitude is None
                        or target.latitude is None
                        or _haversine_meters(comp.latitude, comp.longitude or 0.0, target.latitude, target.longitude or 0.0) <= 500.0
                    ):
                        dup_target = target
                        break
                if norm_domain and t_domain and norm_domain == t_domain and not any(
                    s in norm_domain for s in ("instagram.com", "vk.com", "t.me", "wa.me", "facebook.com", "taplink")
                ):
                    dup_target = target
                    break
                if (
                    norm_name
                    and len(norm_name) >= 3
                    and t_name
                    and comp.latitude is not None
                    and comp.longitude is not None
                    and target.latitude is not None
                    and target.longitude is not None
                    and abs(comp.latitude - target.latitude) <= 0.0012
                    and abs(comp.longitude - target.longitude) <= 0.002
                    and _haversine_meters(comp.latitude, comp.longitude, target.latitude, target.longitude) <= 85.0
                ):
                    ratio = difflib.SequenceMatcher(None, norm_name, t_name).ratio()
                    if ratio >= 0.82:
                        dup_target = target
                        break

            if dup_target is not None:
                # Merge missing fields into dup_target before removing duplicate
                if comp.phone and not dup_target.phone:
                    dup_target.phone = comp.phone
                if comp.website and not dup_target.website:
                    dup_target.website = comp.website
                if comp.email and not dup_target.email:
                    dup_target.email = comp.email
                if comp.address and not dup_target.address:
                    dup_target.address = comp.address
                merged_src = _load_json_list(dup_target.merged_sources_json) or [dup_target.source]
                for s in (_load_json_list(comp.merged_sources_json) or [comp.source]):
                    if s not in merged_src:
                        merged_src.append(s)
                dup_target.merged_sources_json = json.dumps(merged_src, ensure_ascii=False)
                apply_scoring_to_company(dup_target, latest_analysis=dup_target.analyses[0] if dup_target.analyses else None)
                db.delete(comp)
                removed += 1
            else:
                kept.append((comp, norm_name, norm_phone, norm_domain))

        if removed:
            db.commit()
        return {"checked": len(rows), "removed": removed, "remaining": len(kept)}


def _is_within_distance(c: _CompanyIndexEntry, p: ParsedCompany, max_meters: float) -> bool:
    if c.latitude is None or c.longitude is None or p.latitude is None or p.longitude is None:
        return True
    return _haversine_meters(c.latitude, c.longitude, p.latitude, p.longitude) <= max_meters


def _load_json_list(raw: str | None) -> list[str]:
    return safe_json_str_list(raw)


search_manager = SearchManager()
