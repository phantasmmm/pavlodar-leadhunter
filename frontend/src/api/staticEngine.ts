import type {
  AppSettings,
  BatchAnalysisStatus,
  BoundaryStatus,
  Category,
  CompanyDetail,
  OvertureCheckResult,
  PaginatedCompanies,
  ScoreReason,
  SearchSession,
  WebsiteStatus,
} from '../types';
import { triggerClientExport } from './staticExport';

interface SnapshotFile {
  generated_at: string;
  dataset_version: string | null;
  city: string;
  boundary: BoundaryStatus;
  categories: Category[];
  items: CompanyDetail[];
}

const STORAGE_KEYS = {
  initialized: 'lh_static_initialized_v1',
  records: 'lh_static_records_v1',
  categories: 'lh_static_categories_v1',
  sessions: 'lh_static_sessions_v1',
  settings: 'lh_static_settings_v1',
};

const DEFAULT_OVERPASS_MIRRORS = [
  'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
  'https://overpass.private.coffee/api/interpreter',
  'https://overpass-api.de/api/interpreter',
];

const WEBSITE_STATUS_LABELS: Record<WebsiteStatus, string> = {
  no_website: 'Нет сайта',
  needs_review: 'Требует проверки',
  unreachable: 'Недоступен',
  modern_working: 'Работает',
  contacts_unavailable: 'Нет контактов',
};

let cachedSnapshot: SnapshotFile | null = null;
let snapshotPromise: Promise<SnapshotFile> | null = null;
let activeAbortController: AbortController | null = null;
let activeSessionId: number | null = null;

function safeReadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function safeWriteJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore quota errors
  }
}

async function loadSnapshot(): Promise<SnapshotFile> {
  if (cachedSnapshot) return cachedSnapshot;
  if (!snapshotPromise) {
    const base = (import.meta.env.BASE_URL || '/').replace(/\/?$/, '/');
    snapshotPromise = fetch(`${base}snapshot.json`)
      .then(async (res) => {
        if (!res.ok) {
          throw new Error(`Не удалось загрузить snapshot.json (HTTP ${res.status})`);
        }
        const data = (await res.json()) as SnapshotFile;
        cachedSnapshot = data;
        return data;
      })
      .catch((err) => {
        snapshotPromise = null;
        throw err;
      });
  }
  return snapshotPromise;
}

async function ensureInitialized(): Promise<void> {
  const snap = await loadSnapshot();
  if (localStorage.getItem(STORAGE_KEYS.initialized) === '1') {
    return;
  }

  // Seed initial state with real matched Pavlodar Overture Maps records
  const matchedRecords = snap.items.filter((r) => r.category_id !== null);
  const nowIso = snap.generated_at || new Date().toISOString();

  const initialSession: SearchSession = {
    id: 1,
    source: 'overture',
    sources: ['overture'],
    dataset_version: snap.dataset_version,
    boundary_mode: snap.boundary?.mode || 'admin_polygon',
    category_id: null,
    category_name: 'Все категории',
    query: 'Все категории',
    city: snap.city || 'Павлодар',
    status: 'completed',
    is_live_running: false,
    max_results: matchedRecords.length,
    current_page: 1,
    total_available: matchedRecords.length,
    processed_count: matchedRecords.length,
    created_count: matchedRecords.length,
    updated_count: 0,
    merged_count: 0,
    skipped_duplicates: 0,
    error_count: 0,
    auto_analyze: false,
    error_message: null,
    warnings: [],
    started_at: nowIso,
    finished_at: nowIso,
  };

  const defaultSettings: AppSettings = {
    city_name: snap.city || 'Павлодар',
    country_name: 'Казахстан',
    overture_stac_url: 'https://stac.overturemaps.org/catalog.json',
    overture_cloud_provider: 's3',
    overture_min_confidence: 0,
    overture_include_closed: false,
    overture_timeout_sec: 120,
    overpass_url: DEFAULT_OVERPASS_MIRRORS[0],
    overpass_timeout_sec: 25,
    overpass_request_delay_sec: 1,
    osm_local_file: '',
    custom_bbox: snap.boundary?.bbox ? snap.boundary.bbox.join(',') : '76.86,52.1932,77.2048,52.4504',
    use_custom_bbox: false,
    boundary: snap.boundary,
    analyzer_timeout_sec: 12,
    analyzer_use_lighthouse: false,
    analyzer_auto_analyze_on_search: false,
    lighthouse_available: false,
    lighthouse_status_message: 'Доступно в локальной версии (start.bat)',
  };

  safeWriteJson(STORAGE_KEYS.records, matchedRecords);
  safeWriteJson(STORAGE_KEYS.categories, snap.categories);
  safeWriteJson(STORAGE_KEYS.sessions, [initialSession]);
  safeWriteJson(STORAGE_KEYS.settings, defaultSettings);
  localStorage.setItem(STORAGE_KEYS.initialized, '1');
}

