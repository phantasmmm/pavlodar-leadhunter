import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  ArrowUpDown,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  Globe,
  History,
  Layers,
  MapPin,
  Play,
  RefreshCw,
  Search,
  Settings,
  Square,
  Trash2,
  X,
} from 'lucide-react';
import { api, formatDateTime, formatShortDate } from './api/client';
import { ExportModal } from './components/ExportModal';
import { RecordDrawer } from './components/RecordDrawer';
import { SettingsModal } from './components/SettingsModal';
import type {
  AppSettings,
  BatchAnalysisStatus,
  Category,
  CompanySummary,
  SearchSession,
} from './types';

type SourcePreset = 'both' | 'overture' | 'openstreetmap';

export const App: React.FC = () => {
  // Parser controls
  const [parseQuery, setParseQuery] = useState('');
  const [parseCategoryId, setParseCategoryId] = useState<number | ''>('');
  const [sourcePreset, setSourcePreset] = useState<SourcePreset>('both');
  const [maxResults, setMaxResults] = useState(500);
  const [autoAnalyze, setAutoAnalyze] = useState(false);
  const [forceRefresh, setForceRefresh] = useState(false);
  const [startingParse, setStartingParse] = useState(false);

  // Core data
  const [categories, setCategories] = useState<Category[]>([]);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [sessions, setSessions] = useState<SearchSession[]>([]);
  const [results, setResults] = useState<CompanySummary[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [loadingTable, setLoadingTable] = useState(true);

  // Table filter & sort
  const [tableSearch, setTableSearch] = useState('');
  const [debouncedTableSearch, setDebouncedTableSearch] = useState('');
  const [filterCategoryId, setFilterCategoryId] = useState<number | ''>('');
  const [filterSource, setFilterSource] = useState('');
  const [noWebsiteOnly, setNoWebsiteOnly] = useState(false);
  const [sortBy, setSortBy] = useState('lead_score');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [page, setPage] = useState(1);

  // Selection, drawers, modals, feedback
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [activeRecordId, setActiveRecordId] = useState<number | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [batchStatus, setBatchStatus] = useState<BatchAnalysisStatus | null>(null);
  const [dedupRunning, setDedupRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((prev) => (prev === msg ? null : prev));
    }, 2600);
  }, []);

  const copyText = useCallback(
    async (text: string, label?: string) => {
      try {
        await navigator.clipboard.writeText(text);
        showToast(label ? `Скопировано: ${label}` : 'Скопировано в буфер обмена');
      } catch {
        showToast('Не удалось скопировать в буфер обмена');
      }
    },
    [showToast],
  );

  // Debounce table search
  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedTableSearch(tableSearch);
      setPage(1);
    }, 250);
    return () => window.clearTimeout(t);
  }, [tableSearch]);

  const loadMeta = useCallback(async () => {
    try {
      const [cats, cfg, sess, bStat] = await Promise.all([
        api.listCategories(),
        api.getSettings(),
        api.listSessions(15),
        api.getBatchAnalysisStatus(),
      ]);
      setCategories(cats);
      setSettings(cfg);
      setSessions(sess);
      setBatchStatus(bStat);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ошибка подключения к локальному серверу.');
    }
  }, []);

  const loadResults = useCallback(async () => {
    setLoadingTable(true);
    try {
      const res = await api.listResults({
        search: debouncedTableSearch || undefined,
        category_id: filterCategoryId,
        source: filterSource || undefined,
        no_website_only: noWebsiteOnly,
        sort_by: sortBy,
        sort_dir: sortDir,
        page,
        page_size: 50,
      });
      setResults(res.items);
      setTotal(res.total);
      setTotalPages(res.total_pages);
      // Drop selections that are no longer on the current page
      setSelectedIds((prev) => prev.filter((id) => res.items.some((item) => item.id === id)));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ошибка загрузки таблицы результатов.');
    } finally {
      setLoadingTable(false);
    }
  }, [debouncedTableSearch, filterCategoryId, filterSource, noWebsiteOnly, sortBy, sortDir, page]);

  useEffect(() => {
    loadMeta();
  }, [loadMeta]);

  useEffect(() => {
    loadResults();
  }, [loadResults]);

  const activeSession = useMemo(
    () => sessions.find((s) => s.status === 'running' || s.is_live_running) || null,
    [sessions],
  );
  const latestSession = activeSession || sessions[0] || null;

  // Poll live parsing progress
  useEffect(() => {
    if (!activeSession) return;
    const timer = window.setInterval(async () => {
      try {
        const updated = await api.listSessions(15);
        setSessions(updated);
        const stillRunning = updated.some((s) => s.status === 'running' || s.is_live_running);
        if (!stillRunning) {
          loadResults();
          loadMeta();
        }
      } catch {
        // ignore transient errors
      }
    }, 1200);
    return () => window.clearInterval(timer);
  }, [activeSession, loadResults, loadMeta]);

  // Poll batch website analysis progress
  useEffect(() => {
    if (!batchStatus?.running) return;
    const timer = window.setInterval(async () => {
      try {
        const st = await api.getBatchAnalysisStatus();
        setBatchStatus(st);
        if (!st.running) {
          loadResults();
          showToast('Проверка сайтов завершена');
        }
      } catch {
        // ignore
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [batchStatus?.running, loadResults, showToast]);

  const handleStartParsing = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setStartingParse(true);
    const sources =
      sourcePreset === 'both' ? ['overture', 'openstreetmap'] : [sourcePreset];

    try {
      const created = await api.startParsing({
        category_id: parseCategoryId === '' ? null : parseCategoryId,
        custom_query: parseQuery.trim() || null,
        sources,
        max_results: maxResults,
        auto_analyze: autoAnalyze,
        force_refresh: forceRefresh,
      });
      setSessions((prev) => [created, ...prev]);
      showToast('Парсинг запущен');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось запустить парсинг.');
    } finally {
      setStartingParse(false);
    }
  };

  const handleStopParsing = async () => {
    if (!activeSession) return;
    try {
      const updated = await api.stopParsing(activeSession.id);
      setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
      showToast('Остановка парсинга...');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось остановить парсинг.');
    }
  };

  const handleDeduplicate = async () => {
    setDedupRunning(true);
    setError(null);
    try {
      const res = await api.deduplicate();
      await loadResults();
      await loadMeta();
      showToast(
        res.removed > 0
          ? `Удалено дубликатов: ${res.removed} (осталось ${res.remaining})`
          : `Дубликатов не найдено (проверено ${res.checked})`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ошибка удаления дубликатов.');
    } finally {
      setDedupRunning(false);
    }
  };

  const handleBatchAnalyze = async () => {
    try {
      const st = await api.startBatchAnalysis({
        company_ids: selectedIds.length > 0 ? selectedIds : undefined,
        only_unanalyzed: selectedIds.length === 0,
      });
      setBatchStatus(st);
      if (st.total === 0) {
        showToast('Нет непроверенных сайтов в выборке');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось запустить проверку сайтов.');
    }
  };

  const handleDeleteSelected = async () => {
    if (selectedIds.length === 0) return;
    if (!window.confirm(`Удалить выбранные записи (${selectedIds.length})?`)) return;
    try {
      await api.deleteBatch(selectedIds);
      setSelectedIds([]);
      await loadResults();
      await loadMeta();
      showToast('Выбранные записи удалены');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ошибка удаления.');
    }
  };

  const handleCopySelectedRows = () => {
    const chosen = results.filter((r) => selectedIds.includes(r.id));
    if (chosen.length === 0) return;
    const header = ['Компания', 'Категория', 'Телефон', 'Сайт', 'Адрес', 'Статус сайта', 'Score', 'Источник'].join('\t');
    const body = chosen
      .map((r) =>
        [
          r.name,
          r.category_name,
          r.phone || '',
          r.website || '',
          r.address || '',
          r.website_status_label,
          String(r.lead_score),
          r.merged_sources.join('+'),
        ].join('\t'),
      )
      .join('\n');
    copyText(`${header}\n${body}`, `${chosen.length} записей (таблица)`);
  };

  const toggleSort = (col: string) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
    setPage(1);
  };

  const allOnPageSelected =
    results.length > 0 && results.every((r) => selectedIds.includes(r.id));

  const toggleSelectAll = () => {
    if (allOnPageSelected) {
      setSelectedIds([]);
    } else {
      setSelectedIds(results.map((r) => r.id));
    }
  };

  const toggleRow = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  };

  const statusText: Record<string, string> = {
    running: 'Выполняется парсинг...',
    completed: 'Завершён',
    stopped: 'Остановлен',
    failed: 'Завершён с ошибкой',
    pending: 'Подготовка',
  };

  const boundary = settings?.boundary;

  return (
    <div className="flex min-h-screen flex-col bg-canvas text-zinc-100">
      {/* Minimal Desktop Top Bar */}
      <header className="sticky top-0 z-30 border-b border-line bg-canvas/95 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-white text-black font-bold text-xs">
              LH
            </div>
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="text-sm font-semibold tracking-tight text-white">
                Pavlodar LeadHunter
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 rounded border border-line bg-surface px-2 py-0.5 text-[11px] text-zinc-400">
                <MapPin className="h-3 w-3" />
                {boundary?.is_exact_admin_boundary
                  ? `${boundary.city} • ${boundary.area_km2 ?? '—'} км²`
                  : boundary?.mode === 'custom_bbox'
                    ? `${boundary.city} • Custom BBOX`
                    : settings?.city_name || 'Павлодар'}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setHistoryOpen((v) => !v)}
              className={`mono-btn-secondary py-1.5 text-xs ${
                historyOpen ? 'border-zinc-400 bg-surfaceHover text-white' : ''
              }`}
            >
              <History className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">История</span>
            </button>
            <button
              onClick={() => setSettingsOpen(true)}
              className="mono-btn-secondary py-1.5 text-xs"
            >
              <Settings className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Настройки</span>
            </button>
            <button
              onClick={() => setExportOpen(true)}
              className="mono-btn-primary py-1.5 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              Экспорт
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col gap-4 px-4 py-5 sm:px-6">
        {/* Boundary warning (only when not using exact admin polygon) */}
        {boundary && !boundary.is_exact_admin_boundary && boundary.warning && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-zinc-600 bg-surface px-4 py-2.5 text-xs text-zinc-200">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-zinc-300" />
              <span>{boundary.warning}</span>
            </div>
            <button
              onClick={() => setSettingsOpen(true)}
              className="underline underline-offset-2 text-white"
            >
              Настроить границу
            </button>
          </div>
        )}

        {/* Global Error */}
        {error && (
          <div className="flex items-center justify-between gap-3 rounded-lg border border-zinc-500 bg-surface px-4 py-3 text-xs text-white">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
            <button onClick={() => setError(null)} className="text-zinc-400 hover:text-white">
              <X className="h-4 w-4" />
            </button>
          </div>
        )}

        {/* 1-4. Central Parser Control Panel */}
        <form onSubmit={handleStartParsing} className="mono-panel p-4 sm:p-5 space-y-4">
          <div className="grid gap-3 lg:grid-cols-12">
            {/* 1. Search query input */}
            <div className="relative lg:col-span-5">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-500" />
              <input
                type="text"
                value={parseQuery}
                onChange={(e) => setParseQuery(e.target.value)}
                placeholder="Поисковый запрос (например: кофейня, стоматология, СТО)..."
                className="mono-input pl-9"
              />
            </div>

            {/* 2. Data source selector */}
            <div className="grid grid-cols-3 rounded-lg border border-line bg-surface p-0.5 lg:col-span-4">
              {[
                { id: 'both' as const, label: 'Overture + OSM' },
                { id: 'overture' as const, label: 'Overture Maps' },
                { id: 'openstreetmap' as const, label: 'OpenStreetMap' },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setSourcePreset(opt.id)}
                  className={`rounded-md px-2 py-1.5 text-xs font-medium transition-colors ${
                    sourcePreset === opt.id
                      ? 'bg-white text-black'
                      : 'text-zinc-400 hover:text-white'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {/* 4. Start / Stop parsing button */}
            <div className="lg:col-span-3">
              {activeSession ? (
                <button
                  type="button"
                  onClick={handleStopParsing}
                  className="mono-btn-secondary w-full border-zinc-400"
                >
                  <Square className="h-3.5 w-3.5 fill-current" />
                  Остановить парсинг
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={startingParse}
                  className="mono-btn-primary w-full"
                >
                  {startingParse ? (
                    <RefreshCw className="h-4 w-4 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5 fill-current" />
                  )}
                  Начать парсинг
                </button>
              )}
            </div>
          </div>

          {/* 3. Essential parsing parameters */}
          <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3 text-xs">
            <div className="flex items-center gap-2">
              <span className="text-zinc-500">Категория:</span>
              <select
                value={parseCategoryId}
                onChange={(e) => setParseCategoryId(e.target.value ? Number(e.target.value) : '')}
                className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-zinc-100 outline-none focus:border-zinc-400"
              >
                <option value="">Все категории (19)</option>
                {categories
                  .filter((c) => c.is_active)
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
              </select>
            </div>

            <div className="flex items-center gap-2">
              <span className="text-zinc-500">Лимит:</span>
              <input
                type="number"
                min={1}
                max={5000}
                value={maxResults}
                onChange={(e) => setMaxResults(Math.max(1, Math.min(5000, Number(e.target.value))))}
                className="w-20 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs tabular-nums text-white outline-none focus:border-zinc-400"
              />
            </div>

            <label className="flex cursor-pointer items-center gap-2 text-zinc-300">
              <input
                type="checkbox"
                checked={autoAnalyze}
                onChange={(e) => setAutoAnalyze(e.target.checked)}
                className="accent-white"
              />
              Проверять сайты сразу
            </label>

            <label
              className="flex cursor-pointer items-center gap-2 text-zinc-300"
              title="Игнорировать локальный кэш и загрузить свежие данные напрямую из облака"
            >
              <input
                type="checkbox"
                checked={forceRefresh}
                onChange={(e) => setForceRefresh(e.target.checked)}
                className="accent-white"
              />
              Обновить кэш (свежие данные)
            </label>
          </div>
        </form>

        {/* 5. Live Process & Parsing Progress Bar */}
        {latestSession && (
          <div className="mono-panel px-4 py-3 text-xs space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <span className={activeSession ? 'mono-badge-solid' : 'mono-badge'}>
                  {activeSession && <RefreshCw className="h-3 w-3 animate-spin" />}
                  {statusText[latestSession.status] || latestSession.status}
                </span>
                <span className="text-zinc-400">
                  Запрос: <strong className="text-zinc-100">{latestSession.category_name}</strong>
                </span>
                <span className="text-zinc-500">•</span>
                <span className="tabular-nums text-zinc-300">
                  Обработано: <strong className="text-white">{latestSession.processed_count}</strong>
                </span>
                <span className="tabular-nums text-zinc-300">
                  Новых: <strong className="text-white">{latestSession.created_count}</strong>
                </span>
                {latestSession.merged_count > 0 && (
                  <span className="tabular-nums text-zinc-400">
                    Объединено: {latestSession.merged_count}
                  </span>
                )}
                <span className="tabular-nums text-zinc-300">
                  Ошибок:{' '}
                  <strong className={latestSession.error_count > 0 ? 'text-white underline' : 'text-zinc-400'}>
                    {latestSession.error_count}
                  </strong>
                </span>
              </div>

              <div className="flex items-center gap-3 text-[11px] text-zinc-500">
                {latestSession.dataset_version && (
                  <span className="font-mono">Релиз: {latestSession.dataset_version}</span>
                )}
                <span>{formatDateTime(latestSession.started_at)}</span>
              </div>
            </div>

            {activeSession && (
              <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-800">
                <div className="h-full w-1/2 animate-pulse bg-white" />
              </div>
            )}

            {(latestSession.error_message || latestSession.warnings.length > 0) && (
              <div className="space-y-1 border-t border-line pt-2 text-[11px] text-zinc-300">
                {latestSession.error_message && <div>Ошибка: {latestSession.error_message}</div>}
                {latestSession.warnings.map((w, i) => (
                  <div key={i} className="text-zinc-400">
                    • {w}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Collapsible Parsing History */}
        {historyOpen && (
          <div className="mono-panel overflow-hidden">
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <span className="text-xs font-medium text-zinc-200">
                Сохранённая история парсинга ({sessions.length})
              </span>
              <button
                onClick={() => setHistoryOpen(false)}
                className="text-zinc-500 hover:text-white"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            {sessions.length === 0 ? (
              <div className="p-4 text-xs text-zinc-500">История запусков пока пуста.</div>
            ) : (
              <div className="divide-y divide-line max-h-52 overflow-y-auto text-xs">
                {sessions.map((s) => (
                  <div
                    key={s.id}
                    className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 hover:bg-surface/60"
                  >
                    <div className="flex flex-wrap items-center gap-2.5">
                      <span className="font-medium text-zinc-100">{s.category_name}</span>
                      <span className="text-zinc-500">{s.sources.join(' + ')}</span>
                      <span className="tabular-nums text-zinc-400">
                        обработано {s.processed_count} / новых {s.created_count} / ошибок {s.error_count}
                      </span>
                      {s.dataset_version && (
                        <span className="font-mono text-[11px] text-zinc-500">
                          {s.dataset_version}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-3 text-[11px] text-zinc-500">
                      <span>{formatDateTime(s.started_at)}</span>
                      {!s.is_live_running && (
                        <button
                          onClick={async () => {
                            await api.deleteSession(s.id);
                            setSessions((prev) => prev.filter((x) => x.id !== s.id));
                          }}
                          className="text-zinc-500 hover:text-white"
                          title="Удалить запись"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 6 & 7. Results Counter, Filters, Actions & Data Table */}
        <section className="mono-panel flex flex-1 flex-col overflow-hidden">
          {/* Table Toolbar */}
          <div className="flex flex-col gap-3 border-b border-line p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <span className="text-sm font-semibold text-white">Результаты парсинга</span>
                <span className="mono-badge tabular-nums">Найдено: {total}</span>
                {batchStatus?.running && (
                  <span className="mono-badge tabular-nums">
                    <RefreshCw className="h-3 w-3 animate-spin" />
                    Проверка сайтов: {batchStatus.completed}/{batchStatus.total}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={handleDeduplicate}
                  disabled={dedupRunning || total === 0}
                  className="mono-btn-secondary py-1.5 text-xs"
                >
                  <Layers className="h-3.5 w-3.5" />
                  {dedupRunning ? 'Очистка...' : 'Удалить дубликаты'}
                </button>
                <button
                  onClick={handleBatchAnalyze}
                  disabled={batchStatus?.running || total === 0}
                  className="mono-btn-secondary py-1.5 text-xs"
                >
                  <Globe className={`h-3.5 w-3.5 ${batchStatus?.running ? 'animate-spin' : ''}`} />
                  Проверить сайты
                </button>
              </div>
            </div>

            {/* Filter row */}
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="relative flex-1 min-w-[220px]">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-zinc-500" />
                <input
                  type="text"
                  value={tableSearch}
                  onChange={(e) => setTableSearch(e.target.value)}
                  placeholder="Поиск по результатам (название, адрес, телефон, сайт)..."
                  className="mono-input py-1.5 pl-8 text-xs"
                />
              </div>

              <select
                value={filterCategoryId}
                onChange={(e) => {
                  setFilterCategoryId(e.target.value ? Number(e.target.value) : '');
                  setPage(1);
                }}
                className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-zinc-200 outline-none focus:border-zinc-400"
              >
                <option value="">Все категории</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.company_count})
                  </option>
                ))}
              </select>

              <select
                value={filterSource}
                onChange={(e) => {
                  setFilterSource(e.target.value);
                  setPage(1);
                }}
                className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-zinc-200 outline-none focus:border-zinc-400"
              >
                <option value="">Все источники</option>
                <option value="overture">Overture Maps</option>
                <option value="openstreetmap">OpenStreetMap</option>
              </select>

              <button
                type="button"
                onClick={() => {
                  setNoWebsiteOnly((v) => !v);
                  setPage(1);
                }}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                  noWebsiteOnly
                    ? 'border-white bg-white text-black'
                    : 'border-line bg-surface text-zinc-300 hover:border-lineStrong'
                }`}
              >
                Только без сайта
              </button>

              {(tableSearch || filterCategoryId || filterSource || noWebsiteOnly) && (
                <button
                  onClick={() => {
                    setTableSearch('');
                    setDebouncedTableSearch('');
                    setFilterCategoryId('');
                    setFilterSource('');
                    setNoWebsiteOnly(false);
                    setPage(1);
                  }}
                  className="mono-btn-ghost"
                >
                  Сбросить
                </button>
              )}
            </div>

            {/* Bulk selection bar */}
            {selectedIds.length > 0 && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-500 bg-surface px-3.5 py-2 text-xs">
                <span className="font-medium text-white">Выбрано записей: {selectedIds.length}</span>
                <div className="flex flex-wrap items-center gap-2">
                  <button onClick={handleCopySelectedRows} className="mono-btn-secondary py-1 text-xs">
                    <Copy className="h-3.5 w-3.5" />
                    Копировать выбранные
                  </button>
                  <button
                    onClick={() => setExportOpen(true)}
                    className="mono-btn-primary py-1 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Экспорт выбранных
                  </button>
                  <button
                    onClick={handleDeleteSelected}
                    className="mono-btn-ghost text-zinc-400 hover:text-white"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Удалить
                  </button>
                  <button
                    onClick={() => setSelectedIds([])}
                    className="mono-btn-ghost"
                  >
                    Снять выбор
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Data Table */}
          <div className="flex-1 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-line bg-surface/80 text-[11px] uppercase tracking-wider text-zinc-400">
                <tr>
                  <th className="w-10 px-4 py-3">
                    <input
                      type="checkbox"
                      checked={allOnPageSelected}
                      onChange={toggleSelectAll}
                      className="accent-white"
                      aria-label="Выбрать все на странице"
                    />
                  </th>
                  <th className="px-3 py-3 font-medium">
                    <button onClick={() => toggleSort('name')} className="inline-flex items-center gap-1 hover:text-white">
                      Компания
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-3 py-3 font-medium">Категория</th>
                  <th className="px-3 py-3 font-medium">Телефон</th>
                  <th className="px-3 py-3 font-medium">Сайт</th>
                  <th className="px-3 py-3 font-medium">Статус сайта</th>
                  <th className="px-3 py-3 font-medium">
                    <button onClick={() => toggleSort('lead_score')} className="inline-flex items-center gap-1 hover:text-white">
                      Score
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-3 py-3 font-medium">Источник</th>
                  <th className="px-3 py-3 font-medium">
                    <button onClick={() => toggleSort('discovered_at')} className="inline-flex items-center gap-1 hover:text-white">
                      Дата
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {loadingTable && results.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-4 py-14 text-center text-zinc-500">
                      Загрузка данных...
                    </td>
                  </tr>
                ) : results.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-4 py-16 text-center">
                      <p className="text-sm font-medium text-zinc-200">Результатов пока нет</p>
                      <p className="mt-1 text-xs text-zinc-500">
                        Введите запрос или выберите категорию выше и нажмите «Начать парсинг».
                      </p>
                    </td>
                  </tr>
                ) : (
                  results.map((row) => {
                    const isChecked = selectedIds.includes(row.id);
                    return (
                      <tr
                        key={row.id}
                        className={`group transition-colors ${
                          isChecked ? 'bg-zinc-900/90' : 'hover:bg-surface/60'
                        }`}
                      >
                        <td className="px-4 py-3">
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() => toggleRow(row.id)}
                            className="accent-white"
                          />
                        </td>
                        <td className="max-w-[260px] px-3 py-3">
                          <div className="flex items-center gap-1.5">
                            <button
                              onClick={() => setActiveRecordId(row.id)}
                              className="truncate text-left font-medium text-white hover:underline underline-offset-2"
                              title={row.name}
                            >
                              {row.name}
                            </button>
                            <button
                              onClick={() => copyText(row.name, 'Название')}
                              className="opacity-0 group-hover:opacity-100 rounded p-0.5 text-zinc-500 hover:text-white transition-opacity"
                              title="Копировать название"
                            >
                              <Copy className="h-3 w-3" />
                            </button>
                          </div>
                          {row.address && (
                            <div className="mt-0.5 truncate text-[11px] text-zinc-500" title={row.address}>
                              {row.address}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-3 text-zinc-300 whitespace-nowrap">
                          {row.category_name}
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap">
                          {row.phone ? (
                            <div className="inline-flex items-center gap-1.5 text-zinc-200">
                              <span className="tabular-nums">{row.phone}</span>
                              <button
                                onClick={() => copyText(row.phone!, 'Телефон')}
                                className="opacity-0 group-hover:opacity-100 rounded p-0.5 text-zinc-500 hover:text-white transition-opacity"
                                title="Копировать телефон"
                              >
                                <Copy className="h-3 w-3" />
                              </button>
                            </div>
                          ) : (
                            <span className="text-zinc-600">—</span>
                          )}
                        </td>
                        <td className="max-w-[190px] px-3 py-3">
                          {row.website ? (
                            <div className="inline-flex max-w-full items-center gap-1.5">
                              <a
                                href={row.website.startsWith('http') ? row.website : `https://${row.website}`}
                                target="_blank"
                                rel="noreferrer"
                                className="truncate text-zinc-200 underline decoration-zinc-600 underline-offset-2 hover:text-white"
                                title={row.website}
                              >
                                {row.website.replace(/^https?:\/\/(www\.)?/i, '')}
                              </a>
                              <ExternalLink className="h-3 w-3 shrink-0 text-zinc-500" />
                              <button
                                onClick={() => copyText(row.website!, 'Сайт')}
                                className="opacity-0 group-hover:opacity-100 shrink-0 rounded p-0.5 text-zinc-500 hover:text-white transition-opacity"
                                title="Копировать URL"
                              >
                                <Copy className="h-3 w-3" />
                              </button>
                            </div>
                          ) : (
                            <span className="text-zinc-600">—</span>
                          )}
                        </td>
                        <td className="px-3 py-3">
                          <span
                            className={
                              row.website_status === 'no_website' ? 'mono-badge-solid' : 'mono-badge'
                            }
                          >
                            {row.website_status_label}
                          </span>
                        </td>
                        <td className="px-3 py-3">
                          <button
                            onClick={() => setActiveRecordId(row.id)}
                            className="font-mono text-xs font-semibold tabular-nums text-white hover:underline"
                            title="Открыть подробности"
                          >
                            {row.lead_score}
                          </button>
                        </td>
                        <td className="px-3 py-3 text-[11px] text-zinc-400 whitespace-nowrap">
                          {row.merged_sources.length > 1
                            ? 'Overture + OSM'
                            : row.source === 'overture'
                              ? 'Overture'
                              : row.source === 'openstreetmap'
                                ? 'OSM'
                                : row.source}
                        </td>
                        <td className="px-3 py-3 text-[11px] tabular-nums text-zinc-500 whitespace-nowrap">
                          {formatShortDate(row.discovered_at)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {/* Pagination & Attribution Footer */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3 text-xs text-zinc-500">
            <div>
              Данные:{' '}
              <a
                href="https://overturemaps.org/"
                target="_blank"
                rel="noreferrer"
                className="text-zinc-400 hover:text-white"
              >
                Overture Maps
              </a>{' '}
              и{' '}
              <a
                href="https://www.openstreetmap.org/copyright"
                target="_blank"
                rel="noreferrer"
                className="text-zinc-400 hover:text-white"
              >
                © OpenStreetMap contributors (ODbL)
              </a>
            </div>

            {total > 0 && (
              <div className="flex items-center gap-3">
                <span className="tabular-nums">
                  Стр. <strong className="text-zinc-200">{page}</strong> / {totalPages}
                </span>
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    disabled={page <= 1}
                    className="mono-btn-secondary py-1 px-2 text-xs"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    disabled={page >= totalPages}
                    className="mono-btn-secondary py-1 px-2 text-xs"
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
          </div>
        </section>
      </main>

      {/* Subtle Monochrome Toast */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 flex items-center gap-2 rounded-lg border border-zinc-500 bg-zinc-900 px-4 py-2.5 text-xs font-medium text-white shadow-lg">
          <Check className="h-3.5 w-3.5" />
          <span>{toast}</span>
        </div>
      )}

      {/* Drawers & Modals */}
      <RecordDrawer
        recordId={activeRecordId}
        onClose={() => setActiveRecordId(null)}
        onUpdated={() => {
          loadResults();
          loadMeta();
        }}
        onCopy={copyText}
      />

      <ExportModal
        open={exportOpen}
        onClose={() => setExportOpen(false)}
        categories={categories}
        selectedIds={selectedIds}
      />

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        settings={settings}
        categories={categories}
        onRefreshAll={() => {
          loadMeta();
          loadResults();
        }}
      />
    </div>
  );
};

export default App;
