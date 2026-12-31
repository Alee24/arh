import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Cpu,
  Download,
  FileSpreadsheet,
  FileUp,
  FlaskConical,
  FolderArchive,
  Loader2,
  Play,
  RefreshCw,
  Save,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Square,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { apiRequest, formatBytes, getToken, triggerBrowserDownload } from '../lib/api';
import type { Repository } from '../types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

const DETECTOR_FIELDS = [
  { key: 'drillbit_ai_pct', label: 'Drillbit (%)' },
  { key: 'turnitin_ai_pct', label: 'Turnitin (%)' },
  { key: 'gptzero_ai_pct', label: 'GPTZero / ChatGPT Zero (%)' },
  { key: 'quillbot_ai_pct', label: 'QuillBot (%)' },
  { key: 'copyleaks_ai_pct', label: 'Copyleaks (%)' },
] as const;

const DISCIPLINE_OPTIONS = [
  '',
  'Computing & Engineering',
  'Natural & Health Sciences',
  'Business & Economics',
  'Humanities, Education & Social Sciences',
];

const DOC_TYPE_OPTIONS = [
  '',
  'Undergraduate Project',
  "Master's Thesis",
  'Doctoral Dissertation',
];

function aiScoreBadgeClasses(score?: number | null): string {
  if (score === null || score === undefined) {
    return 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300';
  }
  if (score >= 50) {
    return 'bg-red-100 text-red-800 border border-red-200 dark:bg-red-950/70 dark:text-red-300 dark:border-red-900';
  }
  if (score >= 20) {
    return 'bg-amber-100 text-amber-800 border border-amber-200 dark:bg-amber-950/70 dark:text-amber-300 dark:border-amber-900';
  }
  return 'bg-emerald-100 text-emerald-800 border border-emerald-200 dark:bg-emerald-950/70 dark:text-emerald-300 dark:border-emerald-900';
}

