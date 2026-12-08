import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  FileDown,
  FileSearch,
  FileText,
  FolderArchive,
  History,
  List,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Upload,
  X,
  XCircle,
} from 'lucide-react';
import { apiDownloadBlob, apiRequest } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import {
  FeatureDimensionDef,
  StylometricFeatureModal,
} from '../components/StylometricFeatureModal';
import type { ExtractedExcerptRow, Repository } from '../types';

const WORD_LENGTH_OPTIONS = [100, 250, 500, 1000];
const SECTION_OPTIONS = [
  'introduction',
  'background',
  'literature_review',
  'methodology',
  'results',
  'discussion',
  'conclusions',
  'recommendations',
  'body_chapter',
];

export const ExcerptReviewPage: React.FC = () => {
  const [viewMode, setViewMode] = useState<'by_document' | 'table'>('by_document');
  const [docGroups, setDocGroups] = useState<any[]>([]);
  const [docTotal, setDocTotal] = useState(0);
  const [docPage, setDocPage] = useState(1);
  const [docTotalPages, setDocTotalPages] = useState(1);
  const [expandedDocs, setExpandedDocs] = useState<Set<number>>(new Set());
  const [featureDims, setFeatureDims] = useState<FeatureDimensionDef[]>([]);
  const [featureModalItem, setFeatureModalItem] = useState<{
    excerpt: any;
    title?: string;
    institution?: string;
    submissionUrl?: string | null;
  } | null>(null);

  const [items, setItems] = useState<ExtractedExcerptRow[]>([]);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [total, setTotal] = useState(0);
  const [acceptedTotal, setAcceptedTotal] = useState(0);
  const [rejectedTotal, setRejectedTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const [search, setSearch] = useState('');
  const [repoFilter, setRepoFilter] = useState('');
  const [lengthFilter, setLengthFilter] = useState('');
  const [sectionFilter, setSectionFilter] = useState('');
  const [valFilter, setValFilter] = useState('');
  const [verFilter, setVerFilter] = useState('');
  const [labelFilter, setLabelFilter] = useState('');
  const [duplicatesOnly, setDuplicatesOnly] = useState(false);

  const [anonymizeExport, setAnonymizeExport] = useState(false);
  const [txtGroupBy, setTxtGroupBy] = useState<'word_count' | 'university' | 'publication_year' | 'default'>('word_count');
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [importingDetector, setImportingDetector] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [extractingExisting, setExtractingExisting] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Detail & review modal state
  const [active, setActive] = useState<ExtractedExcerptRow | null>(null);
  const [editText, setEditText] = useState('');
  const [editLabel, setEditLabel] = useState('candidate_human');
  const [reviewNotes, setReviewNotes] = useState('');
  const [savingReview, setSavingReview] = useState(false);
  const [computingFeatures, setComputingFeatures] = useState(false);

  // Re-extract controls
  const [reExtractLen, setReExtractLen] = useState(250);
  const [reExtractStrategy, setReExtractStrategy] = useState('middle_body');
  const [reExtractMethod, setReExtractMethod] = useState('exact_word_count');
  const [reExtractSeed, setReExtractSeed] = useState(42);
  const [reExtracting, setReExtracting] = useState(false);

  useEffect(() => {
    apiRequest<Repository[]>('/api/repositories').then(setRepos).catch(() => {});
    apiRequest<{ dimensions: FeatureDimensionDef[] }>('/api/excerpts/feature-catalog')
      .then((res) => setFeatureDims(res.dimensions || []))
      .catch(() => {});
  }, []);

  const loadDocumentGroups = async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({
        page: String(docPage),
        page_size: '20',
        validation_status: valFilter || 'accepted',
      });
      if (search.trim()) qs.set('search', search.trim());
      if (repoFilter) qs.set('repository_id', repoFilter);
      if (lengthFilter) qs.set('target_word_count', lengthFilter);
      const res = await apiRequest<any>(`/api/excerpts/by-document?${qs.toString()}`);
      setDocGroups(res.items || []);
      setDocTotal(res.total_documents || 0);
      setDocTotalPages(res.total_pages || 1);
      if (res.items && res.items.length > 0 && expandedDocs.size === 0) {
        setExpandedDocs(new Set(res.items.slice(0, 2).map((d: any) => d.document_file_id)));
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const openFeaturesModal = async (excerptId: number, fallbackTitle?: string, fallbackInst?: string, fallbackUrl?: string | null) => {
    try {
      const detail = await apiRequest<any>(`/api/excerpts/${excerptId}`);
      if (detail.feature_dimensions && detail.feature_dimensions.length > 0) {
        setFeatureDims(detail.feature_dimensions);
      }
      setFeatureModalItem({
        excerpt: detail,
        title: detail.document_title || fallbackTitle,
        institution: detail.institution || fallbackInst,
        submissionUrl: detail.submission_url || fallbackUrl,
      });
    } catch (err: any) {
      setError(err.message);
    }
  };

  const loadExcerpts = async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ page: String(page), page_size: '25' });
      if (search.trim()) qs.set('search', search.trim());
      if (repoFilter) qs.set('repository_id', repoFilter);
      if (lengthFilter) qs.set('target_word_count', lengthFilter);
      if (sectionFilter) qs.set('section_name', sectionFilter);
      if (valFilter) qs.set('validation_status', valFilter);
      if (verFilter) qs.set('verification_status', verFilter);
      if (labelFilter) qs.set('authorship_label', labelFilter);
      if (duplicatesOnly) qs.set('duplicates_only', 'true');

      const res = await apiRequest<any>(`/api/excerpts?${qs.toString()}`);
      setItems(res.items || []);
      setTotal(res.total || 0);
      setAcceptedTotal(res.accepted_total || 0);
      setRejectedTotal(res.rejected_total || 0);
      setTotalPages(res.total_pages || 1);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadExcerpts();
  }, [page, repoFilter, lengthFilter, sectionFilter, valFilter, verFilter, labelFilter, duplicatesOnly]);

  useEffect(() => {
    if (viewMode === 'by_document') {
      loadDocumentGroups();
    }
  }, [viewMode, docPage, repoFilter, lengthFilter, valFilter]);

  const openDetail = async (id: number) => {
    setError(null);
    try {
      const detail = await apiRequest<ExtractedExcerptRow>(`/api/excerpts/${id}`);
      setActive(detail);
      setEditText(detail.excerpt_text);
      setEditLabel(detail.authorship_label || 'candidate_human');
      setReviewNotes(detail.review_notes || '');
      setReExtractLen(detail.target_word_count || 250);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleReviewAction = async (
    excerptId: number,
    verificationStatus: 'approved' | 'rejected' | 'edited' | 'unreviewed',
    customText?: string
  ) => {
    setSavingReview(true);
    setError(null);
    try {
      const updated = await apiRequest<ExtractedExcerptRow>(`/api/excerpts/${excerptId}/review`, {
        method: 'PATCH',
        body: JSON.stringify({
          verification_status: verificationStatus,
          authorship_label: active ? editLabel : undefined,
          excerpt_text: customText,
          review_notes: reviewNotes || `Marked ${verificationStatus} via Excerpt Review Workspace`,
        }),
      });
      if (active && active.id === excerptId) {
        setActive(updated);
        setEditText(updated.excerpt_text);
      }
      await loadExcerpts();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingReview(false);
    }
  };

  const handleComputeFeatures = async () => {
    if (!active) return;
    setComputingFeatures(true);
    setError(null);
    try {
      const res = await apiRequest<{ features: Record<string, any> }>(`/api/excerpts/${active.id}/features`, {
        method: 'POST',
      });
      setActive({ ...active, linguistic_features: res.features, has_linguistic_features: true });
    } catch (err: any) {
      setError(err.message);
    } finally {
      setComputingFeatures(false);
    }
  };

  const handleReExtract = async () => {
    if (!active) return;
    setReExtracting(true);
    setError(null);
    try {
      const res = await apiRequest<any>(`/api/excerpts/${active.id}/re-extract`, {
        method: 'POST',
        body: JSON.stringify({
          target_word_count: reExtractLen,
          extraction_strategy: reExtractStrategy,
          extraction_method: reExtractMethod,
          random_seed: reExtractSeed,
        }),
      });
      setStatusBanner(`Re-extracted ${res.excerpts_created} new sample(s): ${(res.sample_ids || []).join(', ')}`);
      await loadExcerpts();
      await openDetail(active.id);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setReExtracting(false);
    }
  };

  const handleExtractFromExistingDocs = async () => {
    setExtractingExisting(true);
    setError(null);
    setStatusBanner(null);
    try {
      const res = await apiRequest<any>('/api/excerpts/extract-from-documents', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          extraction_config: {
            word_lengths: [100, 250, 500, 1000],
            excerpts_per_document: 1,
            extraction_strategy: 'middle_body',
            extraction_method: 'exact_word_count',
            random_seed: 42,
            cutoff_date: '2021-01-01',
          },
        }),
      });
      setStatusBanner(
        `Processed ${res.documents_processed} downloaded documents: extracted ${res.total_excerpts_accepted} accepted excerpts (${res.total_words_collected.toLocaleString()} words), ${res.total_excerpts_rejected} rejected.`
      );
      await loadExcerpts();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setExtractingExisting(false);
    }
  };

  const toggleSelectRow = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const allOnPageSelected = items.length > 0 && items.every((ex) => selectedIds.has(ex.id));
  const toggleSelectAllOnPage = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allOnPageSelected) {
        items.forEach((ex) => next.delete(ex.id));
      } else {
        items.forEach((ex) => next.add(ex.id));
      }
      return next;
    });
  };

  const handleCopyExcerpt = async (ex: ExtractedExcerptRow) => {
    try {
      await navigator.clipboard.writeText(ex.excerpt_text);
      setCopiedId(ex.id);
      setTimeout(() => setCopiedId((cur) => (cur === ex.id ? null : cur)), 1500);
    } catch {
      setError('Clipboard copy was blocked by the browser.');
    }
  };

  const handleDownloadSingleTxt = async (ex: ExtractedExcerptRow) => {
    setError(null);
    try {
      const qs = new URLSearchParams({ anonymize_filename: String(anonymizeExport) });
      await apiDownloadBlob(`/api/excerpts/${ex.id}/txt?${qs.toString()}`, `${ex.sample_id}.txt`);
    } catch (err: any) {
      setError(err.message || 'Failed to download TXT file.');
    }
  };

  const handleDownloadOriginalDoc = async (ex: ExtractedExcerptRow) => {
    setError(null);
    try {
      await apiDownloadBlob(`/api/documents/${ex.document_id}/download`, `document_${ex.document_id}.pdf`);
    } catch (err: any) {
      setError(err.message || 'Original document is not retained on disk.');
    }
  };

  const handleImportDetectorResults = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setImportingDetector(true);
    setError(null);
    setStatusBanner(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const token = localStorage.getItem('arh_access_token');
      const resp = await fetch('/api/excerpts/detector-results/import', {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        body: fd,
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(txt || `Import failed (HTTP ${resp.status})`);
      }
      const res = await resp.json();
      setStatusBanner(
        `Imported ${res.imported_count} external AI detector results (read ${res.rows_read} rows, ${res.skipped_unmatched} unmatched sample IDs).`
      );
      await loadExcerpts();
    } catch (err: any) {
      setError(err.message || 'Failed to import detector results.');
    } finally {
      setImportingDetector(false);
    }
  };

  const handleExport = async (
    fmt: 'csv' | 'jsonl' | 'parquet' | 'zip' | 'features_csv' | 'document_summary_csv' | 'research_csv' | 'detector_csv' | 'txt_zip' | 'research_bundle_zip'
  ) => {
    setExporting(true);
    setError(null);
    try {
      const extMap: Record<string, string> = {
        csv: 'csv',
        jsonl: 'jsonl',
        parquet: 'parquet',
        zip: 'zip',
        features_csv: 'csv',
        document_summary_csv: 'csv',
        research_csv: 'csv',
        detector_csv: 'csv',
        txt_zip: 'zip',
        research_bundle_zip: 'zip',
      };
      const namePrefixMap: Record<string, string> = {
        document_summary_csv: 'per_document_stylometrics_ai',
        features_csv: 'linguistic_features_matrix',
        research_csv: 'research_dataset_38col',
        detector_csv: 'detector_testing_dataset',
        txt_zip: `excerpts_txt_${txtGroupBy}`,
        research_bundle_zip: 'research_dataset_bundle',
        csv: 'academic_corpus_excerpts_stylometrics_ai',
        jsonl: 'academic_corpus_excerpts',
        parquet: 'academic_corpus_excerpts',
        zip: 'academic_corpus_bundle',
      };
      await apiDownloadBlob('/api/excerpts/export', `${namePrefixMap[fmt]}.${extMap[fmt]}`, {
        method: 'POST',
        body: JSON.stringify({
          format: fmt,
          excerpt_ids: selectedIds.size > 0 ? Array.from(selectedIds) : null,
          repository_id: repoFilter ? Number(repoFilter) : null,
          target_word_count: lengthFilter ? Number(lengthFilter) : null,
          section_name: sectionFilter || null,
          validation_status: valFilter || 'accepted',
          verification_status: verFilter || null,
          anonymize: anonymizeExport,
          anonymize_filenames: anonymizeExport,
          txt_group_by: txtGroupBy,
          include_linguistic_features: true,
        }),
      });
    } catch (err: any) {
      setError(err.message);
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Document Excerpts &amp; Stylometric Features
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            View every excerpt created from each pre-AI academic document (100 / 250 / 500 / 1,000 words), inspect all 124 stylometric &amp; linguistic features, export pure text for AI detector testing, and import detector outputs.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={extractingExisting}
            onClick={handleExtractFromExistingDocs}
            className="btn-secondary text-xs"
            title="Run 100/250/500/1000-word excerpt extraction across already downloaded documents"
          >
            {extractingExisting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {extractingExisting ? 'Extracting Excerpts...' : 'Extract From Downloaded Docs'}
          </button>
          <button
            type="button"
            disabled={exporting || total === 0}
            onClick={() => handleExport('research_bundle_zip')}
            className="btn-primary text-xs"
            title="Export Section 10 research_dataset/ ZIP tree (pure TXT files + 38-col CSVs + detector_testing_dataset.csv + manifest)"
          >
            {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderArchive className="h-4 w-4" />}
            {selectedIds.size > 0 ? `Research Bundle (${selectedIds.size})` : 'Research Dataset (TXT+CSV ZIP)'}
          </button>
          <button
            type="button"
            disabled={exporting || total === 0}
            onClick={() => handleExport('txt_zip')}
            className="btn-secondary text-xs"
            title="Export individual pure-prose UTF-8 .txt files in a ZIP grouped by word count, university, or year"
          >
            <FileText className="h-3.5 w-3.5" />
            TXT ZIP ({txtGroupBy})
          </button>
          <button type="button" disabled={exporting || total === 0} onClick={() => handleExport('research_csv')} className="btn-secondary text-xs">
            Research CSV (38 cols)
          </button>
          <button
            type="button"
            disabled={exporting || total === 0}
            onClick={() => handleExport('detector_csv')}
            className="btn-secondary text-xs"
            title="Export simplified 14-column detector_testing_dataset.csv with empty detector columns"
          >
            Detector Testing CSV
          </button>
          <label className="btn-secondary cursor-pointer text-xs" title="Import completed external AI detector results CSV/JSONL linked via sample_id">
            {importingDetector ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
            {importingDetector ? 'Importing...' : 'Import Detector Results'}
            <input type="file" accept=".csv,.jsonl,.json" onChange={handleImportDetectorResults} className="hidden" />
          </label>
          <button type="button" disabled={exporting || total === 0} onClick={() => handleExport('csv')} className="btn-secondary text-xs">
            Stylometrics CSV (124+ features)
          </button>
          <button type="button" disabled={exporting || total === 0} onClick={() => handleExport('document_summary_csv')} className="btn-secondary text-xs">
            Per-File AI CSV
          </button>
          <button type="button" disabled={exporting || total === 0} onClick={() => handleExport('jsonl')} className="btn-secondary text-xs">
            JSONL
          </button>
          <button type="button" disabled={exporting || total === 0} onClick={() => handleExport('parquet')} className="btn-secondary text-xs">
            Parquet
          </button>
        </div>
      </div>

      {/* View Mode & TXT Archive Options Bar */}
      <div className="card flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-md border border-slate-200 p-0.5 dark:border-slate-700">
            <button
              type="button"
              onClick={() => setViewMode('by_document')}
              className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                viewMode === 'by_document'
                  ? 'bg-brand-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
              }`}
            >
              <BookOpen className="h-3.5 w-3.5" />
              Grouped by Document ({docTotal})
            </button>
            <button
              type="button"
              onClick={() => setViewMode('table')}
              className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium ${
                viewMode === 'table'
                  ? 'bg-brand-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
              }`}
            >
              <List className="h-3.5 w-3.5" />
              All Excerpts Table ({total})
            </button>
          </div>
          <span className="font-semibold text-slate-700 dark:text-slate-300">
            {selectedIds.size > 0 ? `${selectedIds.size} excerpt(s) selected for export` : 'Exporting all filtered excerpts'}
          </span>
          {selectedIds.size > 0 && (
            <button type="button" onClick={() => setSelectedIds(new Set())} className="text-brand-600 hover:underline">
              Clear selection
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <label className="inline-flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
            <span>TXT ZIP Group By:</span>
            <select
              value={txtGroupBy}
              onChange={(e) => setTxtGroupBy(e.target.value as any)}
              className="input-field py-0.5 text-xs"
            >
              <option value="word_count">Word Count (100/250/500/1000)</option>
              <option value="university">University</option>
              <option value="publication_year">Publication Year</option>
              <option value="default">University / Year / Word Count</option>
            </select>
          </label>
          <label className="inline-flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={anonymizeExport}
              onChange={(e) => setAnonymizeExport(e.target.checked)}
              className="rounded border-slate-300 text-brand-600"
            />
            Anonymize TXT filenames (sample_id only)
          </label>
        </div>
      </div>

      {statusBanner && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200">
          {statusBanner}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Filter Bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setPage(1);
          setDocPage(1);
          loadExcerpts();
          if (viewMode === 'by_document') loadDocumentGroups();
        }}
        className="card p-4 space-y-3"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search excerpt text, title, sample_id..."
              className="input-field pl-10"
            />
          </div>
          <select value={repoFilter} onChange={(e) => { setRepoFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Repositories</option>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
          <select value={lengthFilter} onChange={(e) => { setLengthFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Word Lengths</option>
            {WORD_LENGTH_OPTIONS.map((L) => (
              <option key={L} value={L}>{L} words</option>
            ))}
          </select>
          <select value={sectionFilter} onChange={(e) => { setSectionFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Sections</option>
            {SECTION_OPTIONS.map((s) => (
              <option key={s} value={s}>{s.replace(/_/g, ' ')}</option>
            ))}
          </select>
          <div className="flex gap-2">
            <select value={valFilter} onChange={(e) => { setValFilter(e.target.value); setPage(1); }} className="input-field">
              <option value="">All Quality</option>
              <option value="accepted">Accepted</option>
              <option value="rejected">Rejected</option>
            </select>
            <button type="submit" className="btn-primary shrink-0 px-3">Filter</button>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-slate-500">
          <div className="flex flex-wrap items-center gap-4">
            <select value={verFilter} onChange={(e) => { setVerFilter(e.target.value); setPage(1); }} className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900">
              <option value="">All Review States</option>
              <option value="unreviewed">Unreviewed</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="edited">Edited</option>
            </select>
            <select value={labelFilter} onChange={(e) => { setLabelFilter(e.target.value); setPage(1); }} className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900">
              <option value="">All Authorship Labels</option>
              <option value="candidate_human">candidate_human</option>
              <option value="verified_human">verified_human</option>
              <option value="uncertain">uncertain</option>
              <option value="excluded">excluded</option>
            </select>
            <label className="inline-flex items-center gap-1.5">
              <input type="checkbox" checked={duplicatesOnly} onChange={(e) => { setDuplicatesOnly(e.target.checked); setPage(1); }} className="rounded border-slate-300 text-brand-600" />
              Duplicates only
            </label>
            <label className="inline-flex items-center gap-1.5 font-medium text-slate-700 dark:text-slate-300">
              <input type="checkbox" checked={anonymizeExport} onChange={(e) => setAnonymizeExport(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Anonymize authors & PII on export
            </label>
          </div>
          <div className="flex items-center gap-3 font-mono">
            <span>{total.toLocaleString()} total ({acceptedTotal.toLocaleString()} accepted · {rejectedTotal.toLocaleString()} rejected)</span>
            <button type="button" onClick={loadExcerpts} className="text-brand-600 hover:underline">
              <RefreshCw className={`inline h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>
      </form>

      {/* Grouped by Document View (Default — shows all excerpts created per source document) */}
      {viewMode === 'by_document' ? (
        <div className="space-y-3">
          {loading ? (
            <div className="card flex items-center justify-center gap-2 py-12 text-xs text-slate-500">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading documents and their extracted excerpts...
            </div>
          ) : docGroups.length === 0 ? (
            <div className="card px-6 py-12 text-center text-xs text-slate-400">
              No extracted excerpts found yet. Launch a harvest or click &quot;Extract From Downloaded Docs&quot; above.
            </div>
          ) : (
            docGroups.map((doc: any) => {
              const isOpen = expandedDocs.has(doc.document_file_id);
              const sum = doc.doc_stylo_summary || {};
              return (
                <div key={doc.document_file_id} className="card overflow-hidden">
                  <div
                    onClick={() =>
                      setExpandedDocs((prev) => {
                        const next = new Set(prev);
                        if (next.has(doc.document_file_id)) next.delete(doc.document_file_id);
                        else next.add(doc.document_file_id);
                        return next;
                      })
                    }
                    className="flex cursor-pointer flex-wrap items-center justify-between gap-3 bg-slate-50/80 px-4 py-3 hover:bg-slate-100/80 dark:bg-slate-900/70 dark:hover:bg-slate-800/70"
                  >
                    <div className="flex min-w-0 flex-1 items-start gap-2.5">
                      {isOpen ? (
                        <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                      ) : (
                        <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                      )}
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-[11px] font-semibold text-brand-600 dark:text-brand-400">
                            {doc.document_code}
                          </span>
                          <span className="text-xs font-semibold text-slate-900 dark:text-white">
                            {doc.title}
                          </span>
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                          <span>{doc.institution || 'Repository Document'}</span>
                          {doc.publication_date && <span>· {doc.publication_date}</span>}
                          <span>· {doc.excerpt_count} excerpts:</span>
                          <span className="inline-flex gap-1">
                            {(doc.word_lengths || []).map((wl: number) => (
                              <span
                                key={wl}
                                className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] font-semibold text-brand-700 ring-1 ring-slate-200 dark:bg-slate-800 dark:text-brand-300 dark:ring-slate-700"
                              >
                                {wl}w
                              </span>
                            ))}
                          </span>
                        </div>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-3 font-mono text-[10px] text-slate-600 dark:text-slate-300">
                      <span>MTLD: <b>{sum.mtld ?? '—'}</b></span>
                      <span>Burst CV: <b>{sum.burstiness_cv ?? '—'}</b></span>
                      <span>Formality: <b>{sum.heylighen_formality_f ?? '—'}</b></span>
                      <span>Passive: <b>{sum.passive_voice_pct != null ? `${sum.passive_voice_pct}%` : '—'}</b></span>
                      <span>Entropy: <b>{sum.shannon_token_entropy ?? '—'}</b></span>
                    </div>
                  </div>
                  {isOpen && (
                    <div className="divide-y divide-slate-200 dark:divide-slate-800">
                      {(doc.excerpts || []).map((ex: any) => (
                        <div key={ex.id} className="p-4 space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2 text-xs">
                              <input
                                type="checkbox"
                                checked={selectedIds.has(ex.id)}
                                onChange={() => toggleSelectRow(ex.id)}
                                className="rounded border-slate-300 text-brand-600"
                              />
                              <span className="rounded bg-brand-50 px-2 py-0.5 font-mono text-[11px] font-bold text-brand-700 dark:bg-brand-950/60 dark:text-brand-300">
                                {ex.target_word_count}w ({ex.actual_word_count})
                              </span>
                              <span className="font-mono text-[11px] text-slate-500">{ex.sample_id}</span>
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] capitalize text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                {(ex.section_name || 'body').replace(/_/g, ' ')}
                              </span>
                              {ex.start_page != null && (
                                <span className="font-mono text-[10px] text-slate-400">
                                  p.{ex.start_page}–{ex.end_page ?? ex.start_page}
                                </span>
                              )}
                              <span className="font-mono text-[10px] text-slate-500">
                                MTLD {ex.stylo_mtld ?? '—'} · Burst {ex.ling_burstiness_cv ?? '—'} · Formality {ex.stylo_heylighen_formality_f ?? '—'}
                              </span>
                            </div>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => openFeaturesModal(ex.id, doc.title, doc.institution, doc.submission_url)}
                                className="btn-primary px-2.5 py-1 text-[11px]"
                              >
                                <Sparkles className="h-3 w-3" />
                                Inspect All 124 Features
                              </button>
                              <button
                                type="button"
                                onClick={() => handleCopyExcerpt(ex)}
                                className="btn-secondary px-2 py-1 text-[11px]"
                              >
                                {copiedId === ex.id ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                                {copiedId === ex.id ? 'Copied' : 'Copy'}
                              </button>
                              <button
                                type="button"
                                onClick={() => handleDownloadSingleTxt(ex)}
                                className="btn-secondary px-2 py-1 text-[11px]"
                              >
                                <FileDown className="h-3 w-3" />
                                .txt
                              </button>
                              <button
                                type="button"
                                onClick={() => openDetail(ex.id)}
                                className="btn-secondary px-2 py-1 text-[11px]"
                                title="Re-extract or inspect revision history"
                              >
                                <FileSearch className="h-3 w-3" />
                              </button>
                            </div>
                          </div>
                          <p className="line-clamp-3 text-xs leading-relaxed text-slate-700 dark:text-slate-300">
                            {ex.excerpt_text}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          )}
          <div className="card flex items-center justify-between px-4 py-3 text-xs">
            <span className="text-slate-500">
              Document Page {docPage} of {docTotalPages} ({docTotal} source documents)
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={docPage <= 1}
                onClick={() => setDocPage((p) => Math.max(1, p - 1))}
                className="btn-secondary py-1 text-xs"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={docPage >= docTotalPages}
                onClick={() => setDocPage((p) => Math.min(docTotalPages, p + 1))}
                className="btn-secondary py-1 text-xs"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      ) : (
      /* Excerpts Table */
      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
            <thead className="bg-slate-50 text-left font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
              <tr>
                <th className="w-10 px-3 py-3">
                  <input
                    type="checkbox"
                    checked={allOnPageSelected}
                    onChange={toggleSelectAllOnPage}
                    aria-label="Select all excerpts on page"
                    className="rounded border-slate-300 text-brand-600"
                  />
                </th>
                <th className="px-4 py-3">Sample / Source Document</th>
                <th className="px-4 py-3">Excerpt Preview</th>
                <th className="px-4 py-3">Section & Pages</th>
                <th className="px-4 py-3">Words</th>
                <th className="px-4 py-3">Quality & Pred</th>
                <th className="px-4 py-3">Corpus Provenance</th>
                <th className="px-4 py-3">Stylometrics</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {items.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-12 text-center text-slate-400">
                    No extracted excerpts found yet. Launch a Mode A/C extraction job, upload local documents in Local Processing, or click "Extract From Downloaded Docs" above.
                  </td>
                </tr>
              ) : (
                items.map((ex) => (
                  <tr key={ex.id} className={`hover:bg-slate-50 dark:hover:bg-slate-800/40 ${selectedIds.has(ex.id) ? 'bg-brand-50/40 dark:bg-brand-950/20' : ''}`}>
                    <td className="px-3 py-3">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(ex.id)}
                        onChange={() => toggleSelectRow(ex.id)}
                        aria-label={`Select ${ex.sample_id}`}
                        className="rounded border-slate-300 text-brand-600"
                      />
                    </td>
                    <td className="max-w-[200px] px-4 py-3">
                      <div className="font-mono text-[11px] font-semibold text-brand-600 dark:text-brand-400">{ex.sample_id}</div>
                      <div className="line-clamp-2 font-medium text-slate-900 dark:text-slate-100" title={ex.document_title}>
                        {ex.document_title}
                      </div>
                      <div className="text-[10px] text-slate-400">{ex.institution} · {ex.publication_date || 'Undated'}</div>
                    </td>
                    <td className="max-w-sm px-4 py-3 text-slate-700 dark:text-slate-300">
                      <p className="line-clamp-3 leading-relaxed">{ex.excerpt_text}</p>
                      {(ex.contamination_flags || []).length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1">
                          {ex.contamination_flags.map((f) => (
                            <span key={f} className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                              {f}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <div className="font-medium capitalize text-slate-800 dark:text-slate-200">
                        {ex.section_name.replace(/_/g, ' ')}
                      </div>
                      <div className="font-mono text-[10px] text-slate-400">
                        p. {ex.start_page || '?'}–{ex.end_page || '?'} · {ex.extraction_strategy}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono">
                      <span className="font-semibold text-slate-900 dark:text-white">{ex.actual_word_count}</span>
                      <span className="text-slate-400"> / {ex.target_word_count}</span>
                      <div className="text-[10px] text-slate-400">
                        {ex.extraction_method === 'exact_word_count' ? 'exact' : 'sentence'}
                        {ex.is_nested ? ' · nested' : ''}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono">
                      <div className={ex.quality_score >= 0.75 ? 'text-emerald-600 font-semibold' : ex.quality_score >= 0.55 ? 'text-amber-600' : 'text-red-600 font-semibold'}>
                        Q: {(ex.quality_score * 100).toFixed(0)}% ({ex.language.toUpperCase()})
                      </div>
                      {ex.ai_predictability_pct !== undefined && ex.ai_predictability_pct !== null ? (
                        <div
                          className={`text-[10px] font-semibold ${
                            ex.ai_predictability_pct >= 72
                              ? 'text-red-600 dark:text-red-400'
                              : ex.ai_predictability_pct >= 55
                              ? 'text-amber-600 dark:text-amber-400'
                              : 'text-sky-700 dark:text-sky-400'
                          }`}
                          title={`Statistical AI Predictability (${ex.ai_predictability_band || ''})`}
                        >
                          AI Pred: {ex.ai_predictability_pct.toFixed(1)}%
                        </div>
                      ) : (
                        <div className="text-[10px] text-slate-400">AI Pred: pending</div>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <StatusBadge status={ex.authorship_label} />
                      {ex.dataset_split && (
                        <div className="mt-1 font-mono text-[10px] uppercase text-slate-400">split: {ex.dataset_split}</div>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-[10px] text-slate-600 dark:text-slate-300">
                      <div>MTLD: {(ex as any).stylo_mtld ?? '—'} · F: {(ex as any).stylo_heylighen_formality_f ?? '—'}</div>
                      <div>Burst: {(ex as any).ling_burstiness_cv ?? '—'} · H: {(ex as any).ai_shannon_token_entropy ?? '—'}</div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => openFeaturesModal(ex.id, ex.document_title, ex.institution, ex.submission_url)}
                          className="rounded bg-brand-50 px-2 py-1 text-[11px] font-semibold text-brand-700 hover:bg-brand-100 dark:bg-brand-950/60 dark:text-brand-300"
                          title="Inspect all 124 stylometric & linguistic features"
                        >
                          <Sparkles className="inline h-3 w-3 mr-1" />
                          124 Features
                        </button>
                        <button
                          type="button"
                          onClick={() => handleCopyExcerpt(ex)}
                          className="rounded p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                          title="Copy verbatim excerpt text"
                        >
                          {copiedId === ex.id ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDownloadSingleTxt(ex)}
                          className="rounded p-1.5 text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-950"
                          title="Download pure-prose UTF-8 .txt file"
                        >
                          <FileDown className="h-4 w-4" />
                        </button>
                        {ex.submission_url && ex.submission_url.startsWith('http') && (
                          <a
                            href={ex.submission_url}
                            target="_blank"
                            rel="noreferrer"
                            className="rounded p-1.5 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
                            title="Open original repository submission"
                          >
                            <ExternalLink className="h-4 w-4" />
                          </a>
                        )}
                        {ex.has_original_file && (
                          <button
                            type="button"
                            onClick={() => handleDownloadOriginalDoc(ex)}
                            className="rounded p-1.5 text-teal-600 hover:bg-teal-50 dark:text-teal-400 dark:hover:bg-teal-950"
                            title="Download retained original document"
                          >
                            <Download className="h-4 w-4" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => openDetail(ex.id)}
                          className="rounded p-1.5 text-brand-600 hover:bg-brand-50 dark:text-brand-400 dark:hover:bg-brand-950"
                          title="Re-extract or inspect revision history"
                        >
                          <FileSearch className="h-4 w-4" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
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

      {/* 124-Feature Stylometric Inspector Modal */}
      {featureModalItem && (
        <StylometricFeatureModal
          excerpt={featureModalItem.excerpt}
          dimensions={featureDims}
          title={featureModalItem.title}
          institution={featureModalItem.institution}
          submissionUrl={featureModalItem.submissionUrl}
          onClose={() => setFeatureModalItem(null)}
        />
      )}

      {/* Rich Excerpt Review & Stylometrics Modal */}
      {active && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="card flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div className="min-w-0 pr-4">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-semibold text-brand-600">{active.sample_id}</span>
                  <StatusBadge status={active.validation_status} />
                  <StatusBadge status={active.verification_status} />
                  <StatusBadge status={active.authorship_label} />
                </div>
                <h3 className="mt-1 truncate text-base font-semibold text-slate-900 dark:text-white">
                  {active.document_title}
                </h3>
              </div>
              <button type="button" onClick={() => setActive(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto p-6 text-xs">
              {/* Document Provenance & Coordinates */}
              <div className="grid grid-cols-1 gap-4 rounded-lg border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950 sm:grid-cols-3">
                <div className="space-y-1">
                  <div><span className="font-semibold">Institution:</span> {active.institution}</div>
                  <div><span className="font-semibold">Author(s):</span> {active.author || '—'}</div>
                  <div><span className="font-semibold">Discipline:</span> {active.academic_discipline || '—'}</div>
                  <div><span className="font-semibold">Pub Date:</span> {active.publication_date || 'Unknown'} ({active.date_precision})</div>
                </div>
                <div className="space-y-1 font-mono">
                  <div><span className="font-sans font-semibold">Section:</span> {active.section_name}</div>
                  <div><span className="font-sans font-semibold">Pages:</span> {active.start_page}–{active.end_page}</div>
                  <div><span className="font-sans font-semibold">Word Offset:</span> {active.start_word_offset}–{active.end_word_offset}</div>
                  <div><span className="font-sans font-semibold">Words:</span> {active.actual_word_count} / {active.target_word_count} ({active.extraction_method})</div>
                </div>
                <div className="space-y-1">
                  <div><span className="font-semibold">Quality:</span> {(active.quality_score * 100).toFixed(1)}% · {active.language.toUpperCase()} ({(active.language_confidence * 100).toFixed(0)}%)</div>
                  <div><span className="font-semibold">Provenance:</span> {active.label_provenance}</div>
                  <div><span className="font-semibold">Strategy/Seed:</span> {active.extraction_strategy} (seed={active.extraction_seed})</div>
                  {active.submission_url && active.submission_url.startsWith('http') && (
                    <a href={active.submission_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-brand-600 hover:underline">
                      Source Repository Link <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
              </div>

              {/* Rejection & Contamination Warnings */}
              {((active.rejection_reasons || []).length > 0 || (active.contamination_flags || []).length > 0) && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900 dark:border-amber-900 dark:bg-amber-950/60 dark:text-amber-200">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle className="h-4 w-4" />
                    Quality & Contamination Findings
                  </div>
                  <div className="mt-1 font-mono text-[11px]">
                    Rejections: {(active.rejection_reasons || []).join(', ') || 'None'} | Flags: {(active.contamination_flags || []).join(', ') || 'None'}
                  </div>
                </div>
              )}

              {/* Editable Excerpt Text (Original Preserved Immutably) */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="font-semibold text-slate-900 dark:text-white">
                    Extracted Academic Prose (verbatim original preserved automatically on edit)
                  </label>
                  <button
                    type="button"
                    onClick={() => setEditText(active.original_excerpt_text)}
                    className="text-brand-600 hover:underline"
                  >
                    Restore Immutable Original
                  </button>
                </div>
                <textarea
                  rows={8}
                  value={editText}
                  onChange={(e) => setEditText(e.target.value)}
                  className="input-field font-serif text-sm leading-relaxed"
                />
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div>
                    <label className="mb-1 block font-medium">Authorship Label</label>
                    <select value={editLabel} onChange={(e) => setEditLabel(e.target.value)} className="input-field">
                      <option value="candidate_human">candidate_human (historical rule)</option>
                      <option value="verified_human">verified_human (manually verified)</option>
                      <option value="uncertain">uncertain</option>
                      <option value="excluded">excluded</option>
                    </select>
                  </div>
                  <div className="sm:col-span-2">
                    <label className="mb-1 block font-medium">Reviewer Notes (audit trail)</label>
                    <input
                      type="text"
                      value={reviewNotes}
                      onChange={(e) => setReviewNotes(e.target.value)}
                      placeholder="Document manual review rationale..."
                      className="input-field"
                    />
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    disabled={savingReview}
                    onClick={() => handleReviewAction(active.id, 'approved', editText)}
                    className="btn-primary text-xs"
                  >
                    <CheckCircle2 className="h-4 w-4" />
                    Approve Sample
                  </button>
                  <button
                    type="button"
                    disabled={savingReview}
                    onClick={() => handleReviewAction(active.id, 'edited', editText)}
                    className="btn-secondary text-xs"
                  >
                    <Save className="h-4 w-4" />
                    Save Manual Edit
                  </button>
                  <button
                    type="button"
                    disabled={savingReview}
                    onClick={() => handleReviewAction(active.id, 'rejected')}
                    className="btn-danger text-xs"
                  >
                    <XCircle className="h-4 w-4" />
                    Reject Sample
                  </button>
                  <button
                    type="button"
                    disabled={computingFeatures}
                    onClick={handleComputeFeatures}
                    className="btn-secondary text-xs"
                  >
                    {computingFeatures ? <Loader2 className="h-4 w-4 animate-spin" /> : <Activity className="h-4 w-4" />}
                    Recompute Stylometrics & AI Score
                  </button>
                </div>
              </div>

              {/* Re-extract From Retained Document */}
              <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800 space-y-2">
                <div className="font-semibold text-slate-900 dark:text-white">Re-Extract Sample from Source Document</div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                  <input type="number" value={reExtractLen} onChange={(e) => setReExtractLen(Number(e.target.value))} min={20} max={5000} className="input-field font-mono" placeholder="Words" />
                  <select value={reExtractStrategy} onChange={(e) => setReExtractStrategy(e.target.value)} className="input-field">
                    <option value="middle_body">Middle Body</option>
                    <option value="random">Random Seeded</option>
                    <option value="stratified">Stratified</option>
                  </select>
                  <select value={reExtractMethod} onChange={(e) => setReExtractMethod(e.target.value)} className="input-field">
                    <option value="exact_word_count">Exact Words</option>
                    <option value="sentence_preserving">Sentence-Preserving</option>
                  </select>
                  <input type="number" value={reExtractSeed} onChange={(e) => setReExtractSeed(Number(e.target.value))} className="input-field font-mono" placeholder="Seed" />
                  <button type="button" disabled={reExtracting} onClick={handleReExtract} className="btn-secondary text-xs">
                    {reExtracting ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
                    Re-Extract
                  </button>
                </div>
              </div>

              {/* Quality Metrics & Linguistic Features */}
              {active.quality_metrics && (
                <div>
                  <h4 className="mb-1.5 font-semibold uppercase text-slate-500">12-Metric Quality Assessment</h4>
                  <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-200 p-3 font-mono text-[11px] dark:border-slate-800 sm:grid-cols-4">
                    {Object.entries(active.quality_metrics).map(([k, v]) => (
                      <div key={k}>
                        <span className="text-slate-400">{k}:</span>{' '}
                        <span className="font-semibold text-slate-800 dark:text-slate-200">{String(v)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {active.linguistic_features && (
                <div className="space-y-3">
                  {active.linguistic_features.ai_predictability && (
                    <div>
                      <h4 className="mb-1.5 font-semibold uppercase text-slate-500">
                        Statistical AI Predictability Profile ({active.linguistic_features.ai_predictability.scoring_method})
                      </h4>
                      <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] dark:border-slate-800 dark:bg-slate-950 sm:grid-cols-4">
                        <div>
                          <span className="text-slate-400">AI Score:</span>{' '}
                          <span className="font-bold text-brand-600 dark:text-brand-400">
                            {active.linguistic_features.ai_predictability.ai_predictability_pct}%
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">Band:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.ai_predictability_band}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">Perplexity Proxy:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.local_perplexity_proxy}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">LZ Predictability:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.lz_predictability_index}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">Token Entropy:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.shannon_token_entropy}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">Sent Uniformity:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.sentence_uniformity_score}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">N-gram Rep Rate:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.ngram_repetition_rate}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400">LLM Markers/1k:</span>{' '}
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {active.linguistic_features.ai_predictability.discourse_marker_per_1k}
                          </span>
                        </div>
                      </div>
                    </div>
                  )}
                  <div>
                    <h4 className="mb-1.5 font-semibold uppercase text-slate-500">Full Stylometric, Linguistic & AI Feature JSON</h4>
                    <pre className="max-h-60 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                      {JSON.stringify(active.linguistic_features, null, 2)}
                    </pre>
                  </div>
                </div>
              )}

              {/* Imported External AI Detector Results (Section 12) */}
              {(active.detector_results || []).length > 0 && (
                <div>
                  <h4 className="mb-1.5 font-semibold uppercase text-slate-500">
                    Imported External AI Detector Results ({active.detector_results!.length})
                  </h4>
                  <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                    <table className="min-w-full divide-y divide-slate-200 font-mono text-[11px] dark:divide-slate-800">
                      <thead className="bg-slate-50 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-1.5 text-left">Detector</th>
                          <th className="px-3 py-1.5 text-left">Version</th>
                          <th className="px-3 py-1.5 text-left">AI Score</th>
                          <th className="px-3 py-1.5 text-left">Predicted Label</th>
                          <th className="px-3 py-1.5 text-left">Threshold</th>
                          <th className="px-3 py-1.5 text-left">Date</th>
                          <th className="px-3 py-1.5 text-left">Notes</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                        {active.detector_results!.map((dr) => (
                          <tr key={dr.id}>
                            <td className="px-3 py-1.5 font-semibold">{dr.detector_name}</td>
                            <td className="px-3 py-1.5">{dr.detector_version || '—'}</td>
                            <td className="px-3 py-1.5">{dr.ai_score !== null && dr.ai_score !== undefined ? dr.ai_score : '—'}</td>
                            <td className="px-3 py-1.5">{dr.predicted_label || '—'}</td>
                            <td className="px-3 py-1.5">{dr.classification_threshold ?? '—'}</td>
                            <td className="px-3 py-1.5">{dr.detection_date || '—'}</td>
                            <td className="px-3 py-1.5">{dr.notes || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Revision Audit History */}
              {(active.revisions || []).length > 0 && (
                <div>
                  <h4 className="mb-1.5 flex items-center gap-1.5 font-semibold uppercase text-slate-500">
                    <History className="h-3.5 w-3.5" />
                    Modification & Review History
                  </h4>
                  <div className="space-y-1.5">
                    {active.revisions!.map((rev) => (
                      <div key={rev.id} className="rounded border border-slate-200 p-2.5 dark:border-slate-800">
                        <div className="flex justify-between font-mono text-[11px]">
                          <span className="font-semibold uppercase text-brand-600">{rev.action}</span>
                          <span className="text-slate-400">{new Date(rev.created_at).toLocaleString()}</span>
                        </div>
                        <div className="mt-0.5 text-slate-600 dark:text-slate-300">
                          {rev.previous_status} → {rev.new_status}{rev.notes ? ` · ${rev.notes}` : ''}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
