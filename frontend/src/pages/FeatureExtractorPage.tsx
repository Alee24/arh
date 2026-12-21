import React, { useEffect, useRef, useState } from 'react';
import {
  BarChart3,
  BookOpen,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  FlaskConical,
  Loader2,
  Play,
  RefreshCw,
  Save,
  Search,
  SlidersHorizontal,
  Upload,
  X,
} from 'lucide-react';
import { apiRequest, getToken, triggerBrowserDownload } from '../lib/api';
import type { Repository } from '../types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

const DETECTOR_FIELDS = [
  { key: 'drillbit_ai_pct', label: 'Drillbit (%)' },
  { key: 'turnitin_ai_pct', label: 'Turnitin (%)' },
  { key: 'gptzero_ai_pct', label: 'GPTZero / ChatGPT Zero (%)' },
  { key: 'quillbot_ai_pct', label: 'QuillBot (%)' },
  { key: 'copyleaks_ai_pct', label: 'Copyleaks (%)' },
] as const;

export const FeatureExtractorPage: React.FC = () => {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [report, setReport] = useState<any | null>(null);
  const [docs, setDocs] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);

  // Scope filters
  const [search, setSearch] = useState('');
  const [repoFilter, setRepoFilter] = useState('');
  const [campaignFilter, setCampaignFilter] = useState('');
  const [includedOnly, setIncludedOnly] = useState(false);
  const [forceReextract, setForceReextract] = useState(false);

  // Active tab
  const [activeTab, setActiveTab] = useState<'documents' | 'report' | 'detectors'>('documents');

  // Extraction job polling
  const [jobProgress, setJobProgress] = useState<any | null>(null);
  const [startingExtract, setStartingExtract] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [importingCsv, setImportingCsv] = useState(false);
  const [loading, setLoading] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Inspector & inline detector editor modal
  const [inspectDetail, setInspectDetail] = useState<any | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detForm, setDetForm] = useState<Record<string, string>>({});
  const [savingDet, setSavingDet] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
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
    }
    return qs.toString();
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

  const pollJobStatus = async (jid?: string) => {
    try {
      const qs = jid ? `?job_id=${encodeURIComponent(jid)}` : '';
      const st = await apiRequest<any>(`/api/features/extract/status${qs}`);
      if (st && st.status && st.status !== 'idle') {
        setJobProgress(st);
        if (st.status === 'running') {
          if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
          pollTimerRef.current = window.setTimeout(() => pollJobStatus(st.job_id), 2000);
        } else if (st.status === 'completed') {
          setStatusBanner(
            `Feature extraction completed in ${st.elapsed_seconds}s: ${st.extracted} newly extracted, ${st.skipped_cached} cached, ${st.failed} failed out of ${st.total} downloaded documents.`
          );
          await loadData();
        }
      }
    } catch {
      // Ignore transient poll errors
    }
  };

  useEffect(() => {
    loadMetadataSources();
    pollJobStatus();
    return () => {
      if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
    };
  }, []);

  useEffect(() => {
    loadData();
  }, [page, pageSize, repoFilter, campaignFilter, includedOnly]);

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
      setStatusBanner(
        `Started v4.0 thesis feature extraction across ${res.total_matching.toLocaleString()} downloaded document(s) in the background.`
      );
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

  const handleDownloadCsv = async () => {
    setError(null);
    setExportingCsv(true);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          campaign_id: campaignFilter ? Number(campaignFilter) : null,
          included_only: includedOnly,
          extracted_only: false,
        }),
      });
      triggerBrowserDownload(link.download_url, link.filename);
      setStatusBanner(
        `Streaming Thesis Features + 5 AI Detectors CSV (${link.row_count.toLocaleString()} documents x ${link.column_count} columns: file_name, university, date_published, 134 thesis features + Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks).`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setExportingCsv(false);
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
        `Imported AI detector predictions from "${file.name}": ${data.matched_updated} document(s) updated (${data.rows_read} rows read, ${data.unmatched_rows} unmatched). False-Positive Rates & Cohen's d drivers updated.`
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
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoadingDetail(false);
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
      setStatusBanner(`Saved AI detector scores for ${inspectDetail.file_name}.`);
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

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Thesis Feature Extractor &amp; AI Detector Dataset
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Extract all 134 Chapter 1–3 stylometric, linguistic, burstiness, syntactic, readability, entropy/perplexity, and Kenyan/L2 academic writing features for every downloaded document — and export the master CSV with columns for Drillbit, Turnitin, GPTZero (ChatGPT Zero), QuillBot, and Copyleaks.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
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
              : 'Extract Features for All Downloaded Docs'}
          </button>
          <button
            type="button"
            disabled={exportingCsv}
            onClick={handleDownloadCsv}
            className="btn-primary bg-emerald-600 hover:bg-emerald-700 text-xs"
            title="Download CSV with file_name, university, date_published, 134 thesis features + Drillbit, Turnitin, GPTZero, QuillBot & Copyleaks columns"
          >
            {exportingCsv ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileSpreadsheet className="h-4 w-4" />}
            Download Features + AI Detectors CSV
          </button>
          <button
            type="button"
            onClick={handleDownloadCodebook}
            className="btn-secondary text-xs"
            title="Download Chapter 3 Operationalization Codebook CSV mapping every feature to its dimension and hypothesis"
          >
            <BookOpen className="h-4 w-4" />
            Codebook CSV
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
            title="Upload your completed CSV after running Drillbit, Turnitin, GPTZero, QuillBot & Copyleaks to compute False-Positive Rates and Cohen's d drivers"
          >
            {importingCsv ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            Import Filled Detector CSV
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

      {/* Live Extraction Progress Banner */}
      {jobProgress && jobProgress.status === 'running' && (
        <div className="card border-brand-200 bg-brand-50/50 p-4 dark:border-brand-900 dark:bg-brand-950/30 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 font-semibold text-brand-900 dark:text-brand-200">
              <Loader2 className="h-4 w-4 animate-spin text-brand-600" />
              Extracting v4.0 Thesis Features: {jobProgress.processed} / {jobProgress.total} ({pctProgress}%)
            </div>
            <div className="font-mono text-[11px] text-slate-600 dark:text-slate-300">
              Extracted: {jobProgress.extracted} · Cached: {jobProgress.skipped_cached} · Failed: {jobProgress.failed} · {jobProgress.elapsed_seconds}s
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
          <div className="text-[11px] text-slate-500">Matching current scope</div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Features Extracted (v4.0)</div>
          <div className="mt-1 font-mono text-2xl font-bold text-emerald-600 dark:text-emerald-400">
            {(report?.current_v4_documents ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {(report?.pending_extraction ?? 0).toLocaleString()} pending · {(report?.failed_extraction ?? 0)} failed
          </div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Thesis Feature Schema</div>
          <div className="mt-1 font-mono text-2xl font-bold text-brand-600 dark:text-brand-400">
            {report?.total_feature_columns ?? 134}
          </div>
          <div className="text-[11px] text-slate-500">Across 10 analytical dimensions</div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Master CSV Columns</div>
          <div className="mt-1 font-mono text-2xl font-bold text-slate-900 dark:text-white">
            {report?.total_csv_columns ?? 168}
          </div>
          <div className="text-[11px] text-slate-500">Metadata + Features + 5 Detectors</div>
        </div>
        <div className="card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Detector Scores Loaded</div>
          <div className="mt-1 font-mono text-2xl font-bold text-amber-600 dark:text-amber-400">
            {(report?.documents_with_detector_scores ?? 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">Drillbit · Turnitin · GPTZero · QuillBot · Copyleaks</div>
        </div>
      </div>

      {/* Scope Filters */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setPage(1);
          loadData();
        }}
        className="card p-4 space-y-3"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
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
          <div className="flex gap-2">
            <button type="submit" className="btn-primary flex-1 text-xs">Filter</button>
            <button type="button" onClick={loadData} className="btn-secondary px-2.5 text-xs" title="Refresh">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600 dark:text-slate-400">
          <div className="flex flex-wrap items-center gap-4">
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
              Verified Pre-2021 INCLUDED Corpus Only
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={forceReextract}
                onChange={(e) => setForceReextract(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Force re-extract already-extracted docs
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
          ['documents', 'Downloaded Documents & Extracted Features', FlaskConical],
          ['report', 'Chapter 4 Corpus Feature Report (10 Dimensions)', BarChart3],
          ['detectors', 'AI Detector False-Positive Analysis (5 Detectors)', SlidersHorizontal],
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

      {/* TAB 1: Downloaded Documents Table */}
      {activeTab === 'documents' && (
        <div className="card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead className="bg-slate-50 text-left font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="px-4 py-3">File Name &amp; Title</th>
                  <th className="px-3 py-3">University &amp; Date</th>
                  <th className="px-3 py-3">Text Length</th>
                  <th className="px-3 py-3">Burstiness (CV / Fano)</th>
                  <th className="px-3 py-3">Lexical &amp; Formality</th>
                  <th className="px-3 py-3">Perplexity &amp; KE/L2</th>
                  <th className="px-3 py-3">5 AI Detectors (%)</th>
                  <th className="px-3 py-3 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {docs.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-6 py-10 text-center text-slate-400">
                      No downloaded documents match the current filters.
                    </td>
                  </tr>
                ) : (
                  docs.map((d) => {
                    const sf = d.summary_features || {};
                    const ds = d.detector_scores || {};
                    const hasFeats = Boolean(d.has_current_features);
                    return (
                      <tr key={d.document_file_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                        <td className="max-w-xs px-4 py-3">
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
                          <div className="font-mono text-[11px] text-slate-500">Pub: {d.date_published || 'Unknown'}</div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px]">
                          {hasFeats ? (
                            <>
                              <div>{Number(sf.word_count || 0).toLocaleString()} words</div>
                              <div className="text-slate-400">
                                {sf.sentence_count} sents · avg {Number(sf.avg_sentence_length || 0).toFixed(1)}w
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-400">{d.feature_extraction_error ? 'Error' : 'Pending'}</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px]">
                          {hasFeats ? (
                            <>
                              <div>CV: {Number(sf.burstiness_cv || 0).toFixed(3)}</div>
                              <div className="text-slate-400">
                                Fano: {Number(sf.burstiness_fano || 0).toFixed(2)} · B: {Number(sf.burstiness_index || 0).toFixed(2)}
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px]">
                          {hasFeats ? (
                            <>
                              <div>MTLD: {Number(sf.mtld || 0).toFixed(1)} · F: {Number(sf.heylighen_formality_f || 0).toFixed(1)}</div>
                              <div className="text-slate-400">
                                FKGL: {Number(sf.flesch_kincaid_grade || 0).toFixed(1)} · Pass: {(Number(sf.passive_voice_ratio || 0) * 100).toFixed(0)}%
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px]">
                          {hasFeats ? (
                            <>
                              <div>PPL: {Number(sf.local_perplexity_proxy || 0).toFixed(1)}</div>
                              <div className="text-slate-400">
                                KE Form: {Number(sf.ke_formulaic_thesis_phrases_per_1k || 0).toFixed(1)}/1k · UK: {Number(sf.ke_british_spelling_per_1k || 0).toFixed(1)}/1k
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-[10px]">
                          <div className="grid grid-cols-2 gap-x-2 text-slate-600 dark:text-slate-300">
                            <span>DB: {ds.drillbit_ai_pct !== '' ? `${ds.drillbit_ai_pct}%` : '—'}</span>
                            <span>TI: {ds.turnitin_ai_pct !== '' ? `${ds.turnitin_ai_pct}%` : '—'}</span>
                            <span>GZ: {ds.gptzero_ai_pct !== '' ? `${ds.gptzero_ai_pct}%` : '—'}</span>
                            <span>QB: {ds.quillbot_ai_pct !== '' ? `${ds.quillbot_ai_pct}%` : '—'}</span>
                            <span>CL: {ds.copyleaks_ai_pct !== '' ? `${ds.copyleaks_ai_pct}%` : '—'}</span>
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-right">
                          <button
                            type="button"
                            onClick={() => openDocumentInspector(d.document_file_id)}
                            className="btn-secondary px-2.5 py-1 text-[11px]"
                          >
                            {hasFeats ? '134 Features / Scores' : 'Extract & Inspect'}
                          </button>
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

      {/* TAB 2: Corpus Descriptive Feature Report across all 10 Thesis Dimensions */}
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
                          Click &quot;Extract Features for All Downloaded Docs&quot; to populate corpus statistics.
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

      {/* TAB 3: 5 AI Detectors False-Positive Rate & Cohen's d Drivers */}
      {activeTab === 'detectors' && (
        <div className="space-y-6">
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
                    : 'Download CSV, enter % predictions & re-import'}
                </div>
              </div>
            ))}
          </div>

          <div className="card overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
              <div>
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                  Top Stylometric False-Positive Drivers (Cohen&apos;s d: Flagged Pre-AI Human vs Unflagged Human)
                </h3>
                <p className="text-xs text-slate-500">
                  Automatically ranks which linguistic, burstiness, readability, and Kenyan/L2 features separate falsely flagged pre-2021 human theses from correctly classified human theses.
                </p>
              </div>
              <button type="button" onClick={handleDownloadCsv} className="btn-secondary text-xs">
                <Download className="h-3.5 w-3.5" /> Export Master CSV
              </button>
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
                      <td colSpan={6} className="px-5 py-8 text-center font-sans text-slate-400">
                        Enter or import AI detector percentages (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks) for both flagged (&ge;20%) and unflagged (&lt;20%) documents to compute Cohen&apos;s d drivers.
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

      {/* Document 134-Feature Inspector & AI Detector Score Editor Modal */}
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
                Running spaCy &amp; v4.0 stylometric analysis on document prose...
              </div>
            ) : (
              <div className="flex-1 space-y-6 overflow-y-auto p-6 text-xs">
                {/* Inline 5 AI Detectors Entry Form */}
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
                    placeholder="Optional detector notes (date tested, version, anomalies)..."
                    value={detForm.detector_notes ?? ''}
                    onChange={(e) => setDetForm({ ...detForm, detector_notes: e.target.value })}
                    className="input-field text-xs"
                  />
                </form>

                {/* All 10 Dimensions */}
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