export const FeatureExtractorPage: React.FC = () => {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [report, setReport] = useState<any | null>(null);
  const [docs, setDocs] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);

  // Scope filters, data-cleaning criteria & sorting
  const [search, setSearch] = useState('');
  const [repoFilter, setRepoFilter] = useState('');
  const [campaignFilter, setCampaignFilter] = useState('');
  const [includedOnly, setIncludedOnly] = useState(false);
  const [forceReextract, setForceReextract] = useState(false);
  const [includeInternalAiCsv, setIncludeInternalAiCsv] = useState(true);
  const [sortBy, setSortBy] = useState<string>('ai_score');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [highAiThreshold, setHighAiThreshold] = useState<number>(50);
  const [filterHighAiOnly, setFilterHighAiOnly] = useState(false);

  // Pre-scan data-cleaning filters (size KB, word count, year, non-academic junk)
  const [minSizeKb, setMinSizeKb] = useState('');
  const [maxSizeKb, setMaxSizeKb] = useState('');
  const [minWords, setMinWords] = useState('');
  const [maxWords, setMaxWords] = useState('');
  const [minYear, setMinYear] = useState('');
  const [maxYear, setMaxYear] = useState('');
  const [missingOrPostDate, setMissingOrPostDate] = useState(false);
  const [nonAcademicOnly, setNonAcademicOnly] = useState(false);

  // Multi-select & bulk delete state
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [deletingBulk, setDeletingBulk] = useState(false);

  // Editable document metadata inside Inspector Modal
  const [metaForm, setMetaForm] = useState<Record<string, string>>({});
  const [savingMeta, setSavingMeta] = useState(false);

  // Active tab
  const [activeTab, setActiveTab] = useState<'documents' | 'report' | 'detectors'>('documents');

  // Background job polling (Feature Extraction & Internal AI Scanner)
  const [jobProgress, setJobProgress] = useState<any | null>(null);
  const [aiScanProgress, setAiScanProgress] = useState<any | null>(null);
  const [startingExtract, setStartingExtract] = useState(false);
  const [stoppingExtract, setStoppingExtract] = useState(false);
  const [startingAiScan, setStartingAiScan] = useState(false);
  const [stoppingAiScan, setStoppingAiScan] = useState(false);
  const [bgRunner, setBgRunner] = useState<any | null>(null);
  const [updatingBgRunner, setUpdatingBgRunner] = useState(false);
  const [savedSnapshots, setSavedSnapshots] = useState<any[]>([]);
  const [savingSnapshot, setSavingSnapshot] = useState(false);
  const [showSnapshots, setShowSnapshots] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [exportingHighAi, setExportingHighAi] = useState<'csv' | 'pdfs' | null>(null);
  const [importingCsv, setImportingCsv] = useState(false);
  const [loading, setLoading] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Feature Inspector & Detector Entry Modal
  const [inspectDetail, setInspectDetail] = useState<any | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detForm, setDetForm] = useState<Record<string, string>>({});
  const [savingDet, setSavingDet] = useState(false);

  // Single-Document Internal AI Scanner Inspector Modal
  const [aiModalData, setAiModalData] = useState<any | null>(null);
  const [aiFeatureFilter, setAiFeatureFilter] = useState<'all' | 'up' | 'down'>('all');
  const [scanningDocId, setScanningDocId] = useState<number | null>(null);
  const [scanningDesklib, setScanningDesklib] = useState(false);

  // Upload Document Modal
  const [showUploadModal, setShowUploadModal] = useState(false);
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [uploadUniversity, setUploadUniversity] = useState('University of Nairobi');
  const [uploadDatePub, setUploadDatePub] = useState('2018');
  const [uploadDiscipline, setUploadDiscipline] = useState('');
  const [uploadDocType, setUploadDocType] = useState("Master's Thesis");
  const [uploadRunAi, setUploadRunAi] = useState(true);
  const [uploadIsAiRef, setUploadIsAiRef] = useState(false);
  const [uploadingDocs, setUploadingDocs] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
  const aiPollTimerRef = useRef<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const buildFilterQs = (includePaging = false) => {
    const qs = new URLSearchParams();
    if (repoFilter) qs.set('repository_id', repoFilter);
    if (campaignFilter) qs.set('campaign_id', campaignFilter);
    if (includedOnly) qs.set('included_only', 'true');
    if (search.trim()) qs.set('search', search.trim());
    if (includePaging) {
      qs.set('page', String(page));
      qs.set('page_size', String(pageSize));
      qs.set('sort_by', sortBy);
      qs.set('sort_dir', sortDir);
      if (filterHighAiOnly) qs.set('min_internal_ai_pct', String(highAiThreshold));
      if (minSizeKb.trim() !== '') qs.set('min_size_kb', minSizeKb.trim());
      if (maxSizeKb.trim() !== '') qs.set('max_size_kb', maxSizeKb.trim());
      if (minWords.trim() !== '') qs.set('min_words', minWords.trim());
      if (maxWords.trim() !== '') qs.set('max_words', maxWords.trim());
      if (minYear.trim() !== '') qs.set('min_year', minYear.trim());
      if (maxYear.trim() !== '') qs.set('max_year', maxYear.trim());
      if (missingOrPostDate) qs.set('missing_or_post_cutoff_date', 'true');
      if (nonAcademicOnly) qs.set('non_academic_only', 'true');
    }
    return qs.toString();
  };

  const toggleSortColumn = (col: string) => {
    setPage(1);
    if (sortBy === col) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(col);
      setSortDir(col === 'file_name' || col === 'university' ? 'asc' : 'desc');
    }
  };

  const renderSortIcon = (col: string) => {
    if (sortBy !== col) return <ArrowUpDown className="h-3 w-3 opacity-40" />;
    return sortDir === 'asc' ? (
      <ArrowUp className="h-3 w-3 text-brand-600" />
    ) : (
      <ArrowDown className="h-3 w-3 text-brand-600" />
    );
  };

  const resetCleaningFilters = () => {
    setSearch('');
    setRepoFilter('');
    setCampaignFilter('');
    setIncludedOnly(false);
    setFilterHighAiOnly(false);
    setMinSizeKb('');
    setMaxSizeKb('');
    setMinWords('');
    setMaxWords('');
    setMinYear('');
    setMaxYear('');
    setMissingOrPostDate(false);
    setNonAcademicOnly(false);
    setSelectedIds(new Set());
    setSelectAllMatching(false);
    setPage(1);
  };

  const toggleSelectRow = (id: number) => {
    setSelectAllMatching(false);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectPage = () => {
    const pageIds = docs.map((d) => d.document_file_id);
    const allSelectedOnPage = pageIds.length > 0 && pageIds.every((id) => selectedIds.has(id));
    setSelectAllMatching(false);
    if (allSelectedOnPage) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(pageIds));
    }
  };

  const handleBulkDelete = async () => {
    const countToDelete = selectAllMatching ? total : selectedIds.size;
    if (countToDelete === 0) return;
    const confirmed = window.confirm(
      selectAllMatching
        ? `Permanently delete ALL ${total.toLocaleString()} document(s) matching your current filter criteria (from both database and disk)? This cannot be undone.`
        : `Permanently delete ${selectedIds.size.toLocaleString()} selected document(s) from database and disk? This cannot be undone.`
    );
    if (!confirmed) return;

    setDeletingBulk(true);
    setError(null);
    try {
      const payload: Record<string, any> = {
        delete_all_matching: selectAllMatching,
        delete_disk_files: true,
      };
      if (selectAllMatching) {
        if (repoFilter) payload.repository_id = Number(repoFilter);
        if (campaignFilter) payload.campaign_id = Number(campaignFilter);
        if (includedOnly) payload.included_only = true;
        if (search.trim()) payload.search = search.trim();
        if (filterHighAiOnly) payload.min_internal_ai_pct = highAiThreshold;
        if (minSizeKb.trim() !== '') payload.min_size_kb = Number(minSizeKb);
        if (maxSizeKb.trim() !== '') payload.max_size_kb = Number(maxSizeKb);
        if (minWords.trim() !== '') payload.min_words = Number(minWords);
        if (maxWords.trim() !== '') payload.max_words = Number(maxWords);
        if (minYear.trim() !== '') payload.min_year = Number(minYear);
        if (maxYear.trim() !== '') payload.max_year = Number(maxYear);
        if (missingOrPostDate) payload.missing_or_post_cutoff_date = true;
        if (nonAcademicOnly) payload.non_academic_only = true;
      } else {
        payload.document_ids = Array.from(selectedIds);
      }

      const res = await apiRequest<any>('/api/features/documents/bulk-delete', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setSelectedIds(new Set());
      setSelectAllMatching(false);
      setStatusBanner(
        `Cleaned dataset: permanently deleted ${res.deleted_documents.toLocaleString()} document(s) and ${res.deleted_disk_files.toLocaleString()} file(s) (${formatBytes(res.freed_bytes)} freed).`
      );
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDeletingBulk(false);
    }
  };

  const loadMetadataSources = async () => {
    try {
      const [rList, cList] = await Promise.all([
        apiRequest<Repository[]>('/api/repositories'),
        apiRequest<any[]>('/api/campaigns'),
      ]);
      setRepos(rList || []);
      setCampaigns(cList || []);
    } catch {
      // Non-fatal
    }
  };

  const loadData = async () => {
    setLoading(true);
    try {
      const [rep, docRes] = await Promise.all([
        apiRequest<any>(`/api/features/report?${buildFilterQs(false)}`),
        apiRequest<any>(`/api/features/documents?${buildFilterQs(true)}`),
      ]);
      setReport(rep);
      setDocs(docRes.items || []);
      setTotal(docRes.total || 0);
      setTotalPages(docRes.total_pages || 1);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const loadBackgroundRunner = async () => {
    try {
      const res = await apiRequest<any>('/api/features/background-runner');
      setBgRunner(res);
    } catch {
      // Non-fatal
    }
  };

  const handleToggleBackgroundRunner = async (
    patch: { auto_feature_extraction?: boolean; auto_ai_scan?: boolean; chain_ai_after_features?: boolean }
  ) => {
    setError(null);
    setUpdatingBgRunner(true);
    try {
      const res = await apiRequest<any>('/api/features/background-runner', {
        method: 'PUT',
        body: JSON.stringify({ ...patch, kick_now: true }),
      });
      setBgRunner(res);
      setStatusBanner(
        'Updated persistent background pipeline settings. Pending documents will run continuously on the server until finished — safe to close your browser or log out.'
      );
      pollJobStatus();
      pollAiScanStatus();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setUpdatingBgRunner(false);
    }
  };

  const handleStopExtraction = async () => {
    setError(null);
    setStoppingExtract(true);
    try {
      const qs = jobProgress?.job_id ? `?job_id=${encodeURIComponent(jobProgress.job_id)}` : '';
      const res = await apiRequest<any>(`/api/features/extract/stop${qs}`, {
        method: 'POST',
      });
      setStatusBanner(res.message || 'Feature extraction stop requested.');
      pollJobStatus(jobProgress?.job_id);
      loadBackgroundRunner();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setStoppingExtract(false);
    }
  };

  const pollJobStatus = async (jid?: string) => {
    try {
      const qs = jid ? `?job_id=${encodeURIComponent(jid)}` : '';
      const st = await apiRequest<any>(`/api/features/extract/status${qs}`);
      if (st && st.status && st.status !== 'idle') {
        setJobProgress(st);
        if (st.status === 'running' || st.status === 'stopping') {
          if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
          pollTimerRef.current = window.setTimeout(() => pollJobStatus(st.job_id), 2500);
        } else if (st.status === 'completed') {
          setStatusBanner(
            `Feature extraction completed: ${st.extracted ?? 0} extracted, ${st.skipped_cached ?? 0} cached, ${st.failed ?? 0} failed out of ${st.total ?? 0} documents.`
          );
          await Promise.all([loadData(), loadBackgroundRunner()]);
          pollAiScanStatus();
        } else if (st.status === 'stopped') {
          setStatusBanner(
            `Feature extraction stopped safely after ${st.processed ?? 0}/${st.total ?? 0} documents (${st.extracted ?? 0} newly extracted and saved).`
          );
          await Promise.all([loadData(), loadBackgroundRunner()]);
        }
      }
    } catch {
      // Ignore transient poll error
    }
  };

  const loadSavedSnapshots = async () => {
    try {
      const res = await apiRequest<any>('/api/features/ai-scan/snapshots');
      setSavedSnapshots(res.snapshots || []);
    } catch {
      // Non-fatal
    }
  };

  const handleStopAiScan = async () => {
    setError(null);
    setStoppingAiScan(true);
    try {
      const qs = aiScanProgress?.job_id ? `?job_id=${encodeURIComponent(aiScanProgress.job_id)}` : '';
      const res = await apiRequest<any>(`/api/features/ai-scan/stop${qs}`, {
        method: 'POST',
      });
      setStatusBanner(res.message || 'Stop signal sent. Saving completed documents and CSV snapshot...');
      pollAiScanStatus(aiScanProgress?.job_id);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setStoppingAiScan(false);
    }
  };

  const handleSaveSnapshotNow = async () => {
    setError(null);
    setSavingSnapshot(true);
    try {
      const qs = new URLSearchParams();
      if (repoFilter) qs.set('repository_id', repoFilter);
      if (campaignFilter) qs.set('campaign_id', campaignFilter);
      if (includedOnly) qs.set('included_only', 'true');
      qs.set('label', 'manual_backup');
      const res = await apiRequest<any>(`/api/features/ai-scan/snapshots/save-now?${qs.toString()}`, {
        method: 'POST',
      });
      setStatusBanner(
        `Saved persistent 289-column CSV backup (${res.filename}, ${res.row_count ?? 0} rows, ${formatBytes(res.size_bytes)}) to server storage.`
      );
      setShowSnapshots(true);
      await loadSavedSnapshots();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingSnapshot(false);
    }
  };

  const handleDownloadSnapshot = (snap: any) => {
    if (!snap?.download_url) return;
    triggerBrowserDownload(`${API_BASE}${snap.download_url}`);
  };

  const pollAiScanStatus = async (jid?: string) => {
    try {
      const qs = jid ? `?job_id=${encodeURIComponent(jid)}` : '';
      const st = await apiRequest<any>(`/api/features/ai-scan/status${qs}`);
      if (st && st.status && st.status !== 'idle') {
        setAiScanProgress(st);
        if (st.status === 'running' || st.status === 'stopping') {
          if (aiPollTimerRef.current) window.clearTimeout(aiPollTimerRef.current);
          aiPollTimerRef.current = window.setTimeout(() => pollAiScanStatus(st.job_id), 2500);
        } else if (st.status === 'completed') {
          const snapName = st.snapshot_filename || st.saved_snapshot?.filename;
          const snapNote = snapName ? ` Auto-saved CSV snapshot: ${snapName}.` : '';
          const cachedCount = st.skipped_cached ?? st.cached ?? 0;
          const lowCount = st.low_count ?? st.low_human_count ?? 0;
          setStatusBanner(
            `Internal AI Scanner completed: ${st.scanned ?? 0} newly scanned, ${cachedCount} cached (${st.high_fp_count ?? 0} High FP Risk >=50%, ${st.moderate_fp_count ?? 0} Moderate 20-49%, ${lowCount} Human-Like <20%).${snapNote}`
          );
          await Promise.all([loadData(), loadSavedSnapshots(), loadBackgroundRunner()]);
        } else if (st.status === 'stopped') {
          const snapName = st.snapshot_filename || st.saved_snapshot?.filename;
          const snapNote = snapName ? ` Saved partial CSV backup: ${snapName}.` : '';
          setStatusBanner(
            `Internal AI Scanner stopped safely after ${st.processed ?? 0}/${st.total ?? 0} documents (${st.scanned ?? 0} newly scanned and committed to DB).${snapNote}`
          );
          await Promise.all([loadData(), loadSavedSnapshots(), loadBackgroundRunner()]);
        }
      }
    } catch {
      // Ignore transient poll error
    }
  };

  useEffect(() => {
    loadMetadataSources();
    loadSavedSnapshots();
    loadBackgroundRunner();
    pollJobStatus();
    pollAiScanStatus();
    return () => {
      if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
      if (aiPollTimerRef.current) window.clearTimeout(aiPollTimerRef.current);
    };
  }, []);

  useEffect(() => {
    loadData();
  }, [
    page,
    pageSize,
    repoFilter,
    campaignFilter,
    includedOnly,
    sortBy,
    sortDir,
    filterHighAiOnly,
    highAiThreshold,
    minSizeKb,
    maxSizeKb,
    minWords,
    maxWords,
    minYear,
    maxYear,
    missingOrPostDate,
    nonAcademicOnly,
  ]);

  const handleStartExtraction = async () => {
    setError(null);
    setStartingExtract(true);
    try {
      const res = await apiRequest<any>('/api/features/extract', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          campaign_id: campaignFilter ? Number(campaignFilter) : null,
          included_only: includedOnly,
          force_reextract: forceReextract,
          use_spacy: true,
        }),
      });
      setStatusBanner(`Started v4.0 feature extraction across ${res.total_matching.toLocaleString()} document(s).`);
      setJobProgress({
        job_id: res.job_id,
        status: 'running',
        total: res.total_matching,
        processed: 0,
        extracted: 0,
        skipped_cached: 0,
        failed: 0,
        current_file: 'Initializing spaCy & View A pipeline...',
      });
      pollJobStatus(res.job_id);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setStartingExtract(false);
    }
  };

  const handleStartBulkAiScan = async () => {
    setError(null);
    setStartingAiScan(true);
    try {
      const res = await apiRequest<any>('/api/features/ai-scan', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          campaign_id: campaignFilter ? Number(campaignFilter) : null,
          included_only: includedOnly,
          force_rescan: forceReextract,
          use_neural: true,
        }),
      });
      setStatusBanner(
        `Started Internal Neural AI Scanner (RoBERTa-AI-v1 + DistilGPT2 Fast-DetectGPT/GLTR) across ${res.total_matching.toLocaleString()} document(s).`
      );
      setAiScanProgress({
        job_id: res.job_id,
        status: 'running',
        total: res.total_matching,
        processed: 0,
        scanned: 0,
        skipped_cached: 0,
        failed: 0,
        high_fp_count: 0,
        moderate_fp_count: 0,
        low_count: 0,
        current_file: 'Loading RoBERTa-AI-v1 + DistilGPT2 models...',
      });
      pollAiScanStatus(res.job_id);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setStartingAiScan(false);
    }
  };

  const handleScanSingleDocAi = async (
    docFileId: number,
    forceRescan = false,
    includeDesklib = false
  ) => {
    setError(null);
    setScanningDocId(docFileId);
    if (includeDesklib) setScanningDesklib(true);
    try {
      const res = await apiRequest<any>(
        `/api/features/documents/${docFileId}/ai-scan?force_rescan=${forceRescan ? 'true' : 'false'}&use_neural=true&include_desklib=${includeDesklib ? 'true' : 'false'}`,
        { method: 'POST' }
      );
      setAiModalData(res);
      setStatusBanner(
        includeDesklib
          ? `Desklib DeBERTa-v3-Large (RAID #1) completed for "${res.file_name}": ${res.scan?.desklib_deberta_ai_pct ?? 'N/A'}% AI (Ensemble: ${res.internal_ai_score_pct}%).`
          : `Internal AI Scan for "${res.file_name}": ${res.internal_ai_score_pct}% (${res.internal_ai_band}).`
      );
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setScanningDocId(null);
      if (includeDesklib) setScanningDesklib(false);
    }
  };

  const handleUploadDocuments = async (e: React.FormEvent) => {
    e.preventDefault();
    if (uploadFiles.length === 0) {
      setError('Select at least one PDF, DOCX, or TXT file to upload.');
      return;
    }
    setError(null);
    setUploadingDocs(true);
    try {
      const form = new FormData();
      uploadFiles.forEach((f) => form.append('files', f));
      form.append('university', uploadUniversity.trim() || 'Uploaded Thesis Corpus');
      if (uploadDatePub.trim()) form.append('date_published', uploadDatePub.trim());
      if (uploadDiscipline) form.append('discipline', uploadDiscipline);
      if (uploadDocType) form.append('doc_type', uploadDocType);
      form.append('run_ai_scan', String(uploadRunAi));
      form.append('use_neural', 'true');
      form.append('is_ai_reference', String(uploadIsAiRef));

      const token = getToken();
      const resp = await fetch(`${API_BASE}/api/features/upload-document`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Upload failed (${resp.status})`);
      const okDocs = (data.results || []).filter((r: any) => r.status === 'processed');
      const firstAi = okDocs[0]?.internal_ai_score_pct;
      setStatusBanner(
        `Uploaded & processed ${okDocs.length}/${data.uploaded_count} document(s) into the Thesis Feature Extractor${
          firstAi !== null && firstAi !== undefined ? ` (first doc AI score: ${firstAi}%)` : ''
        }.`
      );
      setShowUploadModal(false);
      setUploadFiles([]);
      await loadMetadataSources();
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setUploadingDocs(false);
    }
  };

  const handleDownloadCsv = async (minAi?: number) => {
    setError(null);
    if (minAi !== undefined) setExportingHighAi('csv');
    else setExportingCsv(true);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          campaign_id: campaignFilter ? Number(campaignFilter) : null,
          included_only: includedOnly,
          extracted_only: false,
          include_internal_ai: minAi !== undefined ? true : includeInternalAiCsv,
          min_internal_ai_pct: minAi ?? null,
        }),
      });
      triggerBrowserDownload(link.download_url, link.filename);
      setStatusBanner(
        `Streaming ${
          minAi !== undefined ? `High-AI False Positives (>=${minAi}%)` : 'Master Thesis Features + AI Detectors'
        } CSV (${link.row_count.toLocaleString()} documents x ${link.column_count} columns).`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setExportingCsv(false);
      setExportingHighAi(null);
    }
  };

  const handleDownloadHighAiPdfs = async () => {
    setError(null);
    setExportingHighAi('pdfs');
    try {
      const tkt = await apiRequest<any>('/api/features/high-ai-pdfs-ticket', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          campaign_id: campaignFilter ? Number(campaignFilter) : null,
          included_only: includedOnly,
          min_internal_ai_pct: highAiThreshold,
        }),
      });
      triggerBrowserDownload(tkt.download_url, tkt.filename);
      setStatusBanner(
        `Streaming ${tkt.file_count.toLocaleString()} High-AI False-Positive PDF(s) (>=${highAiThreshold}%, ${formatBytes(tkt.estimated_zip_bytes)}) directly to your drive.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setExportingHighAi(null);
    }
  };

  const handleDownloadCodebook = async () => {
    setError(null);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      const tokMatch = String(link.download_url || '').match(/dl_token=([^&]+)/);
      if (tokMatch) {
        triggerBrowserDownload(
          `/api/features/codebook-csv?dl_token=${tokMatch[1]}`,
          'thesis_feature_operationalization_codebook_v4.csv'
        );
      }
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleImportDetectorCsv = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setError(null);
    setImportingCsv(true);
    try {
      const form = new FormData();
      form.append('file', file);
      const token = getToken();
      const resp = await fetch(`${API_BASE}/api/features/import-detector-csv?threshold_pct=20`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `Import failed (${resp.status})`);
      setStatusBanner(
        `Imported AI detector predictions from "${file.name}": ${data.matched_updated} document(s) updated (${data.rows_read} rows read).`
      );
      setActiveTab('detectors');
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setImportingCsv(false);
    }
  };

  const openDocumentInspector = async (docFileId: number) => {
    setError(null);
    setLoadingDetail(true);
    try {
      const detail = await apiRequest<any>(`/api/features/documents/${docFileId}?auto_extract=true`);
      setInspectDetail(detail);
      const ds = detail.detector_scores || {};
      setDetForm({
        drillbit_ai_pct: ds.drillbit_ai_pct !== '' && ds.drillbit_ai_pct !== undefined ? String(ds.drillbit_ai_pct) : '',
        turnitin_ai_pct: ds.turnitin_ai_pct !== '' && ds.turnitin_ai_pct !== undefined ? String(ds.turnitin_ai_pct) : '',
        gptzero_ai_pct: ds.gptzero_ai_pct !== '' && ds.gptzero_ai_pct !== undefined ? String(ds.gptzero_ai_pct) : '',
        quillbot_ai_pct: ds.quillbot_ai_pct !== '' && ds.quillbot_ai_pct !== undefined ? String(ds.quillbot_ai_pct) : '',
        copyleaks_ai_pct: ds.copyleaks_ai_pct !== '' && ds.copyleaks_ai_pct !== undefined ? String(ds.copyleaks_ai_pct) : '',
        detector_notes: ds.detector_notes || '',
      });
      setMetaForm({
        document_title: detail.document_title || '',
        original_filename: detail.file_name || '',
        university: detail.university || '',
        date_published: detail.date_published || '',
        discipline: detail.discipline || '',
        doc_type: detail.doc_type || '',
        eligibility_status: detail.eligibility_status || 'INCLUDED',
      });
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleSaveMetadata = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inspectDetail) return;
    setSavingMeta(true);
    setError(null);
    try {
      const updated = await apiRequest<any>(`/api/features/documents/${inspectDetail.document_file_id}/metadata`, {
        method: 'PATCH',
        body: JSON.stringify(metaForm),
      });
      setInspectDetail({
        ...inspectDetail,
        file_name: updated.file_name,
        document_title: updated.document_title,
        university: updated.university,
        date_published: updated.date_published,
        discipline: updated.discipline,
        doc_type: updated.doc_type,
        eligibility_status: updated.eligibility_status,
      });
      setStatusBanner(`Updated metadata for ${updated.file_name} (${updated.university}, Pub: ${updated.date_published || 'Unknown'}).`);
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingMeta(false);
    }
  };

  const handleSaveDetectorScores = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inspectDetail) return;
    setSavingDet(true);
    setError(null);
    try {
      const body: Record<string, any> = { detector_notes: detForm.detector_notes || '' };
      for (const f of DETECTOR_FIELDS) {
        const raw = (detForm[f.key] || '').trim();
        if (raw !== '') {
          const num = Number(raw);
          if (!Number.isNaN(num)) body[f.key] = num;
        }
      }
      const res = await apiRequest<any>(`/api/features/documents/${inspectDetail.document_file_id}/detectors`, {
        method: 'PATCH',
        body: JSON.stringify(body),
      });
      setInspectDetail({ ...inspectDetail, detector_scores: res.detector_scores });
      setStatusBanner(`Saved external AI detector scores for ${inspectDetail.file_name}.`);
      await loadData();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingDet(false);
    }
  };

  const pctProgress =
    jobProgress && jobProgress.total > 0
      ? Math.min(100, Math.round((jobProgress.processed / jobProgress.total) * 100))
      : 0;
  const aiPctProgress =
    aiScanProgress && aiScanProgress.total > 0
      ? Math.min(100, Math.round((aiScanProgress.processed / aiScanProgress.total) * 100))
      : 0;
  const aiSummary = report?.internal_ai_summary || {};

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Thesis Feature Extractor &amp; Internal AI Scanner
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Extract all 140 Chapter 1–3 stylometric, burstiness &amp; Kenyan/L2 features, scan every pre-AI document with the built-in open-source neural ensemble (RoBERTa-AI-v1 + DistilGPT2 Fast-DetectGPT/GLTR), isolate High-AI false positives for focused study, and export the master CSV with Drillbit, Turnitin, GPTZero, QuillBot &amp; Copyleaks columns.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={startingAiScan || aiScanProgress?.status === 'running'}
            onClick={handleStartBulkAiScan}
            className="btn-primary bg-rose-600 hover:bg-rose-700 text-xs"
            title="Run the built-in open-source Neural Ensemble AI Detector (RoBERTa-AI-v1 + DistilGPT2 Fast-DetectGPT/GLTR) across all matching downloaded documents"
          >
            {startingAiScan || aiScanProgress?.status === 'running' ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Cpu className="h-4 w-4" />
            )}
            {aiScanProgress?.status === 'running'
              ? `Scanning AI (${aiScanProgress.processed}/${aiScanProgress.total})...`
              : 'Scan All Documents (AI Score)'}
          </button>
          <button
            type="button"
            disabled={startingExtract || jobProgress?.status === 'running'}
            onClick={handleStartExtraction}
            className="btn-primary text-xs"
          >
            {startingExtract || jobProgress?.status === 'running' ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            {jobProgress?.status === 'running'
              ? `Extracting (${jobProgress.processed}/${jobProgress.total})...`
              : 'Extract 140 Features'}
          </button>
          <button
            type="button"
            onClick={() => setShowUploadModal(true)}
            className="btn-secondary text-xs"
            title="Upload PDF, DOCX, or TXT documents directly into the Thesis Feature Extractor & AI Scanner"
          >
            <FileUp className="h-4 w-4" />
            Upload Document
          </button>
          <button
            type="button"
            disabled={exportingCsv}
            onClick={() => handleDownloadCsv()}
            className="btn-primary bg-emerald-600 hover:bg-emerald-700 text-xs"
            title="Download CSV with file_name, university, date_published, 140 features, Internal AI Score + Drillbit, Turnitin, GPTZero, QuillBot & Copyleaks columns"
          >
            {exportingCsv ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileSpreadsheet className="h-4 w-4" />}
            Download CSV
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,text/csv"
            onChange={handleImportDetectorCsv}
            className="hidden"
          />
          <button
            type="button"
            disabled={importingCsv}
            onClick={() => fileInputRef.current?.click()}
            className="btn-secondary text-xs"
            title="Upload your completed CSV after running external detectors"
          >
            {importingCsv ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            Import Detector CSV
          </button>
          <button type="button" onClick={handleDownloadCodebook} className="btn-secondary text-xs">
            <BookOpen className="h-4 w-4" />
            Codebook
          </button>
        </div>
      </div>

      {/* Status & Error Banners */}
      {statusBanner && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200">
          <span>{statusBanner}</span>
          <button type="button" onClick={() => setStatusBanner(null)}><X className="h-4 w-4" /></button>
        </div>
      )}
      {error && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)}><X className="h-4 w-4" /></button>
        </div>
      )}

      {/* Persistent Background Auto-Pipeline Bar */}
      {bgRunner && (
        <div className="card border-indigo-200 bg-indigo-50/40 p-3.5 dark:border-indigo-900/60 dark:bg-indigo-950/20">
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-slate-900 dark:text-white">
                  Continuous Background Server Pipeline
                </span>
                {bgRunner.feature_worker_active || bgRunner.ai_worker_active ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    Running on Server
                  </span>
                ) : (bgRunner.counts?.features_pending ?? 0) === 0 && (bgRunner.counts?.ai_pending ?? 0) === 0 ? (
                  <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    All Documents Processed
                  </span>
                ) : (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-950 dark:text-amber-200">
                    {(bgRunner.counts?.features_pending ?? 0) + (bgRunner.counts?.ai_pending ?? 0)} Pending Tasks
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-600 dark:text-slate-400">
                Runs continuously in crash-safe batches on the server with a 2-minute auto-resume watchdog — safe to close your browser or switch tabs.
                {' '}Features: <strong>{bgRunner.counts?.features_completed ?? 0}/{bgRunner.counts?.total_downloaded ?? 0}</strong>
                {(bgRunner.counts?.features_pending ?? 0) > 0 ? ` (${bgRunner.counts.features_pending} pending)` : ''}
                {' · '}AI Scan: <strong>{bgRunner.counts?.ai_completed ?? 0}/{bgRunner.counts?.total_downloaded ?? 0}</strong>
                {(bgRunner.counts?.ai_pending ?? 0) > 0 ? ` (${bgRunner.counts.ai_pending} pending)` : ''}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium text-slate-700 dark:text-slate-200">
                <input
                  type="checkbox"
                  disabled={updatingBgRunner}
                  checked={Boolean(bgRunner.auto_feature_extraction)}
                  onChange={(e) => handleToggleBackgroundRunner({ auto_feature_extraction: e.target.checked })}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                Auto-Extract Features
              </label>
              <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium text-slate-700 dark:text-slate-200">
                <input
                  type="checkbox"
                  disabled={updatingBgRunner}
                  checked={Boolean(bgRunner.auto_ai_scan)}
                  onChange={(e) => handleToggleBackgroundRunner({ auto_ai_scan: e.target.checked })}
                  className="h-4 w-4 rounded border-slate-300 text-rose-600"
                />
                Auto-Run AI Scan
              </label>
            </div>
          </div>
        </div>
      )}

      {/* Live Internal AI Scanner Progress (with Stop Button) */}
      {aiScanProgress && (aiScanProgress.status === 'running' || aiScanProgress.status === 'stopping') && (
        <div className="card border-rose-200 bg-rose-50/60 p-4 dark:border-rose-900 dark:bg-rose-950/30 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 font-semibold text-rose-900 dark:text-rose-200">
              <Loader2 className="h-4 w-4 animate-spin text-rose-600" />
              {aiScanProgress.status === 'stopping'
                ? `Stopping AI Scanner & Saving Completed Results (${aiScanProgress.processed} / ${aiScanProgress.total})...`
                : `Internal Neural AI Scanner Running: ${aiScanProgress.processed} / ${aiScanProgress.total} (${aiPctProgress}%)`}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="font-mono text-[11px] text-slate-700 dark:text-slate-300">
                High FP (&ge;50%): <b className="text-red-600">{aiScanProgress.high_fp_count ?? 0}</b> · Mod: {aiScanProgress.moderate_fp_count ?? 0} · Low: {aiScanProgress.low_count ?? aiScanProgress.low_human_count ?? 0} · {aiScanProgress.elapsed_seconds ?? 0}s
              </div>
              <button
                type="button"
                disabled={stoppingAiScan || aiScanProgress.status === 'stopping'}
                onClick={handleStopAiScan}
                className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-red-700 disabled:opacity-60"
                title="Stop scanning gracefully after the current document finishes; all already-scanned documents remain saved in PostgreSQL and an automatic CSV snapshot is created."
              >
                {stoppingAiScan ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5 fill-current" />}
                {aiScanProgress.status === 'stopping' ? 'Stopping...' : 'Stop AI Scan'}
              </button>
            </div>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
            <div className="h-full bg-rose-600 transition-all duration-300" style={{ width: `${aiPctProgress}%` }} />
          </div>
          {aiScanProgress.current_file && (
            <div className="truncate font-mono text-[11px] text-slate-500">
              Scanning: {aiScanProgress.current_file}
            </div>
          )}
        </div>
      )}

      {/* Persistent Auto-Saved Scan Snapshots (CSV Backups) */}
      <div className="card p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs">
            <Save className="h-4 w-4 text-emerald-600" />
            <span className="font-semibold text-slate-800 dark:text-slate-200">
              Persistent Scan CSV Backups ({savedSnapshots.length})
            </span>
            <span className="hidden text-slate-500 sm:inline">
              — Auto-saved on disk whenever an AI scan completes or stops so your data survives restarts.
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={savingSnapshot}
              onClick={handleSaveSnapshotNow}
              className="btn-secondary px-2.5 py-1 text-xs"
            >
              {savingSnapshot ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              Save Snapshot Now
            </button>
            <button
              type="button"
              onClick={() => setShowSnapshots((v) => !v)}
              className="btn-secondary px-2.5 py-1 text-xs"
            >
              {showSnapshots ? 'Hide Backups' : `View Backups (${savedSnapshots.length})`}
            </button>
          </div>
        </div>
        {showSnapshots && (
          <div className="mt-3 border-t border-slate-100 pt-3 dark:border-slate-800">
            {savedSnapshots.length === 0 ? (
              <div className="text-xs text-slate-500">
                No CSV snapshots saved yet. Click <strong>Save Snapshot Now</strong> or complete/stop an AI scan to automatically archive a 289-column backup on persistent storage.
              </div>
            ) : (
              <div className="max-h-48 overflow-y-auto divide-y divide-slate-100 text-xs dark:divide-slate-800">
                {savedSnapshots.map((snap) => (
                  <div key={snap.filename} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <div className="min-w-0">
                      <div className="truncate font-mono font-semibold text-slate-800 dark:text-slate-200">{snap.filename}</div>
                      <div className="text-[11px] text-slate-500">
                        {formatBytes(snap.size_bytes)}
                        {snap.row_count !== null && snap.row_count !== undefined ? ` · ${snap.row_count} docs` : ''} · Saved{' '}
                        {new Date(snap.created_at || Date.now()).toLocaleString()}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleDownloadSnapshot(snap)}
                      className="btn-secondary px-2.5 py-1 text-xs"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Download CSV
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Live Feature Extraction Progress (with Stop Button) */}
      {jobProgress && (jobProgress.status === 'running' || jobProgress.status === 'stopping') && (
        <div className="card border-brand-200 bg-brand-50/50 p-4 dark:border-brand-900 dark:bg-brand-950/30 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 font-semibold text-brand-900 dark:text-brand-200">
              <Loader2 className="h-4 w-4 animate-spin text-brand-600" />
              {jobProgress.status === 'stopping'
                ? `Stopping Feature Extraction (${jobProgress.processed} / ${jobProgress.total})...`
                : `Extracting v4.0 Thesis Features in Background: ${jobProgress.processed} / ${jobProgress.total} (${pctProgress}%)`}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="font-mono text-[11px] text-slate-600 dark:text-slate-300">
                Extracted: {jobProgress.extracted ?? 0} · Cached: {jobProgress.skipped_cached ?? 0} · Failed: {jobProgress.failed ?? 0} · {jobProgress.elapsed_seconds ?? 0}s
              </div>
              <button
                type="button"
                disabled={stoppingExtract || jobProgress.status === 'stopping'}
                onClick={handleStopExtraction}
                className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-red-700 disabled:opacity-60"
              >
                {stoppingExtract ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5 fill-current" />}
                {jobProgress.status === 'stopping' ? 'Stopping...' : 'Stop Extraction'}
              </button>
            </div>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
            <div className="h-full bg-brand-600 transition-all duration-300" style={{ width: `${pctProgress}%` }} />
          </div>
          {jobProgress.current_file && (
            <div className="truncate font-mono text-[11px] text-slate-500">
              Current file: {jobProgress.current_file}
            </div>
          )}
        </div>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Downloaded Docs</div>
          <div className="mt-1 font-mono text-2xl font-bold text-slate-900 dark:text-white">
            {(report?.total_downloaded_documents ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {(report?.current_v4_documents ?? 0).toLocaleString()} extracted (v4.0)
          </div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Internal AI Scanned</div>
          <div className="mt-1 font-mono text-2xl font-bold text-brand-600 dark:text-brand-400">
            {(aiSummary.scanned_count ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {aiSummary.mean_ai_pct !== null && aiSummary.mean_ai_pct !== undefined
              ? `Mean AI Score: ${aiSummary.mean_ai_pct}%`
              : `${(aiSummary.pending_scan_count ?? 0).toLocaleString()} pending scan`}
          </div>
        </div>
        <div className="card p-4 border-red-200/70 dark:border-red-900/50">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-red-600 dark:text-red-400">
            High FP Risk (&ge;50% AI)
          </div>
          <div className="mt-1 font-mono text-2xl font-bold text-red-600 dark:text-red-400">
            {(aiSummary.high_fp_count_50 ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {aiSummary.high_fp_rate_pct !== null && aiSummary.high_fp_rate_pct !== undefined
              ? `${aiSummary.high_fp_rate_pct}% False-Positive Rate`
              : 'Pre-AI docs flagged high'}
          </div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-600 dark:text-amber-400">
            Moderate / Borderline (20–49%)
          </div>
          <div className="mt-1 font-mono text-2xl font-bold text-amber-600 dark:text-amber-400">
            {(aiSummary.moderate_fp_count_20_49 ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {(aiSummary.low_human_count ?? 0).toLocaleString()} Low / Human-Like (&lt;20%)
          </div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">External Detectors</div>
          <div className="mt-1 font-mono text-2xl font-bold text-emerald-600 dark:text-emerald-400">
            {(report?.documents_with_detector_scores ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">Drillbit · Turnitin · GPTZero · QuillBot · Copyleaks</div>
        </div>
      </div>

      {/* High-AI False-Positive Focus Download Bar */}
      <div className="card border-rose-200/80 bg-gradient-to-r from-rose-50/70 to-amber-50/40 p-4 dark:border-rose-900/60 dark:from-rose-950/30 dark:to-amber-950/20">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-600" />
            <div>
              <h2 className="text-xs font-bold uppercase tracking-wider text-rose-900 dark:text-rose-200">
                False-Positive Thesis Focus Cohort (Pre-AI Documents Ranked High in AI Score)
              </h2>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Isolate and download ONLY the pre-AI documents flagged &ge;{highAiThreshold}% by the Internal Neural AI Scanner — export their full 140-feature CSV or stream their original PDFs as a ZIP for targeted Turnitin / Drillbit / GPTZero / QuillBot / Copyleaks verification.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label className="inline-flex items-center gap-1.5 text-slate-700 dark:text-slate-300">
              <span>Threshold:</span>
              <select
                value={highAiThreshold}
                onChange={(e) => setHighAiThreshold(Number(e.target.value))}
                className="input-field py-1 font-mono text-xs"
              >
                <option value={20}>&ge; 20% AI</option>
                <option value={35}>&ge; 35% AI</option>
                <option value={50}>&ge; 50% AI (High FP)</option>
                <option value={70}>&ge; 70% AI (Extreme FP)</option>
              </select>
            </label>
            <button
              type="button"
              disabled={exportingHighAi !== null}
              onClick={() => handleDownloadCsv(highAiThreshold)}
              className="btn-primary bg-rose-600 hover:bg-rose-700 px-3 py-1.5 text-xs"
            >
              {exportingHighAi === 'csv' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              Download High-AI CSV (&ge;{highAiThreshold}%)
            </button>
            <button
              type="button"
              disabled={exportingHighAi !== null}
              onClick={handleDownloadHighAiPdfs}
              className="btn-secondary border-rose-300 text-rose-800 hover:bg-rose-100 dark:border-rose-800 dark:text-rose-200 px-3 py-1.5 text-xs"
            >
              {exportingHighAi === 'pdfs' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderArchive className="h-3.5 w-3.5" />}
              Download High-AI PDFs (ZIP)
            </button>
          </div>
        </div>
      </div>

      {/* Scope Filters & CSV Options */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setPage(1);
          loadData();
        }}
        className="card p-4 space-y-3"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search filename, thesis title, discipline..."
              className="input-field pl-9 text-xs"
            />
          </div>
          <select
            value={repoFilter}
            onChange={(e) => {
              setRepoFilter(e.target.value);
              setPage(1);
            }}
            className="input-field text-xs"
          >
            <option value="">All Universities / Repositories</option>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
          <select
            value={campaignFilter}
            onChange={(e) => {
              setCampaignFilter(e.target.value);
              setPage(1);
            }}
            className="input-field text-xs"
          >
            <option value="">All Campaigns</option>
            {campaigns.map((c) => (
              <option key={c.id} value={c.id}>#{c.id}: {c.name}</option>
            ))}
          </select>
          <select
            value={`${sortBy}:${sortDir}`}
            onChange={(e) => {
              const [col, dir] = e.target.value.split(':');
              setSortBy(col);
              setSortDir((dir as 'asc' | 'desc') || 'desc');
              setPage(1);
            }}
            className="input-field text-xs"
          >
            <option value="ai_score:desc">Sort: Highest AI Score First</option>
            <option value="ai_score:asc">Sort: Lowest AI Score First</option>
            <option value="file_size:asc">Sort: Smallest File Size First (Clean Junk)</option>
            <option value="file_size:desc">Sort: Largest File Size First</option>
            <option value="word_count:asc">Sort: Fewest Words First (Abstracts/Scans)</option>
            <option value="word_count:desc">Sort: Most Words First</option>
            <option value="date_published:desc">Sort: Newest Publication Year First</option>
            <option value="date_published:asc">Sort: Oldest Publication Year First</option>
            <option value="university:asc">Sort: University (A-Z)</option>
            <option value="recent:desc">Sort: Most Recently Processed</option>
          </select>
          <div className="flex gap-2">
            <button type="submit" className="btn-primary flex-1 text-xs">Filter</button>
            <button type="button" onClick={loadData} className="btn-secondary px-2.5 text-xs" title="Refresh">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>

        {/* Pre-Scan Data Cleaning Filters: Size (KB), Word Count, Publication Year & Junk Presets */}
        <div className="rounded-lg border border-amber-200/80 bg-amber-50/40 p-3 dark:border-amber-900/50 dark:bg-amber-950/20 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-amber-900 dark:text-amber-200">
              Pre-Scan Data Cleaning Filters (Filter by Size, Words, Date or Junk &amp; Bulk-Delete)
            </span>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <button
                type="button"
                onClick={() => {
                  setMinSizeKb('');
                  setMaxSizeKb('100');
                  setSortBy('file_size');
                  setSortDir('asc');
                  setPage(1);
                }}
                className="rounded border border-amber-300 bg-white px-2 py-0.5 font-medium text-amber-800 hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-900 dark:text-amber-200"
              >
                &lt; 100 KB (Small/Junk)
              </button>
              <button
                type="button"
                onClick={() => {
                  setMinWords('');
                  setMaxWords('500');
                  setSortBy('word_count');
                  setSortDir('asc');
                  setPage(1);
                }}
                className="rounded border border-amber-300 bg-white px-2 py-0.5 font-medium text-amber-800 hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-900 dark:text-amber-200"
              >
                &lt; 500 Words (Abstracts/Scans)
              </button>
              <button
                type="button"
                onClick={() => {
                  setNonAcademicOnly((v) => !v);
                  setPage(1);
                }}
                className={`rounded border px-2 py-0.5 font-medium ${
                  nonAcademicOnly
                    ? 'border-red-600 bg-red-600 text-white'
                    : 'border-amber-300 bg-white text-amber-800 hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-900 dark:text-amber-200'
                }`}
              >
                Fee / Tender / Form Junk
              </button>
              <button
                type="button"
                onClick={() => {
                  setMissingOrPostDate((v) => !v);
                  setPage(1);
                }}
                className={`rounded border px-2 py-0.5 font-medium ${
                  missingOrPostDate
                    ? 'border-red-600 bg-red-600 text-white'
                    : 'border-amber-300 bg-white text-amber-800 hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-900 dark:text-amber-200'
                }`}
              >
                Post-2020 / Undated
              </button>
              <button
                type="button"
                onClick={resetCleaningFilters}
                className="rounded border border-slate-300 bg-white px-2 py-0.5 font-medium text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
              >
                Reset Filters
              </button>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6 text-xs">
            <input
              type="number"
              min={0}
              placeholder="Min Size (KB)"
              value={minSizeKb}
              onChange={(e) => {
                setMinSizeKb(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
            <input
              type="number"
              min={0}
              placeholder="Max Size (KB, e.g. 100)"
              value={maxSizeKb}
              onChange={(e) => {
                setMaxSizeKb(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
            <input
              type="number"
              min={0}
              placeholder="Min Words"
              value={minWords}
              onChange={(e) => {
                setMinWords(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
            <input
              type="number"
              min={0}
              placeholder="Max Words (e.g. 500)"
              value={maxWords}
              onChange={(e) => {
                setMaxWords(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
            <input
              type="number"
              min={1900}
              max={2030}
              placeholder="Min Pub Year"
              value={minYear}
              onChange={(e) => {
                setMinYear(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
            <input
              type="number"
              min={1900}
              max={2030}
              placeholder="Max Pub Year"
              value={maxYear}
              onChange={(e) => {
                setMaxYear(e.target.value);
                setPage(1);
              }}
              className="input-field font-mono text-xs"
            />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600 dark:text-slate-400">
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 font-medium text-brand-700 dark:text-brand-300">
              <input
                type="checkbox"
                checked={includeInternalAiCsv}
                onChange={(e) => setIncludeInternalAiCsv(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Include Internal AI Score Columns in CSV Download
            </label>
            <label className="inline-flex items-center gap-2 text-rose-700 dark:text-rose-300">
              <input
                type="checkbox"
                checked={filterHighAiOnly}
                onChange={(e) => {
                  setFilterHighAiOnly(e.target.checked);
                  setPage(1);
                }}
                className="rounded border-slate-300 text-rose-600"
              />
              Show High-AI Only (&ge;{highAiThreshold}%)
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={includedOnly}
                onChange={(e) => {
                  setIncludedOnly(e.target.checked);
                  setPage(1);
                }}
                className="rounded border-slate-300 text-brand-600"
              />
              Verified Pre-2021 Only
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={forceReextract}
                onChange={(e) => setForceReextract(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Force Re-scan/Re-extract
            </label>
          </div>
          <div className="flex items-center gap-2">
            <span>{total.toLocaleString()} document(s)</span>
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              <option value={25}>25 / page</option>
              <option value={50}>50 / page</option>
              <option value={100}>100 / page</option>
            </select>
          </div>
        </div>
      </form>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2 dark:border-slate-800">
        {[
          ['documents', 'Documents, Internal AI Scores & Features', FlaskConical],
          ['report', 'Chapter 4 Corpus Feature Report (10 Dimensions)', BarChart3],
          ['detectors', 'False-Positive Drivers (Internal AI + 5 External Detectors)', SlidersHorizontal],
        ].map(([key, label, IconComp]: any) => (
          <button
            key={key}
            type="button"
            onClick={() => setActiveTab(key)}
            className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === key
                ? 'bg-brand-600 text-white'
                : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300'
            }`}
          >
            <IconComp className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* TAB 1: Documents Table */}
      {activeTab === 'documents' && (
        <div className="card overflow-hidden">
          {/* Bulk Selection & Delete Action Bar */}
          {(selectedIds.size > 0 || selectAllMatching || total > 0) && (selectedIds.size > 0 || selectAllMatching) && (
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rose-200 bg-rose-50/80 px-4 py-2.5 text-xs dark:border-rose-900 dark:bg-rose-950/40">
              <div className="flex flex-wrap items-center gap-3 text-rose-900 dark:text-rose-200">
                <span className="font-semibold">
                  {selectAllMatching
                    ? `All ${total.toLocaleString()} document(s) matching current filter selected`
                    : `${selectedIds.size.toLocaleString()} document(s) selected on this page`}
                </span>
                {!selectAllMatching && total > selectedIds.size && (
                  <button
                    type="button"
                    onClick={() => setSelectAllMatching(true)}
                    className="font-semibold underline hover:text-rose-700"
                  >
                    Select all {total.toLocaleString()} document(s) matching this filter across all pages
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setSelectedIds(new Set());
                    setSelectAllMatching(false);
                  }}
                  className="text-slate-600 underline hover:text-slate-800 dark:text-slate-400"
                >
                  Clear selection
                </button>
              </div>
              <button
                type="button"
                disabled={deletingBulk}
                onClick={handleBulkDelete}
                className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-700 disabled:opacity-50"
              >
                {deletingBulk ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                Delete Selected ({(selectAllMatching ? total : selectedIds.size).toLocaleString()}) Permanently
              </button>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead className="bg-slate-50 text-left font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="w-10 px-3 py-3">
                    <input
                      type="checkbox"
                      checked={docs.length > 0 && docs.every((d) => selectAllMatching || selectedIds.has(d.document_file_id))}
                      onChange={toggleSelectPage}
                      title="Select all rows on this page"
                      className="rounded border-slate-300 text-brand-600"
                    />
                  </th>
                  <th className="px-3 py-3">
                    <button type="button" onClick={() => toggleSortColumn('file_name')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                      File Name &amp; Title {renderSortIcon('file_name')}
                    </button>
                  </th>
                  <th className="px-3 py-3">
                    <div className="flex items-center gap-2">
                      <button type="button" onClick={() => toggleSortColumn('university')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                        University {renderSortIcon('university')}
                      </button>
                      <span>/</span>
                      <button type="button" onClick={() => toggleSortColumn('date_published')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                        Date {renderSortIcon('date_published')}
                      </button>
                    </div>
                  </th>
                  <th className="px-3 py-3 text-right">
                    <button type="button" onClick={() => toggleSortColumn('file_size')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                      Size {renderSortIcon('file_size')}
                    </button>
                  </th>
                  <th className="px-3 py-3 text-right">
                    <button type="button" onClick={() => toggleSortColumn('word_count')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                      Words {renderSortIcon('word_count')}
                    </button>
                  </th>
                  <th className="px-3 py-3">
                    <button type="button" onClick={() => toggleSortColumn('ai_score')} className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white">
                      All AI Detector Scores {renderSortIcon('ai_score')}
                    </button>
                  </th>
                  <th className="px-3 py-3">Model Sub-Features &amp; Causes</th>
                  <th className="px-3 py-3">5 External Detectors</th>
                  <th className="px-3 py-3 text-right">Inspect &amp; AI Scan</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {docs.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-6 py-10 text-center text-slate-400">
                      No documents match the current filters.
                    </td>
                  </tr>
                ) : (
                  docs.map((d) => {
                    const sf = d.summary_features || {};
                    const ds = d.detector_scores || {};
                    const aiSum = d.internal_ai_summary || {};
                    const hasFeats = Boolean(d.has_current_features);
                    const hasAi = d.internal_ai_score_pct !== null && d.internal_ai_score_pct !== undefined;
                    const isChecked = selectAllMatching || selectedIds.has(d.document_file_id);
                    const sizeBytes = Number(d.file_size_bytes || 0);
                    const wordCnt = Number(d.word_count || sf.word_count || 0);
                    return (
                      <tr key={d.document_file_id} className={`${isChecked ? 'bg-rose-50/40 dark:bg-rose-950/20' : 'hover:bg-slate-50 dark:hover:bg-slate-800/40'}`}>
                        <td className="px-3 py-3">
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() => toggleSelectRow(d.document_file_id)}
                            className="rounded border-slate-300 text-rose-600"
                          />
                        </td>
                        <td className="max-w-xs px-3 py-3">
                          <div className="truncate font-mono text-[11px] font-semibold text-brand-700 dark:text-brand-300" title={d.file_name}>
                            {d.file_name}
                          </div>
                          <div className="line-clamp-1 text-slate-700 dark:text-slate-300" title={d.document_title}>
                            {d.document_title}
                          </div>
                          <div className="text-[10px] text-slate-400">
                            {d.doc_id} · {d.discipline} · {d.doc_type || 'Thesis'}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-3">
                          <div className="font-medium text-slate-900 dark:text-white">{d.university}</div>
                          <div className={`font-mono text-[11px] ${!d.year_published || d.year_published > 2020 ? 'font-semibold text-amber-700 dark:text-amber-300' : 'text-slate-500'}`}>
                            Pub: {d.date_published || 'Unknown'}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-right font-mono text-[11px]">
                          <span className={sizeBytes > 0 && sizeBytes < 100 * 1024 ? 'rounded bg-amber-100 px-1.5 py-0.5 font-bold text-amber-800 dark:bg-amber-950 dark:text-amber-200' : 'text-slate-700 dark:text-slate-300'}>
                            {sizeBytes > 0 ? formatBytes(sizeBytes) : '—'}
                          </span>
                          {d.page_count ? <div className="text-[10px] text-slate-400">{d.page_count}p</div> : null}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-right font-mono text-[11px]">
                          <span className={wordCnt < 500 ? 'rounded bg-amber-100 px-1.5 py-0.5 font-bold text-amber-800 dark:bg-amber-950 dark:text-amber-200' : 'font-semibold text-slate-800 dark:text-slate-200'}>
                            {wordCnt.toLocaleString()}
                          </span>
                          {hasFeats && (
                            <div className="text-[10px] text-slate-400">
                              CV:{Number(sf.burstiness_cv || 0).toFixed(2)} · F:{Number(sf.heylighen_formality_f || 0).toFixed(0)}
                            </div>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3">
                          {hasAi ? (
                            <div className="space-y-1">
                              <span className={`inline-flex items-center rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(d.internal_ai_score_pct)}`}>
                                {Number(d.internal_ai_score_pct).toFixed(1)}% Ensemble
                              </span>
                              <div className="font-mono text-[10px] text-slate-500 dark:text-slate-400">
                                {aiSum.roberta_ai_pct !== null && aiSum.roberta_ai_pct !== undefined
                                  ? `RoB:${aiSum.roberta_ai_pct}% · OA:${aiSum.roberta_openai_pct ?? '—'}% · Ac:${aiSum.roberta_academic_pct ?? '—'}%`
                                  : 'Statistical'}
                              </div>
                              <div className="font-mono text-[10px] text-slate-400">
                                {aiSum.fast_detectgpt_ai_pct !== null && aiSum.fast_detectgpt_ai_pct !== undefined
                                  ? `FD:${aiSum.fast_detectgpt_ai_pct}% · Bino:${aiSum.binoculars_ai_pct ?? '—'}% · LRR:${aiSum.detect_lrr_ai_pct ?? '—'}%`
                                  : ''}
                              </div>
                              {(aiSum.turnitin_style_coverage_pct !== null && aiSum.turnitin_style_coverage_pct !== undefined) ||
                              (aiSum.drillbit_style_ai_pct !== null && aiSum.drillbit_style_ai_pct !== undefined) ||
                              (aiSum.gptzero_style_ai_pct !== null && aiSum.gptzero_style_ai_pct !== undefined) ? (
                                <div className="font-mono text-[10px] text-indigo-600 dark:text-indigo-300">
                                  {aiSum.turnitin_style_coverage_pct !== null && aiSum.turnitin_style_coverage_pct !== undefined
                                    ? `TI-S:${aiSum.turnitin_style_status === 'SUPPRESSED_UNDER_20_ASTERISK' ? '*<20%' : `${aiSum.turnitin_style_coverage_pct}%`} · `
                                    : ''}
                                  {aiSum.drillbit_style_ai_pct !== null && aiSum.drillbit_style_ai_pct !== undefined
                                    ? `DB-S:${aiSum.drillbit_style_ai_pct}%`
                                    : ''}
                                  {aiSum.gptzero_style_ai_pct !== null && aiSum.gptzero_style_ai_pct !== undefined
                                    ? ` · GZ-S:${aiSum.gptzero_style_ai_pct}%`
                                    : ''}
                                  {aiSum.quillbot_style_ai_pct !== null && aiSum.quillbot_style_ai_pct !== undefined
                                    ? ` · QB-S:${aiSum.quillbot_style_ai_pct}%`
                                    : ''}
                                  {aiSum.desklib_deberta_ai_pct !== null && aiSum.desklib_deberta_ai_pct !== undefined
                                    ? ` · DK:${aiSum.desklib_deberta_ai_pct}%`
                                    : ''}
                                </div>
                              ) : null}
                            </div>
                          ) : (
                            <span className="text-[11px] text-slate-400">Not scanned</span>
                          )}
                        </td>
                        <td className="max-w-[220px] px-3 py-3 text-[10px]">
                          {hasAi ? (
                            <div className="space-y-1">
                              <div className="font-mono text-slate-700 dark:text-slate-200">
                                PPL:{aiSum.neural_perplexity ?? '—'} · Curv:{aiSum.fast_detectgpt_curvature ?? '—'} · GLTR10:{aiSum.gltr_top10_pct ?? '—'}%
                              </div>
                              <div className="font-mono text-slate-400">
                                BinoR:{aiSum.binoculars_ratio ?? '—'} · LRR:{aiSum.detect_lrr_score ?? '—'} · PPL-CV:{aiSum.perplexity_burstiness_cv ?? '—'}
                              </div>
                              {(aiSum.top_ai_causes || []).length > 0 && (
                                <div className="flex flex-wrap gap-1 pt-0.5">
                                  {aiSum.top_ai_causes.slice(0, 2).map((c: any, idx: number) => (
                                    <span
                                      key={idx}
                                      className="inline-block truncate max-w-[205px] rounded bg-rose-50 px-1.5 py-0.5 font-medium text-rose-700 dark:bg-rose-950/60 dark:text-rose-300"
                                      title={`${c.label}: ${c.value} (${c.level}) — pushed AI score UP`}
                                    >
                                      + {c.label}: {c.value}
                                    </span>
                                  ))}
                                </div>
                              )}
                              {(aiSum.top_human_anchors || []).length > 0 && (
                                <div className="truncate text-[10px] text-emerald-700 dark:text-emerald-300" title="Strongest human-pulling trait">
                                  - {aiSum.top_human_anchors[0].label}: {aiSum.top_human_anchors[0].value}
                                </div>
                              )}
                            </div>
                          ) : hasFeats ? (
                            <div className="font-mono text-slate-500">
                              MTLD:{Number(sf.mtld || 0).toFixed(1)} · KE:{Number(sf.ke_formulaic_thesis_phrases_per_1k || 0).toFixed(1)}/1k
                            </div>
                          ) : (
                            <span className="text-slate-400">{d.feature_extraction_error ? 'Error' : 'Pending'}</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[10px]">
                          <div className="grid grid-cols-2 gap-x-2 text-slate-600 dark:text-slate-300">
                            <span>DB:{ds.drillbit_ai_pct !== '' ? `${ds.drillbit_ai_pct}%` : '—'}</span>
                            <span>TI:{ds.turnitin_ai_pct !== '' ? `${ds.turnitin_ai_pct}%` : '—'}</span>
                            <span>GZ:{ds.gptzero_ai_pct !== '' ? `${ds.gptzero_ai_pct}%` : '—'}</span>
                            <span>QB:{ds.quillbot_ai_pct !== '' ? `${ds.quillbot_ai_pct}%` : '—'}</span>
                            <span>CL:{ds.copyleaks_ai_pct !== '' ? `${ds.copyleaks_ai_pct}%` : '—'}</span>
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={scanningDocId === d.document_file_id}
                              onClick={() => handleScanSingleDocAi(d.document_file_id, false)}
                              className={`rounded-md px-2.5 py-1 text-[11px] font-semibold inline-flex items-center gap-1 transition ${
                                hasAi
                                  ? 'bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800'
                                  : 'bg-rose-600 text-white hover:bg-rose-700'
                              }`}
                              title="View or immediately run the Internal Neural AI Scanner for this document"
                            >
                              {scanningDocId === d.document_file_id ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : (
                                <Cpu className="h-3 w-3" />
                              )}
                              AI Score
                            </button>
                            <button
                              type="button"
                              onClick={() => openDocumentInspector(d.document_file_id)}
                              className="btn-secondary px-2.5 py-1 text-[11px]"
                            >
                              Features
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-xs dark:border-slate-800">
            <span className="text-slate-500">Page {page} of {totalPages}</span>
            <div className="flex gap-2">
              <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="btn-secondary py-1 text-xs">
                Previous
              </button>
              <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} className="btn-secondary py-1 text-xs">
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: Corpus Descriptive Feature Report */}
      {activeTab === 'report' && (
        <div className="space-y-4">
          {(report?.dimensions || []).map((dim: any) => (
            <div key={dim.id} className="card overflow-hidden">
              <div className="border-b border-slate-200 bg-slate-50 px-5 py-3 dark:border-slate-800 dark:bg-slate-950">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">{dim.label}</h3>
                  <span className="font-mono text-xs text-slate-500">{dim.feature_count} features</span>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">{dim.hypothesis}</p>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                  <thead className="bg-slate-50/60 text-left font-semibold uppercase text-slate-500 dark:bg-slate-900/50">
                    <tr>
                      <th className="px-5 py-2">Feature Column</th>
                      <th className="px-3 py-2 text-right">N</th>
                      <th className="px-3 py-2 text-right">Mean</th>
                      <th className="px-3 py-2 text-right">SD</th>
                      <th className="px-3 py-2 text-right">Median</th>
                      <th className="px-3 py-2 text-right">Min</th>
                      <th className="px-3 py-2 text-right">Max</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                    {(dim.features || []).length === 0 ? (
                      <tr>
                        <td colSpan={7} className="px-5 py-4 text-center font-sans text-slate-400">
                          Click &quot;Extract 140 Features&quot; to populate corpus statistics.
                        </td>
                      </tr>
                    ) : (
                      dim.features.map((f: any) => (
                        <tr key={f.feature} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                          <td className="px-5 py-1.5 text-slate-800 dark:text-slate-200">{f.feature}</td>
                          <td className="px-3 py-1.5 text-right">{f.n}</td>
                          <td className="px-3 py-1.5 text-right font-semibold">{f.mean}</td>
                          <td className="px-3 py-1.5 text-right text-slate-500">{f.sd}</td>
                          <td className="px-3 py-1.5 text-right">{f.median}</td>
                          <td className="px-3 py-1.5 text-right text-slate-500">{f.min}</td>
                          <td className="px-3 py-1.5 text-right text-slate-500">{f.max}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* TAB 3: Internal AI + 5 External Detectors False-Positive Drivers */}
      {activeTab === 'detectors' && (
        <div className="space-y-6">
          {/* Internal Neural AI Scanner Drivers */}
          <div className="card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
              <div>
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                  Internal Neural AI Scanner: Top Stylometric False-Positive Drivers (&ge;50% Flagged Pre-AI vs &lt;50% Human-Like)
                </h3>
                <p className="text-xs text-slate-500">
                  Ranked by |Cohen&apos;s d| across all 140 features — reveals immediately which linguistic, burstiness, and Kenyan/L2 traits trigger false positives on your pre-2021 corpus.
                </p>
              </div>
              <button type="button" onClick={() => handleDownloadCsv(highAiThreshold)} className="btn-secondary text-xs">
                <Download className="h-3.5 w-3.5" /> Export High-AI CSV
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-4 py-2.5">Feature</th>
                    <th className="px-3 py-2.5">Dimension</th>
                    <th className="px-3 py-2.5 text-right">High-AI FP Mean ± SD</th>
                    <th className="px-3 py-2.5 text-right">Human-Like Mean ± SD</th>
                    <th className="px-3 py-2.5 text-right">Cohen&apos;s d</th>
                    <th className="px-3 py-2.5">Effect</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                  {(report?.internal_ai_false_positive_drivers || []).length === 0 ? (
                    <tr>
                      <td colSpan={6} className="px-5 py-6 text-center font-sans text-slate-400">
                        Run &quot;Scan All Documents (AI Score)&quot; to populate Cohen&apos;s d false-positive drivers across your pre-2021 theses.
                      </td>
                    </tr>
                  ) : (
                    report.internal_ai_false_positive_drivers.map((drv: any) => (
                      <tr key={drv.feature}>
                        <td className="px-4 py-2 font-semibold">{drv.feature}</td>
                        <td className="px-3 py-2 font-sans text-slate-500">{drv.dimension_label}</td>
                        <td className="px-3 py-2 text-right">{drv.fp_mean} ± {drv.fp_sd}</td>
                        <td className="px-3 py-2 text-right">{drv.tn_mean} ± {drv.tn_sd}</td>
                        <td className="px-3 py-2 text-right font-bold text-rose-700 dark:text-rose-300">{drv.cohens_d}</td>
                        <td className="px-3 py-2 font-sans capitalize">{drv.effect_magnitude}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* 5 External Commercial Detectors */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {(report?.detectors || []).map((det: any) => (
              <div key={det.key} className="card p-4 space-y-1">
                <div className="text-xs font-semibold text-slate-900 dark:text-white">{det.label}</div>
                <div className="font-mono text-[10px] text-slate-400">{det.pct_column}</div>
                <div className="pt-1 font-mono text-xl font-bold text-brand-700 dark:text-brand-300">
                  {det.false_positive_rate_pct !== null ? `${det.false_positive_rate_pct}% FPR` : 'Awaiting CSV'}
                </div>
                <div className="text-[11px] text-slate-500">
                  {det.scored_count > 0
                    ? `${det.false_positive_count}/${det.scored_count} flagged · mean ${det.mean_ai_pct}%`
                    : 'Download CSV, enter % & re-import'}
                </div>
              </div>
            ))}
          </div>

          <div className="card overflow-hidden">
            <div className="border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                External Commercial Detectors (Drillbit / Turnitin / GPTZero / QuillBot / Copyleaks): Cohen&apos;s d Drivers
              </h3>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-4 py-2.5">Feature</th>
                    <th className="px-3 py-2.5">Dimension</th>
                    <th className="px-3 py-2.5 text-right">False-Positive Mean ± SD</th>
                    <th className="px-3 py-2.5 text-right">Human-OK Mean ± SD</th>
                    <th className="px-3 py-2.5 text-right">Cohen&apos;s d</th>
                    <th className="px-3 py-2.5">Effect</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                  {(report?.top_false_positive_drivers || []).length === 0 ? (
                    <tr>
                      <td colSpan={6} className="px-5 py-6 text-center font-sans text-slate-400">
                        Import filled predictions from Drillbit, Turnitin, GPTZero, QuillBot, or Copyleaks to compute commercial-detector Cohen&apos;s d drivers.
                      </td>
                    </tr>
                  ) : (
                    report.top_false_positive_drivers.map((drv: any) => (
                      <tr key={drv.feature}>
                        <td className="px-4 py-2 font-semibold">{drv.feature}</td>
                        <td className="px-3 py-2 font-sans text-slate-500">{drv.dimension_label}</td>
                        <td className="px-3 py-2 text-right">{drv.fp_mean} ± {drv.fp_sd}</td>
                        <td className="px-3 py-2 text-right">{drv.tn_mean} ± {drv.tn_sd}</td>
                        <td className="px-3 py-2 text-right font-bold text-brand-700 dark:text-brand-300">{drv.cohens_d}</td>
                        <td className="px-3 py-2 font-sans capitalize">{drv.effect_magnitude}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* MODAL 1: 6-Model Internal Neural AI Scanner & Bidirectional Explainability Modal */}
      {aiModalData && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4">
          <div className="card flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div className="min-w-0 pr-4">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                    Internal Multi-Model AI Scanner &amp; Explainability: {aiModalData.file_name}
                  </h3>
                  <span className={`rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(aiModalData.internal_ai_score_pct)}`}>
                    {Number(aiModalData.internal_ai_score_pct || 0).toFixed(1)}% Ensemble AI
                  </span>
                  {aiModalData.scan?.has_out_of_fold_shap && (
                    <span className="rounded bg-indigo-100 px-2 py-0.5 text-[10px] font-semibold text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200">
                      Out-of-Fold SHAP Active
                    </span>
                  )}
                </div>
                <p className="truncate text-xs text-slate-500">
                  {aiModalData.university} · Published: {aiModalData.date_published || 'Unknown'} · Engine: {aiModalData.scan?.scanner_engine}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={scanningDocId === aiModalData.document_file_id || scanningDesklib}
                  onClick={() => handleScanSingleDocAi(aiModalData.document_file_id, false, true)}
                  className="rounded-lg border border-indigo-300 bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-800 hover:bg-indigo-100 disabled:opacity-50 dark:border-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-200 inline-flex items-center gap-1.5"
                  title="On-demand benchmark using desklib/ai-text-detector-v1.01 (DeBERTa-v3-Large, #1 on RAID benchmark)"
                >
                  {scanningDesklib ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Cpu className="h-3.5 w-3.5" />}
                  {scanningDesklib
                    ? 'Running DeBERTa-v3-Large...'
                    : aiModalData.scan?.desklib_deberta_ai_pct !== null && aiModalData.scan?.desklib_deberta_ai_pct !== undefined
                      ? `Desklib: ${Number(aiModalData.scan.desklib_deberta_ai_pct).toFixed(1)}%`
                      : 'Run Desklib DeBERTa-v3-Large'}
                </button>
                <button
                  type="button"
                  disabled={scanningDocId === aiModalData.document_file_id}
                  onClick={() => handleScanSingleDocAi(aiModalData.document_file_id, true, false)}
                  className="btn-secondary px-2.5 py-1 text-xs"
                  title="Re-scan with all 6 open-source neural detectors + Turnitin/DrillBit/GPTZero/QuillBot replications"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${scanningDocId === aiModalData.document_file_id && !scanningDesklib ? 'animate-spin' : ''}`} />
                  Re-Scan (6 Models + 4 Replications)
                </button>
                <button type="button" onClick={() => setAiModalData(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto p-6 text-xs">
              {/* Plain-English Document Verdict Banner (Explains WHY score is HIGH or LOW) */}
              {aiModalData.scan?.score_explanation_summary && (
                <div className={`rounded-lg border p-3.5 leading-relaxed ${
                  Number(aiModalData.internal_ai_score_pct || 0) >= 50
                    ? 'border-red-200 bg-red-50/70 text-red-950 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-100'
                    : Number(aiModalData.internal_ai_score_pct || 0) >= 20
                      ? 'border-amber-200 bg-amber-50/70 text-amber-950 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-100'
                      : 'border-emerald-200 bg-emerald-50/70 text-emerald-950 dark:border-emerald-900/60 dark:bg-emerald-950/30 dark:text-emerald-100'
                }`}>
                  <div className="mb-1 text-[10px] font-bold uppercase tracking-wider opacity-80">
                    Why This Document Received This Score
                  </div>
                  <p className="text-xs font-medium">{aiModalData.scan.score_explanation_summary}</p>
                </div>
              )}

              {/* Per-Model Breakdown Grid (All 6 Open-Source Neural Detectors + Stylometric Baseline) */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h4 className="font-semibold uppercase tracking-wider text-slate-500">
                    Individual Open-Source AI Detector Scores &amp; Per-Model Explanations
                  </h4>
                  <span className="font-mono text-[11px] text-slate-500">
                    {aiModalData.scan?.chunks_analyzed || 0} stratified passages · PPL: {aiModalData.scan?.neural_perplexity ?? '—'} · GLTR Top-10: {aiModalData.scan?.gltr_top10_pct ?? '—'}%
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                  {(aiModalData.scan?.model_scores || []).map((m: any) => (
                    <div key={m.key} className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900/60">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate font-semibold text-slate-900 dark:text-white">{m.name}</div>
                          <div className="text-[10px] text-slate-400">{m.paradigm}</div>
                        </div>
                        <span className={`shrink-0 rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(m.score_pct)}`}>
                          {Number(m.score_pct ?? 0).toFixed(1)}%
                        </span>
                      </div>
                      <div className="mt-1.5 font-mono text-[10px] text-slate-500">{m.metric_detail}</div>
                      <p className="mt-1.5 text-[11px] leading-snug text-slate-600 dark:text-slate-300">{m.why}</p>
                    </div>
                  ))}
                </div>
              </div>

              {/* Commercial-Style Open-Source Architectural Replications (Turnitin, DrillBit, GPTZero, QuillBot + Desklib SOTA) */}
              {(() => {
                const creps = aiModalData.scan?.commercial_replications || {};
                const tRep = creps.turnitin_style;
                const dRep = creps.drillbit_style;
                const gRep = creps.gptzero_style;
                const qRep = creps.quillbot_style;
                const dkRep = creps.desklib_deberta;
                return (
                  <div className="space-y-3 rounded-xl border border-indigo-200/80 bg-indigo-50/30 p-4 dark:border-indigo-900/60 dark:bg-indigo-950/20">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <h4 className="font-semibold uppercase tracking-wider text-indigo-800 dark:text-indigo-200">
                          Commercial-Style Open-Source Architectural Replications (Transparent Free Equivalents)
                        </h4>
                        <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-400">
                          Locally replicates the documented architectures of Turnitin, DrillBit, GPTZero, and QuillBot. Exported in dedicated <code className="font-mono">*_style_*</code> columns strictly separate from real commercial scores.
                        </p>
                      </div>
                      <span className="rounded bg-indigo-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-800 dark:bg-indigo-900/60 dark:text-indigo-200">
                        Academic Integrity Compliant
                      </span>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      {/* 1. Turnitin-Style (AIW-2 Sliding-Window) */}
                      <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900/70 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-semibold text-slate-900 dark:text-white">
                              Turnitin-Style (AIW-2 Sliding-Window)
                            </div>
                            <div className="text-[10px] text-slate-400">
                              Overlapping 250w windows · Sentence aggregation · &lt;20% asterisk rule
                            </div>
                          </div>
                          {tRep ? (
                            <span className={`shrink-0 rounded px-2 py-0.5 font-mono text-xs font-bold ${
                              tRep.status === 'FLAGGED'
                                ? 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200'
                                : tRep.status === 'SUPPRESSED_UNDER_20_ASTERISK'
                                  ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200'
                                  : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200'
                            }`}>
                              {tRep.status === 'INCONCLUSIVE_UNDER_300W'
                                ? '<300w N/A'
                                : tRep.status === 'SUPPRESSED_UNDER_20_ASTERISK'
                                  ? `* (${tRep.coverage_pct}%)`
                                  : `${tRep.coverage_pct}%`}
                            </span>
                          ) : (
                            <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-500 dark:bg-slate-800">
                              Re-Scan Needed
                            </span>
                          )}
                        </div>
                        {tRep ? (
                          <>
                            <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-500">
                              <span>Status: <strong className="text-slate-800 dark:text-slate-200">{tRep.display_label}</strong></span>
                              <span>·</span>
                              <span>{tRep.windows_evaluated} windows</span>
                              <span>·</span>
                              <span>{tRep.flagged_sentences}/{tRep.total_sentences} sents flagged</span>
                            </div>
                            <p className="text-[11px] leading-snug text-slate-600 dark:text-slate-300">{tRep.explanation}</p>
                            {(tRep.top_highlighted_sentences || []).length > 0 && (
                              <div className="max-h-28 space-y-1 overflow-y-auto rounded bg-slate-50 p-2 dark:bg-slate-950/70">
                                <div className="text-[10px] font-semibold uppercase text-slate-500">
                                  Top Highlighted Sentences (p &ge; 0.70)
                                </div>
                                {tRep.top_highlighted_sentences.slice(0, 4).map((hs: any, i: number) => (
                                  <div key={i} className="flex items-start justify-between gap-2 text-[10px] text-slate-700 dark:text-slate-300">
                                    <span className="line-clamp-2">{hs.text}</span>
                                    <span className="shrink-0 font-mono font-bold text-rose-600 dark:text-rose-400">
                                      {hs.ai_prob_pct}%
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </>
                        ) : (
                          <p className="text-[11px] text-slate-500">
                            This document was cached under scanner v2.0. Click <strong>Re-Scan (6 Models + 4 Replications)</strong> above to compute Turnitin-Style overlapping 250-word sliding windows and sentence highlights.
                          </p>
                        )}
                      </div>

                      {/* 2. DrillBit-Style (4-Pillar Ensemble) */}
                      <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900/70 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-semibold text-slate-900 dark:text-white">
                              DrillBit-Style (4-Pillar Hybrid Ensemble)
                            </div>
                            <div className="text-[10px] text-slate-400">
                              45% Transformer · 25% PPL/Burstiness · 18% Stylometry · 12% N-gram
                            </div>
                          </div>
                          {dRep ? (
                            <span className={`shrink-0 rounded px-2 py-0.5 font-mono text-xs font-bold ${
                              dRep.flag ? 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200' : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200'
                            }`}>
                              {Number(dRep.ai_pct).toFixed(1)}%
                            </span>
                          ) : (
                            <span className="text-[10px] text-slate-400">—</span>
                          )}
                        </div>
                        {dRep && (
                          <>
                            <div className="grid grid-cols-2 gap-1.5 font-mono text-[10px]">
                              {[
                                ['Transformer (45%)', dRep.pillars?.transformer_pct],
                                ['PPL & Burstiness (25%)', dRep.pillars?.perplexity_burstiness_pct],
                                ['Stylometry (18%)', dRep.pillars?.stylometric_uniformity_pct],
                                ['N-gram/Cohesion (12%)', dRep.pillars?.ngram_cohesion_pct],
                              ].map(([lbl, val]: any) => (
                                <div key={lbl} className="rounded bg-slate-50 px-2 py-1 dark:bg-slate-950/70">
                                  <div className="flex justify-between">
                                    <span className="text-slate-500">{lbl}</span>
                                    <span className="font-bold text-slate-800 dark:text-slate-200">{Number(val ?? 0).toFixed(1)}%</span>
                                  </div>
                                  <div className="mt-1 h-1 w-full rounded-full bg-slate-200 dark:bg-slate-800">
                                    <div className="h-full rounded-full bg-indigo-500" style={{ width: `${Math.min(100, Math.max(4, Number(val ?? 0)))}%` }} />
                                  </div>
                                </div>
                              ))}
                            </div>
                            <p className="text-[11px] leading-snug text-slate-600 dark:text-slate-300">{dRep.explanation}</p>
                          </>
                        )}
                      </div>

                      {/* 3. GPTZero-Style (Perplexity-Burstiness 3-Class) */}
                      <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900/70 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-semibold text-slate-900 dark:text-white">
                              GPTZero-Style (Perplexity-Burstiness 3-Class)
                            </div>
                            <div className="text-[10px] text-slate-400">
                              DistilGPT2 Perplexity + Burstiness SD + Deep Classifier Verdict
                            </div>
                          </div>
                          {gRep ? (
                            <div className="flex items-center gap-1.5">
                              <span className={`rounded px-2 py-0.5 text-[10px] font-bold uppercase ${
                                gRep.classification === 'AI'
                                  ? 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200'
                                  : gRep.classification === 'Mixed'
                                    ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200'
                                    : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200'
                              }`}>
                                {gRep.classification}
                              </span>
                              <span className={`rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(gRep.ai_pct)}`}>
                                {Number(gRep.ai_pct).toFixed(1)}%
                              </span>
                            </div>
                          ) : (
                            <span className="text-[10px] text-slate-400">—</span>
                          )}
                        </div>
                        {gRep && (
                          <>
                            <div className="grid grid-cols-3 gap-1.5 font-mono text-[10px]">
                              <div className="rounded bg-slate-50 px-2 py-1 dark:bg-slate-950/70">
                                <div className="text-slate-400">Mean PPL</div>
                                <div className="font-bold text-slate-800 dark:text-slate-200">{gRep.mean_perplexity ?? '—'}</div>
                              </div>
                              <div className="rounded bg-slate-50 px-2 py-1 dark:bg-slate-950/70">
                                <div className="text-slate-400">Burstiness SD</div>
                                <div className="font-bold text-slate-800 dark:text-slate-200">{gRep.ppl_burstiness_sd ?? '—'}</div>
                              </div>
                              <div className="rounded bg-slate-50 px-2 py-1 dark:bg-slate-950/70">
                                <div className="text-slate-400">Flagged Sents</div>
                                <div className="font-bold text-slate-800 dark:text-slate-200">{gRep.flagged_sentences_pct ?? 0}%</div>
                              </div>
                            </div>
                            <p className="text-[11px] leading-snug text-slate-600 dark:text-slate-300">{gRep.explanation}</p>
                          </>
                        )}
                      </div>

                      {/* 4. QuillBot-Style (Granular 3-Way Paragraph Split) */}
                      <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900/70 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-semibold text-slate-900 dark:text-white">
                              QuillBot-Style (3-Way Paragraph Split)
                            </div>
                            <div className="text-[10px] text-slate-400">
                              AI-Generated vs. AI-Refined/Paraphrased vs. Human-Written
                            </div>
                          </div>
                          {qRep ? (
                            <span className={`shrink-0 rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(qRep.ai_pct)}`}>
                              {Number(qRep.ai_pct).toFixed(1)}% AI
                            </span>
                          ) : (
                            <span className="text-[10px] text-slate-400">—</span>
                          )}
                        </div>
                        {qRep && (
                          <>
                            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800 flex">
                              <div className="bg-rose-500 h-full" style={{ width: `${qRep.ai_generated_pct}%` }} title={`AI-Generated: ${qRep.ai_generated_pct}%`} />
                              <div className="bg-amber-400 h-full" style={{ width: `${qRep.ai_refined_pct}%` }} title={`AI-Refined: ${qRep.ai_refined_pct}%`} />
                              <div className="bg-emerald-500 h-full" style={{ width: `${qRep.human_pct}%` }} title={`Human-Written: ${qRep.human_pct}%`} />
                            </div>
                            <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                              <span className="text-rose-700 dark:text-rose-300">AI-Gen: <strong>{qRep.ai_generated_pct}%</strong></span>
                              <span className="text-amber-700 dark:text-amber-300">AI-Refined: <strong>{qRep.ai_refined_pct}%</strong></span>
                              <span className="text-emerald-700 dark:text-emerald-300">Human: <strong>{qRep.human_pct}%</strong></span>
                            </div>
                            <p className="text-[11px] leading-snug text-slate-600 dark:text-slate-300">{qRep.explanation}</p>
                          </>
                        )}
                      </div>
                    </div>

                    {/* 5. On-Demand SOTA Benchmark: Desklib DeBERTa-v3-Large (#1 on RAID) */}
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-white px-3.5 py-2.5 dark:border-indigo-900 dark:bg-slate-900/70">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-slate-900 dark:text-white">
                            SOTA Open-Source Benchmark: Desklib DeBERTa-v3-Large (RAID #1)
                          </span>
                          {dkRep && (
                            <span className={`rounded px-2 py-0.5 font-mono text-xs font-bold ${aiScoreBadgeClasses(dkRep.mean_ai_pct)}`}>
                              {Number(dkRep.mean_ai_pct).toFixed(1)}% AI
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          {dkRep
                            ? `Evaluated ${dkRep.passages_evaluated} passages (Max chunk: ${dkRep.max_chunk_pct}%, Flagged chunks: ${dkRep.flagged_chunks_pct}%) using desklib/ai-text-detector-v1.01.`
                            : 'On-demand 435M-parameter DeBERTa-v3-Large verifier (#1 open-source model on the RAID benchmark; runs ~10-20s on CPU and immediately frees RAM).'}
                        </div>
                      </div>
                      {!dkRep && (
                        <button
                          type="button"
                          disabled={scanningDocId === aiModalData.document_file_id || scanningDesklib}
                          onClick={() => handleScanSingleDocAi(aiModalData.document_file_id, false, true)}
                          className="btn-primary px-3 py-1.5 text-xs shrink-0"
                        >
                          {scanningDesklib ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Cpu className="h-3.5 w-3.5" />}
                          {scanningDesklib ? 'Scoring...' : 'Run Desklib Benchmark'}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })()}

              {/* Complete Bidirectional Feature Attribution Table (Explains BOTH + AI-Pushing AND - Human-Pulling Features) */}
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h4 className="font-semibold uppercase tracking-wider text-slate-500">
                      Complete Feature-by-Feature Contribution Breakdown (All 17 Thesis Families)
                    </h4>
                    <p className="text-[11px] text-slate-500">
                      Shows exact document value, corpus percentile (High/Moderate/Low), and whether each feature pushed the AI score UP (+) or pulled it DOWN toward Human (-).
                    </p>
                  </div>
                  <div className="flex items-center gap-1 rounded-lg border border-slate-200 p-0.5 dark:border-slate-800">
                    <button
                      type="button"
                      onClick={() => setAiFeatureFilter('all')}
                      className={`rounded px-2.5 py-1 text-[11px] font-medium ${aiFeatureFilter === 'all' ? 'bg-slate-900 text-white dark:bg-white dark:text-slate-900' : 'text-slate-600 dark:text-slate-400'}`}
                    >
                      All ({(aiModalData.scan?.feature_contributions || []).length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setAiFeatureFilter('up')}
                      className={`rounded px-2.5 py-1 text-[11px] font-medium ${aiFeatureFilter === 'up' ? 'bg-red-600 text-white' : 'text-red-700 dark:text-red-300'}`}
                    >
                      + Pushed AI UP ({(aiModalData.scan?.top_ai_pushing || []).length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setAiFeatureFilter('down')}
                      className={`rounded px-2.5 py-1 text-[11px] font-medium ${aiFeatureFilter === 'down' ? 'bg-emerald-600 text-white' : 'text-emerald-700 dark:text-emerald-300'}`}
                    >
                      - Pulled Human DOWN ({(aiModalData.scan?.top_human_pulling || []).length})
                    </button>
                  </div>
                </div>

                <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-3 py-2">Feature &amp; Family</th>
                        <th className="px-3 py-2 text-right">Doc Value</th>
                        <th className="px-3 py-2">Level (Corpus Pct)</th>
                        <th className="px-3 py-2">Direction &amp; Contribution</th>
                        <th className="px-3 py-2">Why It Affected This Score</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                      {(aiModalData.scan?.feature_contributions || [])
                        .filter((fc: any) =>
                          aiFeatureFilter === 'all'
                            ? true
                            : aiFeatureFilter === 'up'
                              ? fc.direction === 'pushes_ai_up'
                              : fc.direction === 'pulls_human_down'
                        )
                        .map((fc: any) => {
                          const isUp = fc.direction === 'pushes_ai_up';
                          const isDown = fc.direction === 'pulls_human_down';
                          const mag = Math.min(100, Math.round(Math.abs(Number(fc.signed_contribution || 0)) * (fc.attribution_source === 'out_of_fold_shap' ? 220 : 38)));
                          return (
                            <tr key={fc.feature} className="hover:bg-slate-50/70 dark:hover:bg-slate-900/40">
                              <td className="px-3 py-2 align-top">
                                <div className="font-semibold text-slate-900 dark:text-white">{fc.label}</div>
                                <div className="text-[10px] text-slate-400">{fc.family}</div>
                              </td>
                              <td className="px-3 py-2 text-right align-top font-mono font-semibold text-slate-800 dark:text-slate-200">
                                {fc.formatted_value}
                                <div className="text-[10px] font-normal text-slate-400">
                                  z={fc.z_score >= 0 ? `+${fc.z_score}` : fc.z_score}
                                </div>
                              </td>
                              <td className="px-3 py-2 align-top">
                                <span className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  fc.level.includes('High')
                                    ? 'bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200'
                                    : fc.level.includes('Low')
                                      ? 'bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-200'
                                      : 'bg-slate-100 text-slate-600 dark:bg-slate-900 dark:text-slate-400'
                                }`}>
                                  {fc.level} (P{Math.round(fc.corpus_percentile)})
                                </span>
                              </td>
                              <td className="min-w-[160px] px-3 py-2 align-top">
                                <div className="flex items-center justify-between gap-1 font-mono text-[10px] font-bold">
                                  <span className={isUp ? 'text-red-700 dark:text-red-300' : isDown ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-400'}>
                                    {isUp ? '+ Pushes AI UP' : isDown ? '- Pulls Human' : 'Neutral'}
                                  </span>
                                  <span className="text-slate-600 dark:text-slate-300">
                                    {fc.shap_value !== null && fc.shap_value !== undefined
                                      ? `SHAP ${fc.shap_value >= 0 ? '+' : ''}${fc.shap_value.toFixed(3)}`
                                      : `${fc.signed_contribution >= 0 ? '+' : ''}${Number(fc.signed_contribution).toFixed(2)}`}
                                  </span>
                                </div>
                                <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                                  <div
                                    className={`h-full rounded-full ${isUp ? 'bg-red-500' : isDown ? 'bg-emerald-500' : 'bg-slate-300 dark:bg-slate-600'}`}
                                    style={{ width: `${Math.max(6, mag)}%` }}
                                  />
                                </div>
                              </td>
                              <td className="max-w-xs px-3 py-2 align-top text-[11px] leading-snug text-slate-600 dark:text-slate-300">
                                {fc.explanation}
                              </td>
                            </tr>
                          );
                        })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Highest-Scoring Passages */}
              {(aiModalData.scan?.top_flagged_passages || []).length > 0 && (
                <div className="space-y-2">
                  <h4 className="font-semibold uppercase tracking-wider text-slate-500">
                    Highest-AI-Scoring Passages Inside This Document
                  </h4>
                  <div className="space-y-2">
                    {aiModalData.scan.top_flagged_passages.map((ch: any) => (
                      <div key={ch.chunk_index} className="space-y-1.5 rounded-lg border border-slate-200 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-950/50">
                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                          <span className="font-semibold text-slate-700 dark:text-slate-300">
                            Passage #{ch.chunk_index} (word offset {ch.word_offset})
                          </span>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className={`rounded px-2 py-0.5 font-bold ${aiScoreBadgeClasses(ch.chunk_ai_pct)}`}>
                              {ch.chunk_ai_pct}% AI
                            </span>
                            {ch.roberta_pct !== null && ch.roberta_pct !== undefined && <span className="text-slate-500">RoB-v1:{ch.roberta_pct}%</span>}
                            {ch.roberta_openai_pct !== null && ch.roberta_openai_pct !== undefined && <span className="text-slate-500">RoB-OA:{ch.roberta_openai_pct}%</span>}
                            {ch.roberta_academic_pct !== null && ch.roberta_academic_pct !== undefined && <span className="text-slate-500">RoB-Acad:{ch.roberta_academic_pct}%</span>}
                            {ch.fast_detectgpt_pct !== null && ch.fast_detectgpt_pct !== undefined && <span className="text-slate-500">FD:{ch.fast_detectgpt_pct}%</span>}
                            {ch.binoculars_pct !== null && ch.binoculars_pct !== undefined && <span className="text-slate-500">Bino:{ch.binoculars_pct}%</span>}
                            {ch.neural_perplexity !== null && ch.neural_perplexity !== undefined && <span className="text-slate-500">PPL:{ch.neural_perplexity}</span>}
                          </div>
                        </div>
                        <p className="leading-relaxed text-slate-700 dark:text-slate-300">{ch.excerpt_preview}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* MODAL 2: Upload Document(s) Directly into Thesis Feature Extractor */}
      {showUploadModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <form onSubmit={handleUploadDocuments} className="card w-full max-w-lg overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div className="flex items-center gap-2">
                <FileUp className="h-4 w-4 text-brand-600" />
                <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                  Upload Thesis Document(s) to Extractor &amp; AI Scanner
                </h3>
              </div>
              <button type="button" onClick={() => setShowUploadModal(false)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="space-y-4 p-6 text-xs">
              <div>
                <label className="mb-1 block font-semibold">Select PDF, DOCX, or TXT File(s)</label>
                <input
                  type="file"
                  multiple
                  required
                  accept=".pdf,.docx,.doc,.txt"
                  onChange={(e) => setUploadFiles(Array.from(e.target.files || []))}
                  className="input-field py-2 text-xs"
                />
                {uploadFiles.length > 0 && (
                  <div className="mt-1 font-mono text-[11px] text-brand-700 dark:text-brand-300">
                    {uploadFiles.length} file(s) selected ({uploadFiles.map((f) => f.name).join(', ').slice(0, 120)})
                  </div>
                )}
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block font-medium">University / Institution</label>
                  <input
                    type="text"
                    value={uploadUniversity}
                    onChange={(e) => setUploadUniversity(e.target.value)}
                    placeholder="e.g. University of Nairobi"
                    className="input-field text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium">Date Published (YYYY or YYYY-MM-DD)</label>
                  <input
                    type="text"
                    value={uploadDatePub}
                    onChange={(e) => setUploadDatePub(e.target.value)}
                    placeholder="e.g. 2018-06-15"
                    className="input-field font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium">Academic Discipline (optional)</label>
                  <select value={uploadDiscipline} onChange={(e) => setUploadDiscipline(e.target.value)} className="input-field text-xs">
                    {DISCIPLINE_OPTIONS.map((d) => (
                      <option key={d || 'auto'} value={d}>{d || 'Auto-detect from thesis'}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block font-medium">Document Level</label>
                  <select value={uploadDocType} onChange={(e) => setUploadDocType(e.target.value)} className="input-field text-xs">
                    {DOC_TYPE_OPTIONS.map((dt) => (
                      <option key={dt || 'auto'} value={dt}>{dt || 'Auto-detect'}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="space-y-2">
                <label className="flex items-center gap-2 font-medium text-slate-700 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={uploadRunAi}
                    onChange={(e) => setUploadRunAi(e.target.checked)}
                    className="rounded border-slate-300 text-rose-600"
                  />
                  Immediately extract all 140 features &amp; run 6-Model Internal AI Scanner on upload
                </label>
                <label className="flex items-center gap-2 text-slate-600 dark:text-slate-400">
                  <input
                    type="checkbox"
                    checked={uploadIsAiRef}
                    onChange={(e) => setUploadIsAiRef(e.target.checked)}
                    className="rounded border-slate-300 text-indigo-600"
                  />
                  Tag as matched AI-generated reference text (for Chapter 4 Approach A: Human vs. AI experiments)
                </label>
              </div>
              <div className="flex justify-end gap-2 border-t border-slate-200 pt-4 dark:border-slate-800">
                <button type="button" onClick={() => setShowUploadModal(false)} className="btn-secondary text-xs">
                  Cancel
                </button>
                <button type="submit" disabled={uploadingDocs || uploadFiles.length === 0} className="btn-primary text-xs">
                  {uploadingDocs ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileUp className="h-4 w-4" />}
                  {uploadingDocs ? 'Uploading & Scanning...' : 'Upload, Extract & Scan'}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}

      {/* MODAL 3: 140-Feature Inspector & 5 External AI Detectors Editor */}
      {(inspectDetail || loadingDetail) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="card flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div className="min-w-0 pr-4">
                <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                  {loadingDetail ? 'Extracting v4.0 Thesis Features...' : inspectDetail.file_name}
                </h3>
                {inspectDetail && (
                  <p className="truncate text-xs text-slate-500">
                    {inspectDetail.university} · Published: {inspectDetail.date_published || 'Unknown'} · {inspectDetail.document_title}
                  </p>
                )}
              </div>
              <button type="button" onClick={() => setInspectDetail(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>

            {loadingDetail ? (
              <div className="flex items-center justify-center gap-3 py-16 text-sm text-slate-500">
                <Loader2 className="h-5 w-5 animate-spin text-brand-600" />
                Running spaCy &amp; v4.0 stylometric analysis...
              </div>
            ) : (
              <div className="flex-1 space-y-6 overflow-y-auto p-6 text-xs">
                {/* Editable Document Metadata Panel */}
                <form onSubmit={handleSaveMetadata} className="rounded-lg border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-900/50 space-y-3">
                  <div className="flex items-center justify-between">
                    <h4 className="font-semibold text-slate-900 dark:text-white">
                      Edit Document Metadata (Title, University, Publication Date, Discipline &amp; Level)
                    </h4>
                    <button type="submit" disabled={savingMeta} className="btn-secondary px-3 py-1 text-xs">
                      {savingMeta ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                      Save Metadata
                    </button>
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                    <div className="sm:col-span-2">
                      <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">Document Title</label>
                      <input
                        type="text"
                        value={metaForm.document_title ?? ''}
                        onChange={(e) => setMetaForm({ ...metaForm, document_title: e.target.value })}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">Publication Date / Year</label>
                      <input
                        type="text"
                        placeholder="e.g. 2018 or 2018-06-15"
                        value={metaForm.date_published ?? ''}
                        onChange={(e) => setMetaForm({ ...metaForm, date_published: e.target.value })}
                        className="input-field font-mono text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">University</label>
                      <input
                        type="text"
                        value={metaForm.university ?? ''}
                        onChange={(e) => setMetaForm({ ...metaForm, university: e.target.value })}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">Academic Discipline</label>
                      <select
                        value={metaForm.discipline ?? ''}
                        onChange={(e) => setMetaForm({ ...metaForm, discipline: e.target.value })}
                        className="input-field text-xs"
                      >
                        {DISCIPLINE_OPTIONS.map((opt) => (
                          <option key={opt || 'unassigned'} value={opt}>{opt || 'Unassigned'}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">Document Level</label>
                      <select
                        value={metaForm.doc_type ?? ''}
                        onChange={(e) => setMetaForm({ ...metaForm, doc_type: e.target.value })}
                        className="input-field text-xs"
                      >
                        {DOC_TYPE_OPTIONS.map((opt) => (
                          <option key={opt || 'unspecified'} value={opt}>{opt || 'Unspecified'}</option>
                        ))}
                      </select>
                    </div>
                  </div>
                </form>

                <form onSubmit={handleSaveDetectorScores} className="rounded-lg border border-brand-200 bg-brand-50/40 p-4 dark:border-brand-900 dark:bg-brand-950/20 space-y-3">
                  <div className="flex items-center justify-between">
                    <h4 className="font-semibold text-slate-900 dark:text-white">
                      External AI Detector Predictions (% AI Written)
                    </h4>
                    <button type="submit" disabled={savingDet} className="btn-primary px-3 py-1 text-xs">
                      {savingDet ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                      Save Detector Scores
                    </button>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                    {DETECTOR_FIELDS.map((f) => (
                      <div key={f.key}>
                        <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">{f.label}</label>
                        <input
                          type="number"
                          step="0.1"
                          min={0}
                          max={100}
                          placeholder="0–100"
                          value={detForm[f.key] ?? ''}
                          onChange={(e) => setDetForm({ ...detForm, [f.key]: e.target.value })}
                          className="input-field font-mono text-xs"
                        />
                      </div>
                    ))}
                  </div>
                  <input
                    type="text"
                    placeholder="Optional detector notes..."
                    value={detForm.detector_notes ?? ''}
                    onChange={(e) => setDetForm({ ...detForm, detector_notes: e.target.value })}
                    className="input-field text-xs"
                  />
                </form>

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {(inspectDetail.dimensions || []).map((dim: any) => (
                    <div key={dim.id} className="rounded-lg border border-slate-200 p-3.5 dark:border-slate-800 space-y-2">
                      <div className="flex items-center justify-between border-b border-slate-100 pb-1.5 dark:border-slate-800">
                        <span className="font-semibold text-slate-900 dark:text-white">{dim.label}</span>
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                      </div>
                      <div className="grid grid-cols-2 gap-x-3 gap-y-1 font-mono text-[11px]">
                        {dim.columns.map((col: string) => (
                          <div key={col} className="flex items-center justify-between gap-2 border-b border-slate-50 py-0.5 dark:border-slate-900">
                            <span className="truncate text-slate-500" title={col}>{col.replace(/^(?:stylo|ling|ai|ke)_/, '')}</span>
                            <span className="font-semibold text-slate-900 dark:text-slate-100">
                              {inspectDetail.flat_features?.[col] !== '' && inspectDetail.flat_features?.[col] !== undefined
                                ? String(inspectDetail.flat_features[col])
                                : '—'}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
