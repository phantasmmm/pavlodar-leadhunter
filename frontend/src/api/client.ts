import type {
  AppSettings,
  BatchAnalysisStatus,
  BoundaryStatus,
  Category,
  CompanyDetail,
  OvertureCheckResult,
  PaginatedCompanies,
  SearchSession,
} from '../types';
import { staticApi } from './staticEngine';

export const IS_STATIC_MODE = import.meta.env.VITE_STATIC_MODE === 'true';

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });

  if (res.status === 204) {
    return undefined as unknown as T;
  }

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    const detail =
      typeof data === 'object' && data !== null && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : `Ошибка сервера (HTTP ${res.status})`;
    throw new ApiError(detail, res.status);
  }

  return data as T;
}

const localApi = {
  // Categories
  listCategories: () => request<Category[]>('/api/categories'),
  createCategory: (payload: {
    name: string;
    search_query: string;
    overture_categories?: string[];
    osm_tags?: string[];
    keywords?: string[];
  }) =>
    request<Category>('/api/categories', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteCategory: (id: number) => request<void>(`/api/categories/${id}`, { method: 'DELETE' }),

  // Parsing sessions
  listSessions: (limit = 15) => request<SearchSession[]>(`/api/search/sessions?limit=${limit}`),
  startParsing: (payload: {
    category_id?: number | null;
    custom_query?: string | null;
    sources: string[];
    max_results: number;
    auto_analyze?: boolean;
    force_refresh?: boolean;
  }) =>
    request<SearchSession>('/api/search/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  stopParsing: (id: number) =>
    request<SearchSession>(`/api/search/sessions/${id}/stop`, { method: 'POST' }),
  deleteSession: (id: number) =>
    request<void>(`/api/search/sessions/${id}`, { method: 'DELETE' }),

  // Results table
  listResults: (params: {
    search?: string;
    category_id?: number | '';
    source?: string;
    website_status?: string;
    no_website_only?: boolean;
    sort_by?: string;
    sort_dir?: 'asc' | 'desc';
    page?: number;
    page_size?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.category_id !== undefined && params.category_id !== '')
      qs.set('category_id', String(params.category_id));
    if (params.source) qs.set('source', params.source);
    if (params.website_status) qs.set('website_status', params.website_status);
    if (params.no_website_only) qs.set('no_website_only', 'true');
    if (params.sort_by) qs.set('sort_by', params.sort_by);
    if (params.sort_dir) qs.set('sort_dir', params.sort_dir);
    if (params.page) qs.set('page', String(params.page));
    if (params.page_size) qs.set('page_size', String(params.page_size));
    return request<PaginatedCompanies>(`/api/companies?${qs.toString()}`);
  },
  getRecord: (id: number) => request<CompanyDetail>(`/api/companies/${id}`),
  updateRecord: (id: number, payload: { website?: string; phone?: string; email?: string }) =>
    request<CompanyDetail>(`/api/companies/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  analyzeRecord: (id: number) =>
    request<CompanyDetail>(`/api/companies/${id}/analyze`, { method: 'POST' }),
  startBatchAnalysis: (payload: { company_ids?: number[]; only_unanalyzed?: boolean }) =>
    request<BatchAnalysisStatus>('/api/companies/analyze-batch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getBatchAnalysisStatus: () => request<BatchAnalysisStatus>('/api/companies/analyze-batch/status'),
  deduplicate: () =>
    request<{ checked: number; removed: number; remaining: number }>('/api/companies/deduplicate', {
      method: 'POST',
    }),
  deleteBatch: (ids: number[]) =>
    request<{ deleted: number }>('/api/companies/delete-batch', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  deleteRecord: (id: number) => request<void>(`/api/companies/${id}`, { method: 'DELETE' }),

  // Settings & freshness
  getSettings: () => request<AppSettings>('/api/settings'),
  updateSettings: (payload: Record<string, unknown>) =>
    request<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  checkOverture: () => request<OvertureCheckResult>('/api/settings/check-overture', { method: 'POST' }),
  refreshBoundary: () =>
    request<BoundaryStatus>('/api/settings/refresh-boundary', { method: 'POST' }),

  // Export URL & download helper
  getExportUrl: (params: {
    format: 'csv' | 'xlsx' | 'json';
    scope?: 'all' | 'no_website' | 'high_priority' | 'category' | 'selected';
    category_id?: number;
    ids?: number[];
  }) => {
    const qs = new URLSearchParams({ format: params.format });
    if (params.ids && params.ids.length > 0) {
      qs.set('scope', 'selected');
      qs.set('ids', params.ids.join(','));
    } else {
      qs.set('scope', params.scope || 'all');
      if (params.scope === 'category' && params.category_id) {
        qs.set('category_id', String(params.category_id));
      }
    }
    return `/api/export?${qs.toString()}`;
  },

  downloadExport: async (params: {
    format: 'csv' | 'xlsx' | 'json';
    scope?: 'all' | 'no_website' | 'high_priority' | 'category' | 'selected';
    category_id?: number;
    ids?: number[];
  }) => {
    const url = localApi.getExportUrl(params);
    const link = document.createElement('a');
    link.href = url;
    link.download = '';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  },
};

export const api = IS_STATIC_MODE
  ? {
      ...staticApi,
      getExportUrl: localApi.getExportUrl,
    }
  : localApi;

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  });
}