function getRecords(): CompanyDetail[] {
  return safeReadJson<CompanyDetail[]>(STORAGE_KEYS.records, []);
}

function saveRecords(records: CompanyDetail[]): void {
  safeWriteJson(STORAGE_KEYS.records, records);
  // Keep category counts in sync
  const cats = getCategoriesRaw();
  if (cats.length > 0) {
    const counts = new Map<number, number>();
    for (const r of records) {
      if (r.category_id !== null) {
        counts.set(r.category_id, (counts.get(r.category_id) || 0) + 1);
      }
    }
    const updated = cats.map((c) => ({ ...c, company_count: counts.get(c.id) || 0 }));
    safeWriteJson(STORAGE_KEYS.categories, updated);
  }
}

function getCategoriesRaw(): Category[] {
  return safeReadJson<Category[]>(STORAGE_KEYS.categories, []);
}

function getSessionsRaw(): SearchSession[] {
  return safeReadJson<SearchSession[]>(STORAGE_KEYS.sessions, []);
}

function saveSessions(sessions: SearchSession[]): void {
  safeWriteJson(STORAGE_KEYS.sessions, sessions.slice(0, 30));
}

function getSettingsRaw(): AppSettings {
  const s = safeReadJson<AppSettings | null>(STORAGE_KEYS.settings, null);
  if (s) return s;
  return {
    city_name: 'Павлодар',
    country_name: 'Казахстан',
    overture_stac_url: 'https://stac.overturemaps.org/catalog.json',
    overture_cloud_provider: 's3',
    overture_min_confidence: 0,
    overture_include_closed: false,
    overture_timeout_sec: 120,
    overpass_url: DEFAULT_OVERPASS_MIRRORS[0],
    overpass_timeout_sec: 25,
    overpass_request_delay_sec: 1,
    osm_local_file: '',
    custom_bbox: '76.86,52.1932,77.2048,52.4504',
    use_custom_bbox: false,
    boundary: {
      available: true,
      city: 'Павлодар',
      mode: 'admin_polygon',
      is_exact_admin_boundary: true,
      display_name: 'Павлодар, Казахстан',
      source: 'nominatim_osm',
      osm_type: 'relation',
      osm_id: '2528551',
      bbox: [76.86, 52.1932, 77.2048, 52.4504],
      area_km2: 313.8,
      fetched_at: new Date().toISOString(),
      warning: null,
    },
    analyzer_timeout_sec: 12,
    analyzer_use_lighthouse: false,
    analyzer_auto_analyze_on_search: false,
    lighthouse_available: false,
    lighthouse_status_message: 'Доступно в локальной версии (start.bat)',
  };
}

