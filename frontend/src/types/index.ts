export interface ScoreReason {
  code: string;
  label: string;
  points: number;
  detail: string;
}

export interface WebsiteAnalysis {
  id: number;
  url_checked: string;
  final_url: string | null;
  is_reachable: boolean;
  http_status: number | null;
  error_message: string | null;
  uses_https: boolean;
  response_time_ms: number | null;
  page_size_kb: number | null;
  has_viewport_meta: boolean;
  has_responsive_css: boolean;
  mobile_friendly: boolean;
  has_title: boolean;
  page_title: string | null;
  has_main_sections: boolean;
  detected_sections: string[];
  navigation_score: number | null;
  navigation_details: string | null;
  has_contacts: boolean;
  detected_contacts: {
    phones?: string[];
    emails?: string[];
    messengers?: string[];
    has_contact_page?: boolean;
  };
  is_social_or_directory_only: boolean;
  lighthouse_used: boolean;
  lighthouse_performance: number | null;
  lighthouse_mobile_score: number | null;
  lighthouse_accessibility: number | null;
  lighthouse_seo: number | null;
  lighthouse_error: string | null;
  quality_summary: string | null;
  checked_at: string;
}

export type WebsiteStatus =
  | 'no_website'
  | 'needs_review'
  | 'unreachable'
  | 'modern_working'
  | 'contacts_unavailable';

export interface CompanySummary {
  id: number;
  external_id: string;
  source: string;
  source_label: string;
  merged_sources: string[];
  name: string;
  alternate_names: string[];
  category_id: number | null;
  category_name: string;
  primary_raw_category: string | null;
  address: string | null;
  locality: string | null;
  phone: string | null;
  website: string | null;
  source_url: string | null;
  confidence: number | null;
  operating_status: string | null;
  dataset_version: string | null;
  source_updated_at: string | null;
  website_status: WebsiteStatus;
  website_status_label: string;
  lead_score: number;
  lead_priority: 'high' | 'medium' | 'low';
  score_reasons: ScoreReason[];
  discovered_at: string;
  updated_at: string;
  last_analyzed_at: string | null;
}

export interface RawSourceRecord {
  dataset?: string;
  record_id?: string;
  license?: string;
  update_time?: string;
  confidence?: number;
  attribution?: string;
}

export interface CompanyDetail extends CompanySummary {
  secondary_categories: string[];
  phones: string[];
  websites: string[];
  socials: string[];
  email: string | null;
  latitude: number | null;
  longitude: number | null;
  raw_sources: RawSourceRecord[];
  latest_analysis: WebsiteAnalysis | null;
}

export interface PaginatedCompanies {
  items: CompanySummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Category {
  id: number;
  slug: string;
  name: string;
  search_query: string;
  overture_categories: string[];
  osm_tags: string[];
  keywords: string[];
  is_default: boolean;
  is_active: boolean;
  company_count: number;
}

export interface SearchSession {
  id: number;
  source: string;
  sources: string[];
  dataset_version: string | null;
  boundary_mode: string;
  category_id: number | null;
  category_name: string;
  query: string;
  city: string;
  status: 'pending' | 'running' | 'stopped' | 'completed' | 'failed';
  is_live_running: boolean;
  max_results: number;
  current_page: number;
  total_available: number | null;
  processed_count: number;
  created_count: number;
  updated_count: number;
  merged_count: number;
  skipped_duplicates: number;
  error_count: number;
  auto_analyze: boolean;
  error_message: string | null;
  warnings: string[];
  started_at: string;
  finished_at: string | null;
}

export interface BoundaryStatus {
  available: boolean;
  city: string;
  mode: string;
  is_exact_admin_boundary: boolean;
  display_name: string;
  source: string | null;
  osm_type: string | null;
  osm_id: string | null;
  bbox: number[] | null;
  area_km2: number | null;
  fetched_at: string | null;
  age_days?: number | null;
  is_stale?: boolean;
  warning: string | null;
}

export interface OvertureCheckResult {
  ok: boolean;
  latest_release: string | null;
  parquet_uri: string | null;
  cloud_provider: string;
  message: string;
}

export interface AppSettings {
  city_name: string;
  country_name: string;
  overture_stac_url: string;
  overture_cloud_provider: 's3' | 'azure';
  overture_min_confidence: number;
  overture_include_closed: boolean;
  overture_timeout_sec: number;
  overpass_url: string;
  overpass_timeout_sec: number;
  overpass_request_delay_sec: number;
  osm_local_file: string;
  custom_bbox: string;
  use_custom_bbox: boolean;
  boundary: BoundaryStatus;
  analyzer_timeout_sec: number;
  analyzer_use_lighthouse: boolean;
  analyzer_auto_analyze_on_search: boolean;
  lighthouse_available: boolean;
  lighthouse_status_message: string;
}

export interface BatchAnalysisStatus {
  running: boolean;
  total: number;
  completed: number;
  current_company: string | null;
}
