export interface User {
  id: number;
  email: string;
  full_name: string;
  role: 'admin' | 'researcher' | 'viewer';
  is_active: boolean;
  created_at: string;
  last_login_at?: string | null;
}

export interface Repository {
  id: number;
  name: string;
  institution_id: number;
  institution_name?: string | null;
  base_url: string;
  entry_url: string;
  scope_type: string;
  platform_type: string;
  discovery_strategy: string;
  api_base_url?: string | null;
  oai_pmh_url?: string | null;
  robots_policy?: string | null;
  concurrency_limit: number;
  rate_limit_rps: number;
  output_directory?: string | null;
  allowed_formats: string[];
  include_supplementary: boolean;
  respect_robots_txt: boolean;
  last_discovered_at?: string | null;
  last_synced_at?: string | null;
  sync_schedule_cron?: string | null;
  status: string;
  stats: {
    communities: number;
    collections: number;
    submissions: number;
    downloaded_files: number;
  };
  created_at: string;
}

export interface DateFilterConfig {
  date_field: string;
  start_date?: string | null;
  end_date?: string | null;
  years?: number[];
  published_before?: string | null;
  uploaded_before?: string | null;
  exclude_missing_or_ambiguous: boolean;
}

export interface HarvestingJob {
  id: number;
  repository_id: number;
  repository_name?: string | null;
  institution_name?: string | null;
  job_type: string;
  status: string;
  total_discovered: number;
  total_eligible: number;
  downloads_completed: number;
  downloads_remaining: number;
  downloads_failed: number;
  duplicates_skipped: number;
  bytes_transferred: number;
  download_speed_bps: number;
  eta_seconds?: number | null;
  current_stage: string;
  current_item?: string | null;
  error_summary?: string | null;
  concurrency: number;
  rate_limit_rps: number;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
}

export interface DocumentRow {
  submission_id: number;
  document_file_id: number;
  title: string;
  authors: string[];
  supervisors: string[];
  abstract?: string | null;
  keywords: string[];
  institution?: string | null;
  repository?: string | null;
  department?: string | null;
  community?: string | null;
  collection?: string | null;
  document_type?: string | null;
  language?: string | null;
  publication_date?: string | null;
  submission_date?: string | null;
  accession_date?: string | null;
  availability_date?: string | null;
  modification_date?: string | null;
  download_date?: string | null;
  persistent_id?: string | null;
  doi?: string | null;
  handle?: string | null;
  submission_url: string;
  download_url?: string | null;
  license_name?: string | null;
  license_url?: string | null;
  rights_statement?: string | null;
  rights_compatible_ml?: boolean | null;
  file_format?: string | null;
  file_size_bytes?: number | null;
  sha256_checksum?: string | null;
  download_status?: string | null;
  local_path?: string | null;
  date_metadata_provenance?: Record<string, any>;
  raw_metadata?: Record<string, any>;
  normalized_metadata?: Record<string, any>;
  validation_status?: string;
  page_count?: number | null;
  word_count?: number | null;
  char_count?: number | null;
  detected_language?: string | null;
  extraction_quality_score?: number | null;
  used_ocr?: boolean;
  last_error?: string | null;
  extracted_text_preview?: string | null;
}

export interface ResearchDataset {
  id: number;
  name: string;
  version: string;
  description?: string | null;
  status: string;
  filter_config: Record<string, any>;
  text_processing_config: Record<string, any>;
  split_config: Record<string, any>;
  cutoff_date?: string | null;
  random_seed: number;
  software_version: string;
  total_documents: number;
  total_paragraphs: number;
  export_dir?: string | null;
  has_manifest: boolean;
  has_methodology: boolean;
  created_at: string;
  updated_at: string;
}
