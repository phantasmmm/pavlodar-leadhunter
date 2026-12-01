import React, { useEffect, useState } from 'react';
import { Check, MapPin, Plus, RefreshCw, Save, Trash2, X } from 'lucide-react';
import { api } from '../api/client';
import type { AppSettings, Category, OvertureCheckResult } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  settings: AppSettings | null;
  categories: Category[];
  onRefreshAll: () => void;
}

export const SettingsModal: React.FC<Props> = ({
  open,
  onClose,
  settings,
  categories,
  onRefreshAll,
}) => {
  const [cloudProvider, setCloudProvider] = useState<'s3' | 'azure'>('s3');
  const [minConfidence, setMinConfidence] = useState(0);
  const [overpassUrl, setOverpassUrl] = useState('https://overpass-api.de/api/interpreter');
  const [osmLocalFile, setOsmLocalFile] = useState('');
  const [customBbox, setCustomBbox] = useState('');
  const [useCustomBbox, setUseCustomBbox] = useState(false);

  const [saving, setSaving] = useState(false);
  const [checkingOverture, setCheckingOverture] = useState(false);
  const [overtureRes, setOvertureRes] = useState<OvertureCheckResult | null>(null);
  const [refreshingBoundary, setRefreshingBoundary] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [newCatName, setNewCatName] = useState('');
  const [newCatQuery, setNewCatQuery] = useState('');

  useEffect(() => {
    if (!settings) return;
    setCloudProvider(settings.overture_cloud_provider);
    setMinConfidence(settings.overture_min_confidence);
    setOverpassUrl(settings.overpass_url);
    setOsmLocalFile(settings.osm_local_file);
    setCustomBbox(settings.custom_bbox);
    setUseCustomBbox(settings.use_custom_bbox);
  }, [settings, open]);

  if (!open) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      await api.updateSettings({
        overture_cloud_provider: cloudProvider,
        overture_min_confidence: minConfidence,
        overpass_url: overpassUrl.trim(),
        osm_local_file: osmLocalFile.trim(),
        custom_bbox: customBbox.trim(),
        use_custom_bbox: useCustomBbox,
      });
      setMessage('Настройки сохранены.');
      onRefreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ошибка сохранения.');
    } finally {
      setSaving(false);
    }
  };

  const handleCheckOverture = async () => {
    setCheckingOverture(true);
    setError(null);
    try {
      const res = await api.checkOverture();
      setOvertureRes(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось проверить релиз Overture.');
    } finally {
      setCheckingOverture(false);
    }
  };

  const handleRefreshBoundary = async () => {
    setRefreshingBoundary(true);
    setError(null);
    setMessage(null);
    try {
      const b = await api.refreshBoundary();
      setMessage(`Граница обновлена: ${b.city} (${b.area_km2 ?? '—'} км²).`);
      onRefreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось обновить границу Павлодара.');
    } finally {
      setRefreshingBoundary(false);
    }
  };

  const handleAddCat = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newCatName.trim() || !newCatQuery.trim()) return;
    setError(null);
    try {
      await api.createCategory({
        name: newCatName.trim(),
        search_query: newCatQuery.trim(),
        keywords: [newCatQuery.trim().toLowerCase()],
      });
      setNewCatName('');
      setNewCatQuery('');
      onRefreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось добавить категорию.');
    }
  };

  const handleDeleteCat = async (id: number) => {
    try {
      await api.deleteCategory(id);
      onRefreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Ошибка удаления категории.');
    }
  };

  const boundary = settings?.boundary;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4" onClick={onClose}>
      <div
        className="mono-panel flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-line px-6 py-4">
          <div>
            <h2 className="text-base font-semibold text-white">Параметры источников и географии</h2>
            <p className="text-xs text-zinc-500">
              Бесплатные открытые источники: Overture Maps Places и OpenStreetMap (API-ключи не требуются)
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-surface hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {error && (
            <div className="rounded-lg border border-zinc-500 bg-surface p-3 text-xs text-white">
              {error}
            </div>
          )}
          {message && (
            <div className="flex items-center gap-2 rounded-lg border border-zinc-600 bg-surface p-3 text-xs text-zinc-200">
              <Check className="h-3.5 w-3.5" />
              {message}
            </div>
          )}

          <form onSubmit={handleSave} className="space-y-5">
            {/* Overture */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                  Overture Maps Places (DuckDB GeoParquet)
                </h3>
                <button
                  type="button"
                  onClick={handleCheckOverture}
                  disabled={checkingOverture}
                  className="mono-btn-secondary py-1 px-2.5 text-xs"
                >
                  <RefreshCw className={`h-3 w-3 ${checkingOverture ? 'animate-spin' : ''}`} />
                  Проверить свежий релиз
                </button>
              </div>

              {overtureRes && (
                <div className="rounded-lg border border-line bg-surface p-3 text-xs text-zinc-300">
                  {overtureRes.message}
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs text-zinc-400">Облачный источник</label>
                  <select
                    value={cloudProvider}
                    onChange={(e) => setCloudProvider(e.target.value as 's3' | 'azure')}
                    className="mono-input"
                  >
                    <option value="s3">Amazon S3 (us-west-2)</option>
                    <option value="azure">Microsoft Azure Blob</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-xs text-zinc-400">Мин. confidence (0–1)</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0}
                    max={1}
                    value={minConfidence}
                    onChange={(e) => setMinConfidence(Number(e.target.value))}
                    className="mono-input"
                  />
                </div>
              </div>
            </div>

            {/* Boundary */}
            <div className="space-y-3 border-t border-line pt-5">
              <div className="flex items-center justify-between">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-zinc-300">
                  <MapPin className="h-3.5 w-3.5" />
                  Граница Павлодара (GeoJSON)
                </h3>
                <button
                  type="button"
                  onClick={handleRefreshBoundary}
                  disabled={refreshingBoundary}
                  className="mono-btn-secondary py-1 px-2.5 text-xs"
                >
                  <RefreshCw className={`h-3 w-3 ${refreshingBoundary ? 'animate-spin' : ''}`} />
                  Обновить из OSM
                </button>
              </div>

              {boundary && (
                <div className="rounded-lg border border-line bg-surface p-3 text-xs text-zinc-300 space-y-1">
                  <div>
                    {boundary.is_exact_admin_boundary
                      ? `Точный полигон: ${boundary.display_name} (${boundary.area_km2 ?? '—'} км²)`
                      : boundary.warning || 'Точный полигон не загружен'}
                  </div>
                  {boundary.bbox && (
                    <div className="font-mono text-[11px] text-zinc-500">
                      BBOX: {boundary.bbox.join(', ')}
                      {boundary.age_days !== null && boundary.age_days !== undefined
                        ? ` • возраст кэша: ${boundary.age_days} дн.`
                        : ''}
                    </div>
                  )}
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs text-zinc-400">
                  Пользовательский BBOX (резерв: min_lon,min_lat,max_lon,max_lat)
                </label>
                <input
                  value={customBbox}
                  onChange={(e) => setCustomBbox(e.target.value)}
                  placeholder="76.86,52.19,77.20,52.45"
                  className="mono-input font-mono text-xs"
                />
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={useCustomBbox}
                  onChange={(e) => setUseCustomBbox(e.target.checked)}
                  className="accent-white"
                />
                Использовать пользовательский BBOX вместо полигона города
              </label>
            </div>

            {/* OpenStreetMap */}
            <div className="space-y-3 border-t border-line pt-5">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                OpenStreetMap (Overpass API / локальный файл)
              </h3>
              <div>
                <label className="mb-1 block text-xs text-zinc-400">Overpass URL</label>
                <input
                  value={overpassUrl}
                  onChange={(e) => setOverpassUrl(e.target.value)}
                  className="mono-input font-mono text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs text-zinc-400">
                  Локальный .osm.pbf или .geojson (опционально)
                </label>
                <input
                  value={osmLocalFile}
                  onChange={(e) => setOsmLocalFile(e.target.value)}
                  placeholder="Оставьте пустым для Overpass API"
                  className="mono-input font-mono text-xs"
                />
              </div>
            </div>

            <div className="flex justify-end">
              <button type="submit" disabled={saving} className="mono-btn-primary">
                <Save className="h-4 w-4" />
                {saving ? 'Сохранение...' : 'Сохранить параметры'}
              </button>
            </div>
          </form>

          {/* Compact category add/list */}
          <div className="space-y-3 border-t border-line pt-5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              Категории ({categories.length})
            </h3>
            <form onSubmit={handleAddCat} className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input
                value={newCatName}
                onChange={(e) => setNewCatName(e.target.value)}
                placeholder="Новая категория"
                className="mono-input text-xs"
              />
              <input
                value={newCatQuery}
                onChange={(e) => setNewCatQuery(e.target.value)}
                placeholder="Ключевое слово"
                className="mono-input text-xs"
              />
              <button type="submit" className="mono-btn-secondary text-xs">
                <Plus className="h-3.5 w-3.5" />
                Добавить
              </button>
            </form>
            <div className="flex flex-wrap gap-1.5 max-h-36 overflow-y-auto pt-1">
              {categories.map((c) => (
                <span key={c.id} className="mono-badge text-[11px]">
                  <span>{c.name}</span>
                  <span className="text-zinc-500">{c.company_count}</span>
                  {!c.is_default && (
                    <button
                      onClick={() => handleDeleteCat(c.id)}
                      className="text-zinc-500 hover:text-white"
                      title="Удалить"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
