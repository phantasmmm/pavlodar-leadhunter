import React, { useState } from 'react';
import { Download, FileCode, FileSpreadsheet, FileText, X } from 'lucide-react';
import { api } from '../api/client';
import type { Category } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  categories: Category[];
  selectedIds: number[];
}

export const ExportModal: React.FC<Props> = ({ open, onClose, categories, selectedIds }) => {
  const hasSelected = selectedIds.length > 0;
  const [format, setFormat] = useState<'xlsx' | 'csv' | 'json'>('xlsx');
  const [scope, setScope] = useState<'selected' | 'all' | 'no_website' | 'high_priority' | 'category'>(
    hasSelected ? 'selected' : 'all',
  );
  const [categoryId, setCategoryId] = useState<number>(categories[0]?.id ?? 0);

  if (!open) return null;

  const handleDownload = () => {
    const url = api.getExportUrl({
      format,
      scope: scope === 'selected' ? 'selected' : scope,
      category_id: scope === 'category' ? categoryId || categories[0]?.id : undefined,
      ids: scope === 'selected' ? selectedIds : undefined,
    });
    const link = document.createElement('a');
    link.href = url;
    link.download = '';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    onClose();
  };

  const scopeOptions = [
    ...(hasSelected
      ? [
          {
            id: 'selected' as const,
            title: `Только выбранные строки (${selectedIds.length})`,
            desc: 'Экспортировать отмеченные в таблице записи',
          },
        ]
      : []),
    { id: 'all' as const, title: 'Все результаты', desc: 'Полная таблица собранных организаций' },
    { id: 'no_website' as const, title: 'Только без сайта', desc: 'Организации без указанного сайта' },
    { id: 'high_priority' as const, title: 'Высокий приоритет (Score ≥ 70)', desc: 'Наиболее перспективные записи' },
    { id: 'category' as const, title: 'По выбранной категории', desc: 'Выгрузка одной категории' },
  ];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4">
      <div className="mono-panel w-full max-w-lg p-6">
        <div className="flex items-center justify-between border-b border-line pb-4">
          <div>
            <h3 className="text-base font-semibold text-white">Экспорт и сохранение результатов</h3>
            <p className="mt-0.5 text-xs text-zinc-400">
              Сохраняется полная структура полей, координаты, источники и лицензия ODbL
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 transition-colors hover:bg-surface hover:text-white"
            aria-label="Закрыть"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-5 space-y-5">
          <div>
            <label className="mb-2 block text-[11px] font-medium uppercase tracking-wider text-zinc-400">
              Формат
            </label>
            <div className="grid grid-cols-3 gap-2.5">
              {[
                { id: 'xlsx' as const, label: 'Excel (.xlsx)', sub: 'Таблица + фильтры', icon: FileSpreadsheet },
                { id: 'csv' as const, label: 'CSV (.csv)', sub: 'UTF-8 BOM', icon: FileText },
                { id: 'json' as const, label: 'JSON (.json)', sub: 'Полный снимок', icon: FileCode },
              ].map(({ id, label, sub, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setFormat(id)}
                  className={`flex flex-col items-start gap-1 rounded-lg border p-3 text-left transition-colors ${
                    format === id
                      ? 'border-white bg-zinc-900 text-white'
                      : 'border-line bg-surface text-zinc-400 hover:border-lineStrong hover:text-zinc-200'
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  <span className="text-xs font-medium">{label}</span>
                  <span className="text-[11px] text-zinc-500">{sub}</span>
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-2 block text-[11px] font-medium uppercase tracking-wider text-zinc-400">
              Выборка записей
            </label>
            <div className="space-y-1.5">
              {scopeOptions.map((opt) => (
                <label
                  key={opt.id}
                  className={`flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors ${
                    scope === opt.id
                      ? 'border-zinc-400 bg-surface'
                      : 'border-line bg-panel hover:border-lineStrong'
                  }`}
                >
                  <input
                    type="radio"
                    name="export_scope"
                    checked={scope === opt.id}
                    onChange={() => setScope(opt.id)}
                    className="mt-0.5 accent-white"
                  />
                  <div>
                    <div className="text-xs font-medium text-white">{opt.title}</div>
                    <div className="text-[11px] text-zinc-500">{opt.desc}</div>
                  </div>
                </label>
              ))}
            </div>
          </div>

          {scope === 'category' && (
            <div>
              <label className="mb-1.5 block text-xs text-zinc-400">Категория</label>
              <select
                value={categoryId || categories[0]?.id || ''}
                onChange={(e) => setCategoryId(Number(e.target.value))}
                className="mono-input"
              >
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.company_count})
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="mt-6 flex items-center justify-end gap-2.5 border-t border-line pt-4">
          <button type="button" onClick={onClose} className="mono-btn-secondary">
            Отмена
          </button>
          <button
            type="button"
            onClick={handleDownload}
            disabled={scope === 'category' && categories.length === 0}
            className="mono-btn-primary"
          >
            <Download className="h-4 w-4" />
            Скачать {format.toUpperCase()}
          </button>
        </div>
      </div>
    </div>
  );
};