function normalizeName(name: string): string {
  return name
    .toLowerCase()
    .replace(/[«»"'`.,()[\]{}\-_/\\]+/g, ' ')
    .replace(/\b(ооо|тоо|ип|ао|кх|чп|ltd|llc)\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function normalizePhone(phone: string | null | undefined): string {
  if (!phone) return '';
  const digits = phone.replace(/\D/g, '');
  if (digits.length === 11 && (digits.startsWith('7') || digits.startsWith('8'))) {
    return '7' + digits.slice(1);
  }
  return digits;
}

function extractDomain(url: string | null | undefined): string {
  if (!url) return '';
  try {
    const normalized = /^https?:\/\//i.test(url) ? url : `https://${url}`;
    return new URL(normalized).hostname.replace(/^www\./, '').toLowerCase();
  } catch {
    return '';
  }
}

function haversineMeters(
  lat1: number | null,
  lon1: number | null,
  lat2: number | null,
  lon2: number | null,
): number {
  if (lat1 === null || lon1 === null || lat2 === null || lon2 === null) return Infinity;
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function computeScore(rec: {
  website: string | null;
  phone: string | null;
  socials: string[];
  confidence: number | null;
  operating_status: string | null;
}): {
  website_status: WebsiteStatus;
  website_status_label: string;
  lead_score: number;
  lead_priority: 'high' | 'medium' | 'low';
  score_reasons: ScoreReason[];
} {
  const reasons: ScoreReason[] = [];
  let score = 0;
  let websiteStatus: WebsiteStatus = 'needs_review';

  if (!rec.website) {
    websiteStatus = 'no_website';
    score += 55;
    reasons.push({
      code: 'no_website',
      label: 'Нет сайта',
      points: 55,
      detail: 'У организации не указан веб-сайт в открытых источниках',
    });
  } else {
    websiteStatus = 'needs_review';
    score += 15;
    reasons.push({
      code: 'has_website',
      label: 'Сайт указан',
      points: 15,
      detail: 'Требуется проверка качества сайта в локальном режиме',
    });
  }

  if (rec.phone) {
    score += 15;
    reasons.push({
      code: 'has_phone',
      label: 'Есть телефон',
      points: 15,
      detail: 'Можно связаться напрямую',
    });
  }

  if (rec.socials && rec.socials.length > 0) {
    score += 10;
    reasons.push({
      code: 'has_socials',
      label: 'Активные соцсети',
      points: 10,
      detail: 'Бизнес ведёт соцсети, но может нуждаться в полноценном сайте',
    });
  }

  if (rec.confidence !== null && rec.confidence >= 0.7) {
    score += 10;
    reasons.push({
      code: 'high_confidence',
      label: 'Высокая достоверность',
      points: 10,
      detail: `Confidence ${Math.round(rec.confidence * 100)}%`,
    });
  }

  if (rec.operating_status === 'closed') {
    score = Math.max(0, score - 50);
  }

  score = Math.min(100, Math.max(0, score));
  const priority: 'high' | 'medium' | 'low' = score >= 70 ? 'high' : score >= 40 ? 'medium' : 'low';

  return {
    website_status: websiteStatus,
    website_status_label: WEBSITE_STATUS_LABELS[websiteStatus],
    lead_score: score,
    lead_priority: priority,
    score_reasons: reasons,
  };
}

function osmSelectorMatches(selector: string, tags: Record<string, string>): boolean {
  const parts = selector
    .split('|')
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) return false;
  for (const part of parts) {
    if (!part.includes('=')) {
      if (!(part in tags)) return false;
      continue;
    }
    const [k, expectedRaw] = part.split('=', 2);
    const key = k.trim();
    const expected = expectedRaw.trim().toLowerCase();
    const actual = String(tags[key] || '')
      .trim()
      .toLowerCase();
    if (!actual) return false;
    const vals = actual.split(';').map((v) => v.trim());
    if (expected !== '*' && !vals.includes(expected) && !actual.includes(expected)) {
      return false;
    }
  }
  return true;
}

function matchOsmCategory(
  categories: Category[],
  name: string,
  tags: Record<string, string>,
): Category | null {
  let best: Category | null = null;
  let bestScore = 0;
  const nameLower = name.toLowerCase();

  for (const cat of categories) {
    if (!cat.is_active) continue;
    let score = 0;
    for (const sel of cat.osm_tags || []) {
      if (osmSelectorMatches(sel, tags)) {
        score += 40;
        break;
      }
    }
    for (const kw of cat.keywords || []) {
      if (kw && nameLower.includes(kw.toLowerCase())) {
        score += 15;
        break;
      }
    }
    if (score > bestScore) {
      bestScore = score;
      best = cat;
    }
  }
  return best;
}

interface OverpassElement {
  type: 'node' | 'way' | 'relation';
  id: number;
  lat?: number;
  lon?: number;
  center?: { lat: number; lon: number };
  tags?: Record<string, string>;
}

async function fetchLiveOverpass(
  settings: AppSettings,
  categories: Category[],
  selectedCategory: Category | null,
  customQuery: string | null,
  maxResults: number,
  signal: AbortSignal,
): Promise<CompanyDetail[]> {
  const bbox = settings.boundary?.bbox || [76.86, 52.1932, 77.2048, 52.4504];
  // Overpass order: south,west,north,east
  const bboxStr = `${bbox[1]},${bbox[0]},${bbox[3]},${bbox[2]}`;

  const clauses: string[] = [];
  if (customQuery && customQuery.trim()) {
    const escaped = customQuery.trim().replace(/["\\]/g, '');
    clauses.push(`nwr["name"~"${escaped}",i](${bboxStr});`);
  } else {
    const targetCats = selectedCategory ? [selectedCategory] : categories.filter((c) => c.is_active);
    const seen = new Set<string>();
    for (const cat of targetCats) {
      for (const sel of cat.osm_tags || []) {
        const parts = sel
          .split('|')
          .map((p) => p.trim())
          .filter(Boolean);
        const filterStr = parts
          .map((p) => {
            if (!p.includes('=')) return `["${p}"]`;
            const [k, v] = p.split('=', 2);
            return v === '*' ? `["${k}"]` : `["${k}"="${v}"]`;
          })
          .join('');
        if (filterStr && !seen.has(filterStr)) {
          seen.add(filterStr);
          clauses.push(`nwr${filterStr}["name"](${bboxStr});`);
        }
      }
    }
  }

  if (clauses.length === 0) return [];

  const ql = `[out:json][timeout:25];(${clauses.join('')});out center tags ${Math.min(maxResults * 2, 1500)};`;
  const mirrors = Array.from(
    new Set([settings.overpass_url, ...DEFAULT_OVERPASS_MIRRORS].filter((u) => /^https?:\/\//i.test(u))),
  );

  let data: { elements?: OverpassElement[] } | null = null;
  let lastErr: Error | null = null;

  for (const url of mirrors) {
    if (signal.aborted) throw new Error('Парсинг остановлен пользователем');
    try {
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' },
        body: `data=${encodeURIComponent(ql)}`,
        signal,
      });
      if (!res.ok) {
        lastErr = new Error(`Overpass ${url}: HTTP ${res.status}`);
        continue;
      }
      data = (await res.json()) as { elements?: OverpassElement[] };
      break;
    } catch (e) {
      if (signal.aborted) throw new Error('Парсинг остановлен пользователем');
      lastErr = e instanceof Error ? e : new Error(String(e));
    }
  }

  if (!data) {
    throw lastErr || new Error('Все зеркала Overpass API временно недоступны.');
  }

  const nowIso = new Date().toISOString();
  const out: CompanyDetail[] = [];

  for (const el of data.elements || []) {
    const tags = el.tags || {};
    const name = (tags.name || tags['name:ru'] || '').trim();
    if (!name) continue;

    const lat = el.lat ?? el.center?.lat ?? null;
    const lon = el.lon ?? el.center?.lon ?? null;
    const matched = selectedCategory || matchOsmCategory(categories, name, tags);

    const phone = tags['contact:phone'] || tags.phone || null;
    const website = tags['contact:website'] || tags.website || tags.url || null;
    const email = tags['contact:email'] || tags.email || null;
    const socials = [
      tags['contact:instagram'],
      tags['contact:vk'],
      tags['contact:telegram'],
      tags['contact:whatsapp'],
      tags['contact:facebook'],
    ].filter((v): v is string => Boolean(v));

    const street = tags['addr:street'] || '';
    const house = tags['addr:housenumber'] || '';
    const address = [street, house].filter(Boolean).join(', ') || tags['addr:full'] || null;

    const scored = computeScore({
      website,
      phone,
      socials,
      confidence: 0.85,
      operating_status: 'open',
    });

    out.push({
      id: 0, // Assigned on upsert
      external_id: `osm:${el.type}/${el.id}`,
      source: 'openstreetmap',
      source_label: 'OpenStreetMap',
      merged_sources: ['openstreetmap'],
      name,
      alternate_names: [tags['name:kk'], tags['name:en']].filter((v): v is string => Boolean(v)),
      category_id: matched ? matched.id : null,
      category_name: matched ? matched.name : 'Прочее',
      primary_raw_category: tags.amenity || tags.shop || tags.craft || tags.office || tags.tourism || null,
      secondary_categories: [],
      address,
      locality: tags['addr:city'] || 'Павлодар',
      phone,
      phones: phone ? [phone] : [],
      website,
      websites: website ? [website] : [],
      socials,
      email,
      source_url: `https://www.openstreetmap.org/${el.type}/${el.id}`,
      latitude: lat,
      longitude: lon,
      confidence: 0.85,
      operating_status: 'open',
      dataset_version: 'Overpass Live',
      source_updated_at: nowIso,
      raw_sources: [{ dataset: 'OpenStreetMap', record_id: `${el.type}/${el.id}`, license: 'ODbL 1.0' }],
      ...scored,
      discovered_at: nowIso,
      updated_at: nowIso,
      last_analyzed_at: null,
      latest_analysis: null,
    });

    if (out.length >= maxResults) break;
  }

  return out;
}

function mergeIncoming(
  existing: CompanyDetail[],
  incoming: CompanyDetail[],
): { records: CompanyDetail[]; created: number; updated: number; merged: number; skipped: number } {
  const list = [...existing];
  let maxId = list.reduce((m, r) => Math.max(m, r.id), 0);
  let created = 0;
  let updated = 0;
  let merged = 0;
  let skipped = 0;

  for (const item of incoming) {
    // 1. Exact external_id match
    const exactIdx = list.findIndex((r) => r.external_id === item.external_id);
    if (exactIdx >= 0) {
      const prev = list[exactIdx];
      list[exactIdx] = {
        ...prev,
        phone: prev.phone || item.phone,
        website: prev.website || item.website,
        address: prev.address || item.address,
        email: prev.email || item.email,
        updated_at: new Date().toISOString(),
      };
      updated++;
      continue;
    }

    // 2. Cross-source duplicate match (name + proximity OR phone OR domain)
    const normName = normalizeName(item.name);
    const normPhone = normalizePhone(item.phone);
    const domain = extractDomain(item.website);

    const dupIdx = list.findIndex((r) => {
      if (normPhone && normPhone.length >= 10 && normalizePhone(r.phone) === normPhone) return true;
      if (domain && extractDomain(r.website) === domain) return true;
      if (normName && normalizeName(r.name) === normName) {
        const dist = haversineMeters(r.latitude, r.longitude, item.latitude, item.longitude);
        if (dist <= 150 || dist === Infinity) return true;
      }
      return false;
    });

    if (dupIdx >= 0) {
      const prev = list[dupIdx];
      const mergedSources = Array.from(new Set([...(prev.merged_sources || [prev.source]), item.source]));
      const nextPhone = prev.phone || item.phone;
      const nextWebsite = prev.website || item.website;
      const nextSocials = Array.from(new Set([...(prev.socials || []), ...(item.socials || [])]));
      const scored = computeScore({
        website: nextWebsite,
        phone: nextPhone,
        socials: nextSocials,
        confidence: prev.confidence ?? item.confidence,
        operating_status: prev.operating_status || item.operating_status,
      });

      list[dupIdx] = {
        ...prev,
        merged_sources: mergedSources,
        source_label: mergedSources.length > 1 ? 'Overture + OSM' : prev.source_label,
        phone: nextPhone,
        phones: Array.from(new Set([...(prev.phones || []), ...(item.phones || [])])),
        website: nextWebsite,
        websites: Array.from(new Set([...(prev.websites || []), ...(item.websites || [])])),
        socials: nextSocials,
        address: prev.address || item.address,
        email: prev.email || item.email,
        ...scored,
        updated_at: new Date().toISOString(),
      };
      if (mergedSources.length > (prev.merged_sources || [prev.source]).length) {
        merged++;
      } else {
        skipped++;
      }
      continue;
    }

    maxId += 1;
    list.push({ ...item, id: maxId });
    created++;
  }

  return { records: list, created, updated, merged, skipped };
}

export const staticApi = {
  async listCategories(): Promise<Category[]> {
    await ensureInitialized();
    return getCategoriesRaw();
  },

  async createCategory(payload: {
    name: string;
    search_query: string;
    overture_categories?: string[];
    osm_tags?: string[];
    keywords?: string[];
  }): Promise<Category> {
    await ensureInitialized();
    const cats = getCategoriesRaw();
    const maxId = cats.reduce((m, c) => Math.max(m, c.id), 0);
    const created: Category = {
      id: maxId + 1,
      slug: payload.name.toLowerCase().replace(/[^a-z0-9а-яё]+/gi, '-'),
      name: payload.name,
      search_query: payload.search_query,
      overture_categories: payload.overture_categories || [],
      osm_tags: payload.osm_tags || [],
      keywords: payload.keywords || [payload.search_query.toLowerCase()],
      is_default: false,
      is_active: true,
      company_count: 0,
    };
    safeWriteJson(STORAGE_KEYS.categories, [...cats, created]);
    return created;
  },

  async deleteCategory(id: number): Promise<void> {
    await ensureInitialized();
    const cats = getCategoriesRaw().filter((c) => c.id !== id);
    safeWriteJson(STORAGE_KEYS.categories, cats);
  },

  async listSessions(limit = 15): Promise<SearchSession[]> {
    await ensureInitialized();
    return getSessionsRaw().slice(0, limit);
  },

  async startParsing(payload: {
    category_id?: number | null;
    custom_query?: string | null;
    sources: string[];
    max_results: number;
    auto_analyze?: boolean;
    force_refresh?: boolean;
  }): Promise<SearchSession> {
    await ensureInitialized();
    const snap = await loadSnapshot();
    const cats = getCategoriesRaw();
    const settings = getSettingsRaw();
    const sessions = getSessionsRaw();

    const selectedCat =
      payload.category_id !== null && payload.category_id !== undefined
        ? cats.find((c) => c.id === payload.category_id) || null
        : null;

    const nextId = sessions.reduce((m, s) => Math.max(m, s.id), 0) + 1;
    const nowIso = new Date().toISOString();
    const session: SearchSession = {
      id: nextId,
      source: payload.sources.join('+'),
      sources: payload.sources,
      dataset_version: snap.dataset_version,
      boundary_mode: settings.boundary?.mode || 'admin_polygon',
      category_id: selectedCat ? selectedCat.id : null,
      category_name: selectedCat ? selectedCat.name : payload.custom_query || 'Все категории',
      query: payload.custom_query || (selectedCat ? selectedCat.name : 'Все категории'),
      city: settings.city_name,
      status: 'running',
      is_live_running: true,
      max_results: payload.max_results,
      current_page: 1,
      total_available: null,
      processed_count: 0,
      created_count: 0,
      updated_count: 0,
      merged_count: 0,
      skipped_duplicates: 0,
      error_count: 0,
      auto_analyze: Boolean(payload.auto_analyze),
      error_message: null,
      warnings: [],
      started_at: nowIso,
      finished_at: null,
    };

    saveSessions([session, ...sessions]);
    activeAbortController = new AbortController();
    activeSessionId = session.id;
    const signal = activeAbortController.signal;

    // Run parsing asynchronously so UI polls live status identically to local mode
    (async () => {
      let currentRecords = getRecords();
      let processed = 0;
      let created = 0;
      let updated = 0;
      let merged = 0;
      let skipped = 0;
      const warnings: string[] = [];

      const updateSession = (patch: Partial<SearchSession>) => {
        const list = getSessionsRaw().map((s) => (s.id === session.id ? { ...s, ...patch } : s));
        saveSessions(list);
      };

      try {
        // 1. Overture Maps (from real weekly-updated snapshot.json)
        if (payload.sources.includes('overture')) {
          if (signal.aborted) throw new Error('Парсинг остановлен пользователем');
          const q = (payload.custom_query || '').trim().toLowerCase();
          let ovItems = snap.items.filter((item) => {
            if (selectedCat && item.category_id !== selectedCat.id) return false;
            if (!selectedCat && !q && item.category_id === null) return false;
            if (q) {
              const hay = `${item.name} ${item.category_name} ${item.address || ''} ${item.primary_raw_category || ''}`.toLowerCase();
              if (!hay.includes(q)) return false;
            }
            if (settings.overture_min_confidence > 0 && (item.confidence ?? 0) < settings.overture_min_confidence) {
              return false;
            }
            return true;
          });
          ovItems = ovItems.slice(0, payload.max_results);
          const res = mergeIncoming(currentRecords, ovItems);
          currentRecords = res.records;
          processed += ovItems.length;
          created += res.created;
          updated += res.updated;
          merged += res.merged;
          skipped += res.skipped;
          saveRecords(currentRecords);
          updateSession({
            processed_count: processed,
            created_count: created,
            updated_count: updated,
            merged_count: merged,
            skipped_duplicates: skipped,
          });
        }

        // 2. OpenStreetMap (real live Overpass API from browser)
        if (payload.sources.includes('openstreetmap')) {
          if (signal.aborted) throw new Error('Парсинг остановлен пользователем');
          try {
            const osmItems = await fetchLiveOverpass(
              settings,
              cats,
              selectedCat,
              payload.custom_query || null,
              payload.max_results,
              signal,
            );
            const res = mergeIncoming(currentRecords, osmItems);
            currentRecords = res.records;
            processed += osmItems.length;
            created += res.created;
            updated += res.updated;
            merged += res.merged;
            skipped += res.skipped;
            saveRecords(currentRecords);
          } catch (osmErr) {
            const msg = osmErr instanceof Error ? osmErr.message : String(osmErr);
            if (signal.aborted) throw osmErr;
            warnings.push(`OpenStreetMap: ${msg}`);
          }
        }

        updateSession({
          status: 'completed',
          is_live_running: false,
          processed_count: processed,
          created_count: created,
          updated_count: updated,
          merged_count: merged,
          skipped_duplicates: skipped,
          warnings,
          finished_at: new Date().toISOString(),
        });
      } catch (err) {
        updateSession({
          status: signal.aborted ? 'stopped' : 'failed',
          is_live_running: false,
          processed_count: processed,
          created_count: created,
          updated_count: updated,
          merged_count: merged,
          skipped_duplicates: skipped,
          error_count: signal.aborted ? 0 : 1,
          error_message: err instanceof Error ? err.message : String(err),
          warnings,
          finished_at: new Date().toISOString(),
        });
      } finally {
        if (activeSessionId === session.id) {
          activeAbortController = null;
          activeSessionId = null;
        }
      }
    })();

    return session;
  },

  async stopParsing(id: number): Promise<SearchSession> {
    if (activeSessionId === id && activeAbortController) {
      activeAbortController.abort();
    }
    const sessions = getSessionsRaw().map((s) =>
      s.id === id
        ? { ...s, status: 'stopped' as const, is_live_running: false, finished_at: new Date().toISOString() }
        : s,
    );
    saveSessions(sessions);
    const found = sessions.find((s) => s.id === id);
    if (!found) throw new Error('Сессия не найдена');
    return found;
  },

  async deleteSession(id: number): Promise<void> {
    saveSessions(getSessionsRaw().filter((s) => s.id !== id));
  },

  async listResults(params: {
    search?: string;
    category_id?: number | '';
    source?: string;
    website_status?: string;
    no_website_only?: boolean;
    sort_by?: string;
    sort_dir?: 'asc' | 'desc';
    page?: number;
    page_size?: number;
  }): Promise<PaginatedCompanies> {
    await ensureInitialized();
    let list = getRecords();

    if (params.search && params.search.trim()) {
      const q = params.search.trim().toLowerCase();
      list = list.filter((r) =>
        `${r.name} ${r.category_name} ${r.address || ''} ${r.phone || ''} ${r.website || ''}`
          .toLowerCase()
          .includes(q),
      );
    }
    if (params.category_id !== undefined && params.category_id !== '') {
      list = list.filter((r) => r.category_id === Number(params.category_id));
    }
    if (params.source) {
      list = list.filter(
        (r) => r.source === params.source || (r.merged_sources || []).includes(params.source!),
      );
    }
    if (params.website_status) {
      list = list.filter((r) => r.website_status === params.website_status);
    }
    if (params.no_website_only) {
      list = list.filter((r) => !r.website || r.website_status === 'no_website');
    }

    const sortBy = params.sort_by || 'lead_score';
    const dir = params.sort_dir === 'asc' ? 1 : -1;
    list = [...list].sort((a, b) => {
      const av = (a as unknown as Record<string, unknown>)[sortBy];
      const bv = (b as unknown as Record<string, unknown>)[sortBy];
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
      return String(av ?? '').localeCompare(String(bv ?? ''), 'ru') * dir;
    });

    const pageSize = params.page_size || 50;
    const page = Math.max(1, params.page || 1);
    const total = list.length;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    const start = (page - 1) * pageSize;

    return {
      items: list.slice(start, start + pageSize),
      total,
      page,
      page_size: pageSize,
      total_pages: totalPages,
    };
  },

  async getRecord(id: number): Promise<CompanyDetail> {
    await ensureInitialized();
    const found = getRecords().find((r) => r.id === id);
    if (!found) throw new Error('Запись не найдена');
    return found;
  },

  async updateRecord(
    id: number,
    payload: { website?: string; phone?: string; email?: string },
  ): Promise<CompanyDetail> {
    await ensureInitialized();
    const list = getRecords();
    const idx = list.findIndex((r) => r.id === id);
    if (idx < 0) throw new Error('Запись не найдена');

    const prev = list[idx];
    const nextWebsite = payload.website !== undefined ? payload.website.trim() || null : prev.website;
    const nextPhone = payload.phone !== undefined ? payload.phone.trim() || null : prev.phone;
    const nextEmail = payload.email !== undefined ? payload.email.trim() || null : prev.email;
    const scored = computeScore({
      website: nextWebsite,
      phone: nextPhone,
      socials: prev.socials || [],
      confidence: prev.confidence,
      operating_status: prev.operating_status,
    });

    const updated: CompanyDetail = {
      ...prev,
      website: nextWebsite,
      phone: nextPhone,
      email: nextEmail,
      ...scored,
      updated_at: new Date().toISOString(),
    };
    list[idx] = updated;
    saveRecords(list);
    return updated;
  },

  async analyzeRecord(): Promise<CompanyDetail> {
    throw new Error(
      'Глубокий HTML-анализ сайтов недоступен в браузерной версии (ограничение CORS). Для проверки сайтов и Lighthouse запустите локальную версию (start.bat).',
    );
  },

  async startBatchAnalysis(): Promise<BatchAnalysisStatus> {
    throw new Error(
      'Массовый HTML-анализ сайтов недоступен в браузерной версии (ограничение CORS). Для проверки сайтов запустите локальную версию (start.bat).',
    );
  },

  async getBatchAnalysisStatus(): Promise<BatchAnalysisStatus> {
    return { running: false, total: 0, completed: 0, current_company: null };
  },

  async deduplicate(): Promise<{ checked: number; removed: number; remaining: number }> {
    await ensureInitialized();
    const all = getRecords();
    const mergedRes = mergeIncoming([], all);
    saveRecords(mergedRes.records);
    return {
      checked: all.length,
      removed: all.length - mergedRes.records.length,
      remaining: mergedRes.records.length,
    };
  },

  async deleteBatch(ids: number[]): Promise<{ deleted: number }> {
    await ensureInitialized();
    const idSet = new Set(ids);
    const prev = getRecords();
    const next = prev.filter((r) => !idSet.has(r.id));
    saveRecords(next);
    return { deleted: prev.length - next.length };
  },

  async deleteRecord(id: number): Promise<void> {
    await ensureInitialized();
    saveRecords(getRecords().filter((r) => r.id !== id));
  },

  async getSettings(): Promise<AppSettings> {
    await ensureInitialized();
    return getSettingsRaw();
  },

  async updateSettings(payload: Record<string, unknown>): Promise<AppSettings> {
    await ensureInitialized();
    const next = { ...getSettingsRaw(), ...payload } as AppSettings;
    safeWriteJson(STORAGE_KEYS.settings, next);
    return next;
  },

  async checkOverture(): Promise<OvertureCheckResult> {
    await ensureInitialized();
    const snap = await loadSnapshot();
    const settings = getSettingsRaw();
    try {
      const res = await fetch(settings.overture_stac_url);
      if (res.ok) {
        const json = (await res.json()) as { latest?: string };
        const latest = json.latest || snap.dataset_version;
        return {
          ok: true,
          latest_release: latest,
          parquet_uri: null,
          cloud_provider: settings.overture_cloud_provider,
          message: `Актуальный релиз Overture Maps: ${latest || '—'} (снимок на сайте: ${snap.dataset_version || '—'}).`,
        };
      }
    } catch {
      // Fallback to snapshot metadata
    }
    return {
      ok: true,
      latest_release: snap.dataset_version,
      parquet_uri: null,
      cloud_provider: settings.overture_cloud_provider,
      message: `Снимок Overture Maps на сайте собран из релиза ${snap.dataset_version || '—'} (${snap.generated_at.slice(0, 10)}).`,
    };
  },

  async refreshBoundary(): Promise<BoundaryStatus> {
    await ensureInitialized();
    const settings = getSettingsRaw();
    const res = await fetch(
      'https://nominatim.openstreetmap.org/search?q=Pavlodar,Kazakhstan&format=jsonv2&limit=1',
    );
    if (!res.ok) throw new Error(`Nominatim HTTP ${res.status}`);
    const arr = (await res.json()) as {
      display_name?: string;
      osm_type?: string;
      osm_id?: number;
      boundingbox?: [string, string, string, string];
    }[];
    const first = arr[0];
    if (!first || !first.boundingbox) throw new Error('Nominatim не вернул границы Павлодара.');
    const [s, n, w, e] = first.boundingbox.map(Number);
    const updatedBoundary: BoundaryStatus = {
      ...settings.boundary,
      display_name: first.display_name || 'Павлодар, Казахстан',
      osm_type: first.osm_type || settings.boundary.osm_type,
      osm_id: first.osm_id ? String(first.osm_id) : settings.boundary.osm_id,
      bbox: [w, s, e, n],
      fetched_at: new Date().toISOString(),
      age_days: 0,
      is_stale: false,
    };
    safeWriteJson(STORAGE_KEYS.settings, { ...settings, boundary: updatedBoundary });
    return updatedBoundary;
  },

  async downloadExport(params: {
    format: 'csv' | 'xlsx' | 'json';
    scope?: 'all' | 'no_website' | 'high_priority' | 'category' | 'selected';
    category_id?: number;
    ids?: number[];
  }): Promise<void> {
    await ensureInitialized();
    let rows = getRecords();
    let scopeLabel: string = params.scope || 'all';

    if (params.ids && params.ids.length > 0) {
      const idSet = new Set(params.ids);
      rows = rows.filter((r) => idSet.has(r.id));
      scopeLabel = 'selected';
    } else if (params.scope === 'no_website') {
      rows = rows.filter((r) => !r.website || r.website_status === 'no_website');
    } else if (params.scope === 'high_priority') {
      rows = rows.filter((r) => r.lead_score >= 70);
    } else if (params.scope === 'category' && params.category_id) {
      rows = rows.filter((r) => r.category_id === params.category_id);
      scopeLabel = `cat_${params.category_id}`;
    }

    triggerClientExport(rows, params.format, scopeLabel);
  },
};
