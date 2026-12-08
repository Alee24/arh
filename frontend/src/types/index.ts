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
    extracted_excerpts?: number;
    collected_words?: number;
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
  operating_mode?: string;
  status: string;
  total_discovered: number;
  total_eligible: number;
  downloads_completed: number;
  downloads_remaining: number;
  downloads_failed: number;
  duplicates_skipped: number;
  excerpts_extracted?: number;
  excerpts_rejected?: number;
  words_collected?: number;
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
  total_excerpts?: number;
  total_words?: number;
  export_dir?: string | null;
  has_manifest: boolean;
  has_methodology: boolean;
  created_at: string;
  updated_at: string;
}

export interface ExtractedExcerptRow {
  id: number;
  sample_id: string;
  document_id: number;
  document_title: string;
  author: string;
  institution: string;
  country: string;
  faculty: string;
  department: string;
  academic_discipline: string;
  document_type: string;
  publication_date: string;
  accession_date: string;
  availability_date: string;
  date_precision: string;
  date_source: string;
  repository_url: string;
  submission_url: string;
  source_file_url: string;
  source_file_sha256: string;
  section_name: string;
  chapter_name: string;
  start_page: number | string;
  end_page: number | string;
  start_word_offset: number;
  end_word_offset: number;
  target_word_count: number;
  actual_word_count: number;
  excerpt_text: string;
  original_excerpt_text: string;
  language: string;
  language_confidence: number;
  extraction_strategy: string;
  extraction_method: string;
  extraction_seed: number;
  quality_score: number;
  validation_status: string;
  rejection_reasons: string[];
  contamination_flags: string[];
  quality_metrics?: Record<string, any>;
  ocr_used: boolean;
  ocr_confidence: number | string;
  duplicate_group_id: string;
  overlap_group_id: string;
  is_duplicate: boolean;
  is_nested: boolean;
  pii_detected: boolean;
  pii_types: string[];
  license: string;
  rights_status: string;
  authorship_label: string;
  label_provenance: string;
  verification_status: string;
  review_notes?: string | null;
  reviewed_at?: string | null;
  extraction_date: string;
  dataset_version: string;
  dataset_split: string;
  has_linguistic_features: boolean;
  linguistic_features?: Record<string, any> | null;
  revisions?: {
    id: number;
    action: string;
    previous_text?: string | null;
    new_text?: string | null;
    previous_status?: string | null;
    new_status?: string | null;
    notes?: string | null;
    created_at: string;
  }[];
}
