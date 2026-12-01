import React, { useEffect, useState } from 'react';
import {
  Check,
  Copy,
  Edit3,
  ExternalLink,
  Globe,
  MapPin,
  RefreshCw,
  Save,
  Trash2,
  X,
} from 'lucide-react';
import { api, formatDateTime } from '../api/client';
import type { CompanyDetail } from '../types';

interface Props {
  recordId: number | null;
  onClose: () => void;
  onUpdated: () => void;
  onCopy: (text: string, label?: string) => void;
}

export const RecordDrawer: React.FC<Props> = ({ recordId, onClose, onUpdated, onCopy }) => {
  const [record, setRecord] = useState<CompanyDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editWebsite, setEditWebsite] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [editEmail, setEditEmail] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!recordId) {
      setRecord(null);
      setEditing(false);
      return;
    }
    setLoading(true);
    setError(null);
    api
      .getRecord(recordId)
      .then((data) => {
        setRecord(data);
        setEditWebsite(data.website || '');
        setEditPhone(data.phone || '');
        setEditEmail(data.email || '');
      })
      .catch((e) => setError(e instanceof Error ? e.message : 'Ошибка загрузки записи.'))
      .finally(() => setLoading(false));
  }, [recordId]);

  if (!recordId) return null;

  const handleAnalyze = async () => {
    if (!record) return;
    setAnalyzing(true);
    setError(null);
    try {
      const updated = await api.analyzeRecord(record.id);
      setRecord(updated);
      onUpdated();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось проверить сайт.');
    } finally {
      setAnalyzing(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!record) return;
    setError(null);
    try {
      const updated = await api.updateRecord(record.id, {
        website: editWebsite,
        phone: editPhone,
        email: editEmail,
      });
      setRecord(updated);
      setEditing(false);
      onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось сохранить изменения.');
    }
  };

  const handleDelete = async () => {
    if (!record) return;
    if (!window.confirm(`Удалить «${record.name}» из базы?`)) return;
    await api.deleteRecord(record.id);
    onUpdated();
    onClose();
  };

  const analysis = record?.latest_analysis;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/75" onClick={onClose}>
      <div
        className="flex h-full w-full max-w-xl flex-col border-l border-line bg-panel"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold text-white">
              {record?.name || 'Загрузка...'}
            </h2>
            {record && (
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
                <span>{record.category_name}</span>
                <span>•</span>
                <span>{record.merged_sources.join(' + ')}</span>
                {record.confidence !== null && (
                  <>
                    <span>•</span>
                    <span className="tabular-nums">conf {Math.round(record.confidence * 100)}%</span>
                  </>
                )}
              </div>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-surface hover:text-white"
            aria-label="Закрыть"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {loading && !record ? (
            <div className="py-12 text-center text-sm text-zinc-500">Загрузка карточки...</div>
          ) : error && !record ? (
            <div className="rounded-lg border border-lineStrong bg-surface p-4 text-xs text-zinc-300">
              {error}
            </div>
          ) : record ? (
            <>
              {error && (
                <div className="rounded-lg border border-zinc-600 bg-surface p-3 text-xs text-zinc-200">
                  {error}
                </div>
              )}

              {/* Actions */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={handleAnalyze}
                  disabled={analyzing}
                  className="mono-btn-primary py-1.5 text-xs"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${analyzing ? 'animate-spin' : ''}`} />
                  {analyzing ? 'Проверка...' : record.website ? 'Проверить сайт' : 'Пересчитать Score'}
                </button>
                <button
                  onClick={() => setEditing((v) => !v)}
                  className="mono-btn-secondary py-1.5 text-xs"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                  {editing ? 'Отмена' : 'Редактировать'}
                </button>
                {record.source_url && (
                  <a
                    href={record.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="mono-btn-secondary py-1.5 text-xs"
                  >
                    На карте OSM
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                )}
                <button
                  onClick={handleDelete}
                  className="mono-btn-ghost ml-auto text-zinc-500 hover:text-white"
                  title="Удалить запись"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>

              {/* Edit contacts */}
              {editing && (
                <form onSubmit={handleSave} className="rounded-lg border border-line bg-surface p-4 space-y-3">
                  <div>
                    <label className="mb-1 block text-xs text-zinc-400">Сайт</label>
                    <input
                      value={editWebsite}
                      onChange={(e) => setEditWebsite(e.target.value)}
                      placeholder="https://example.kz"
                      className="mono-input"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="mb-1 block text-xs text-zinc-400">Телефон</label>
                      <input
                        value={editPhone}
                        onChange={(e) => setEditPhone(e.target.value)}
                        className="mono-input"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-zinc-400">Email</label>
                      <input
                        value={editEmail}
                        onChange={(e) => setEditEmail(e.target.value)}
                        className="mono-input"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="submit" className="mono-btn-primary py-1.5 text-xs">
                      <Save className="h-3.5 w-3.5" />
                      Сохранить
                    </button>
                  </div>
                </form>
              )}

              {/* Parsed fields */}
              <div className="rounded-lg border border-line bg-surface/60 divide-y divide-line text-xs">
                {[
                  {
                    label: 'Телефон',
                    value: record.phones.length > 0 ? record.phones.join(', ') : record.phone,
                    copyable: true,
                  },
                  { label: 'Сайт', value: record.website, copyable: true, isLink: true },
                  { label: 'Email', value: record.email, copyable: true },
                  {
                    label: 'Адрес',
                    value: [record.address, record.locality].filter(Boolean).join(', ') || null,
                    copyable: true,
                  },
                  {
                    label: 'Альт. названия',
                    value: record.alternate_names.length > 0 ? record.alternate_names.join(', ') : null,
                  },
                  {
                    label: 'Соцсети',
                    value: record.socials.length > 0 ? record.socials.join(', ') : null,
                    copyable: true,
                  },
                  {
                    label: 'Координаты',
                    value:
                      record.latitude !== null && record.longitude !== null
                        ? `${record.latitude.toFixed(5)}, ${record.longitude.toFixed(5)}`
                        : null,
                    copyable: true,
                  },
                  { label: 'ID записи', value: record.external_id, mono: true, copyable: true },
                  { label: 'Исходная категория', value: record.primary_raw_category, mono: true },
                  { label: 'Статус работы', value: record.operating_status },
                  { label: 'Дата данных источника', value: record.source_updated_at || record.dataset_version },
                  { label: 'Дата парсинга', value: formatDateTime(record.discovered_at) },
                ].map((row) => (
                  <div key={row.label} className="flex items-start justify-between gap-3 px-3.5 py-2.5">
                    <span className="shrink-0 text-zinc-500">{row.label}</span>
                    <div className="flex items-center gap-1.5 text-right min-w-0">
                      {row.value ? (
                        <>
                          {row.isLink ? (
                            <a
                              href={row.value.startsWith('http') ? row.value : `https://${row.value}`}
                              target="_blank"
                              rel="noreferrer"
                              className="truncate text-white underline underline-offset-2"
                            >
                              {row.value}
                            </a>
                          ) : (
                            <span
                              className={`break-all text-zinc-100 ${row.mono ? 'font-mono text-[11px]' : ''}`}
                            >
                              {row.value}
                            </span>
                          )}
                          {row.copyable && (
                            <button
                              onClick={() => onCopy(row.value!, row.label)}
                              className="shrink-0 rounded p-1 text-zinc-500 hover:bg-surfaceHover hover:text-white"
                              title="Копировать"
                            >
                              <Copy className="h-3 w-3" />
                            </button>
                          )}
                        </>
                      ) : (
                        <span className="text-zinc-600">—</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {/* Lead Score breakdown */}
              <div className="rounded-lg border border-line bg-surface/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium uppercase tracking-wider text-zinc-400">
                    Lead Score
                  </span>
                  <span className="text-lg font-semibold tabular-nums text-white">
                    {record.lead_score} / 100
                  </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                  <div
                    className="h-full bg-white"
                    style={{ width: `${Math.min(100, Math.max(0, record.lead_score))}%` }}
                  />
                </div>
                <div className="space-y-1.5">
                  {record.score_reasons.map((r, i) => (
                    <div key={i} className="flex items-start justify-between gap-2 text-xs">
                      <div>
                        <div className="text-zinc-200">{r.label}</div>
                        <div className="text-[11px] text-zinc-500">{r.detail}</div>
                      </div>
                      <span className="shrink-0 font-mono text-zinc-300">
                        {r.points > 0 ? `+${r.points}` : r.points}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Website technical audit */}
              {analysis && (
                <div className="rounded-lg border border-line bg-surface/60 p-4 space-y-3 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 font-medium text-white">
                      <Globe className="h-3.5 w-3.5" />
                      Анализ сайта
                    </span>
                    <span className="text-[11px] text-zinc-500">
                      {formatDateTime(analysis.checked_at)}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    <div className="rounded border border-line bg-panel px-2.5 py-2">
                      <span className="text-zinc-500">Доступность: </span>
                      <span className="text-white">
                        {analysis.is_reachable ? `HTTP ${analysis.http_status || 200}` : 'Не открывается'}
                      </span>
                    </div>
                    <div className="rounded border border-line bg-panel px-2.5 py-2">
                      <span className="text-zinc-500">HTTPS: </span>
                      <span className="text-white">{analysis.uses_https ? 'Да' : 'Нет'}</span>
                    </div>
                    <div className="rounded border border-line bg-panel px-2.5 py-2">
                      <span className="text-zinc-500">Мобильность: </span>
                      <span className="text-white">{analysis.mobile_friendly ? 'Да' : 'Слабая'}</span>
                    </div>
                    <div className="rounded border border-line bg-panel px-2.5 py-2">
                      <span className="text-zinc-500">Отклик: </span>
                      <span className="text-white tabular-nums">
                        {analysis.response_time_ms !== null ? `${analysis.response_time_ms} мс` : '—'}
                      </span>
                    </div>
                  </div>
                  {analysis.quality_summary && (
                    <p className="leading-relaxed text-zinc-400">{analysis.quality_summary}</p>
                  )}
                </div>
              )}

              {/* Provenance */}
              {record.raw_sources.length > 0 && (
                <div className="rounded-lg border border-line bg-surface/40 p-3.5 text-[11px] text-zinc-500 space-y-1">
                  <div className="inline-flex items-center gap-1.5 font-medium text-zinc-300">
                    <MapPin className="h-3 w-3" />
                    Происхождение записи
                  </div>
                  {record.raw_sources.map((s, idx) => (
                    <div key={idx} className="font-mono break-all">
                      {s.dataset || 'source'}
                      {s.record_id ? ` • ${s.record_id}` : ''}
                      {s.license ? ` • ${s.license}` : ''}
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
};
