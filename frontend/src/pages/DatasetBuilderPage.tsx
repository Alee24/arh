import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileCode2,
  FileSpreadsheet,
  FileText,
  FolderArchive,
  Loader2,
  Play,
  RefreshCw,
  RotateCw,
  Search,
  Sparkles,
  Upload,
  X,
} from 'lucide-react';
import { apiDownloadBlob, apiRequest, formatBytes, getToken, triggerBrowserDownload } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import {
  FeatureDimensionDef,
  StylometricFeatureModal,
} from '../components/StylometricFeatureModal';
import type { Repository, ResearchDataset } from '../types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

function fmtNum(v: any, digits = 3): string {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toFixed(digits).replace(/\.?0+$/, '');
}

function formatFeatureName(col: string): string {
  return col
    .replace(/^(stylo_|ling_|ai_)/, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export const DatasetBuilderPage: React.FC = () => {
  const [datasets, setDatasets] = useState<ResearchDataset[]>([]);
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [campaignDlBusy, setCampaignDlBusy] = useState<string | null>(null);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedDataset, setSelectedDataset] = useState<ResearchDataset | null>(null);
  const [activeTab, setActiveTab] = useState<'documents' | 'analysis' | 'members'>('documents');

  // Document-grouped excerpts state
  const [docData, setDocData] = useState<any | null>(null);
  const [docLoading, setDocLoading] = useState(false);
  const [docSearch, setDocSearch] = useState('');
  const [docWordLen, setDocWordLen] = useState('');
  const [docDetectorStatus, setDocDetectorStatus] = useState<'all' | 'flagged_ai' | 'human' | 'untested'>('all');
  const [docPage, setDocPage] = useState(1);
  const [expandedDocs, setExpandedDocs] = useState<Set<number>>(new Set());
  const [copiedId, setCopiedId] = useState<number | null>(null);

  // False-positive stylometric analysis state
  const [fpData, setFpData] = useState<any | null>(null);
  const [fpLoading, setFpLoading] = useState(false);
  const [fpDetector, setFpDetector] = useState('all');
  const [fpWordLen, setFpWordLen] = useState('');
  const [fpDimFilter, setFpDimFilter] = useState('all');
  const [fpSearch, setFpSearch] = useState('');

  // Split audit state
  const [members, setMembers] = useState<any[]>([]);

  // Modal & download states
  const [featureModal, setFeatureModal] = useState<{
    excerpt: any;
    title: string;
    institution: string;
    submissionUrl?: string | null;
  } | null>(null);
  const [modalDoc, setModalDoc] = useState<{ title: string; content: string } | null>(null);
  const [downloadingZipId, setDownloadingZipId] = useState<number | null>(null);
  const [downloadingMatrixId, setDownloadingMatrixId] = useState<number | null>(null);
  const [rebuildingId, setRebuildingId] = useState<number | null>(null);
  const [importingDetector, setImportingDetector] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const detectorFileRef = useRef<HTMLInputElement | null>(null);

  // Builder form state
  const [name, setName] = useState('');
  const [version, setVersion] = useState('1.0.0');
  const [description, setDescription] = useState('');
  const [cutoffDate, setCutoffDate] = useState('2021-01-01');
  const [requireBeforeCutoff, setRequireBeforeCutoff] = useState(false);
  const [requireMlLicense, setRequireMlLicense] = useState(false);
  const [selectedRepoIds, setSelectedRepoIds] = useState<number[]>([]);
  const [enableOcr, setEnableOcr] = useState(false);
  const [removeReferences, setRemoveReferences] = useState(true);
  const [removeAppendices, setRemoveAppendices] = useState(true);
  const [removeHeaders, setRemoveHeaders] = useState(true);
  const [dedupMode, setDedupMode] = useState('near');
  const [exportParagraphs, setExportParagraphs] = useState(true);
  const [groupBy, setGroupBy] = useState<'document' | 'author' | 'institution'>('document');
  const [trainRatio, setTrainRatio] = useState(0.70);
  const [valRatio, setValRatio] = useState(0.15);
  const [testRatio, setTestRatio] = useState(0.15);
  const [holdoutInstitutions, setHoldoutInstitutions] = useState('');
  const [includeLinguisticFeatures, setIncludeLinguisticFeatures] = useState(true);
  const [anonymizeExport, setAnonymizeExport] = useState(false);
  const [retainOriginals, setRetainOriginals] = useState(false);
  const [groupByExport, setGroupByExport] = useState('');
  const [randomSeed, setRandomSeed] = useState(42);

  const loadDatasets = async (autoSelectFirst = false) => {
    try {
      const list = await apiRequest<ResearchDataset[]>('/api/datasets');
      setDatasets(list);
      if (selectedDataset) {
        const refreshed = list.find((d) => d.id === selectedDataset.id) || null;
        setSelectedDataset(refreshed);
      } else if (autoSelectFirst && list.length > 0) {
        const firstReady = list.find((d) => d.status === 'ready') || list[0];
        setSelectedDataset(firstReady);
      }
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadDatasets(true);
    apiRequest<Repository[]>('/api/repositories').then(setRepos).catch(() => {});
    apiRequest<any[]>('/api/campaigns').then((list) => setCampaigns(list || [])).catch(() => {});
  }, []);

  const handleDownloadCampaignPdfs = async (camp: any, scope: 'included' | 'all_downloaded' = 'all_downloaded') => {
    setError(null);
    setCampaignDlBusy(`pdfs_${camp.id}`);
    try {
      const tkt = await apiRequest<any>(`/api/campaigns/${camp.id}/download-documents-ticket`, {
        method: 'POST',
        body: JSON.stringify({ scope }),
      });
      triggerBrowserDownload(tkt.download_url, tkt.filename);
      setStatusBanner(
        `Streaming ${tkt.file_count.toLocaleString()} harvested document(s) from campaign "${camp.name}" (${formatBytes(tkt.estimated_zip_bytes)}) directly to your computer.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCampaignDlBusy(null);
    }
  };

  const handleDownloadCampaignBundle = async (camp: any) => {
    setError(null);
    setCampaignDlBusy(`bundle_${camp.id}`);
    try {
      if (camp.has_thesis_bundle) {
        const cached = await apiRequest<any>(`/api/campaigns/${camp.id}/bundle-download-link`);
        triggerBrowserDownload(cached.download_url, cached.filename);
        setStatusBanner(
          `Streaming MSc Thesis Bundle for "${camp.name}" (${formatBytes(cached.bundle_zip_size_bytes)}) directly to your computer.`
        );
        return;
      }
      const res = await apiRequest<any>(`/api/campaigns/${camp.id}/export-thesis-bundle`, {
        method: 'POST',
        body: JSON.stringify({ upload_word_cap: 6000, upload_batch_size: 25 }),
      });
      triggerBrowserDownload(res.download_url, res.filename);
      setStatusBanner(
        `Built & streaming MSc Thesis Bundle for "${camp.name}" (${res.included_count} included docs, ${formatBytes(res.bundle_zip_size_bytes)}).`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCampaignDlBusy(null);
    }
  };

  const handleDownloadCampaignFeaturesCsv = async (camp: any) => {
    setError(null);
    setCampaignDlBusy(`csv_${camp.id}`);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({
          campaign_id: camp.id,
          included_only: false,
          extracted_only: false,
          include_internal_ai: true,
        }),
      });
      triggerBrowserDownload(link.download_url, link.filename);
      setStatusBanner(
        `Streaming Master Features & AI Detectors CSV for "${camp.name}" (${link.row_count.toLocaleString()} docs x ${link.column_count} columns).`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCampaignDlBusy(null);
    }
  };

  const loadDocumentExcerpts = async (ds: ResearchDataset, pageNum = docPage) => {
    setDocLoading(true);
    try {
      const qs = new URLSearchParams({
        page: String(pageNum),
        page_size: '20',
        detector_status: docDetectorStatus,
      });
      if (docSearch.trim()) qs.set('search', docSearch.trim());
      if (docWordLen) qs.set('word_length', docWordLen);
      const res = await apiRequest<any>(`/api/datasets/${ds.id}/documents-excerpts?${qs.toString()}`);
      setDocData(res);
      // Automatically expand the first 2 documents so the researcher immediately sees created excerpts
      if (res.items && res.items.length > 0 && expandedDocs.size === 0) {
        setExpandedDocs(new Set(res.items.slice(0, 2).map((d: any) => d.document_file_id)));
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDocLoading(false);
    }
  };

  const loadFalsePositiveAnalysis = async (ds: ResearchDataset) => {
    setFpLoading(true);
    try {
      const qs = new URLSearchParams();
      if (fpDetector && fpDetector !== 'all') qs.set('detector_name', fpDetector);
      if (fpWordLen) qs.set('word_length', fpWordLen);
      const res = await apiRequest<any>(`/api/datasets/${ds.id}/false-positive-analysis?${qs.toString()}`);
      setFpData(res);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setFpLoading(false);
    }
  };

  const loadSplitMembers = async (ds: ResearchDataset) => {
    try {
      const mems = await apiRequest<any[]>(`/api/datasets/${ds.id}/members?unit_level=document`);
      setMembers(mems);
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    if (!selectedDataset) return;
    loadDocumentExcerpts(selectedDataset, docPage);
  }, [selectedDataset?.id, docPage, docWordLen, docDetectorStatus]);

  useEffect(() => {
    if (!selectedDataset) return;
    if (activeTab === 'analysis') {
      loadFalsePositiveAnalysis(selectedDataset);
    } else if (activeTab === 'members') {
      loadSplitMembers(selectedDataset);
    }
  }, [selectedDataset?.id, activeTab, fpDetector, fpWordLen]);

  const handleSelectDataset = (ds: ResearchDataset) => {
    setSelectedDataset(ds);
    setDocPage(1);
    setExpandedDocs(new Set());
    setFpData(null);
  };

  // Fixed streaming ZIP bundle download: prepares/verifies cached ZIP on disk, then streams via native browser download!
  const handleDownloadZipBundle = async (ds: ResearchDataset) => {
    setError(null);
    setStatusBanner(null);
    setDownloadingZipId(ds.id);
    try {
      const res = await apiRequest<{ download_url: string; filename: string; size_bytes: number }>(
        `/api/datasets/${ds.id}/download-token`,
        { method: 'POST' }
      );
      const fullUrl = `${API_BASE}${res.download_url}`;
      const a = document.createElement('a');
      a.href = fullUrl;
      a.download = res.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setStatusBanner(
        `Downloading ${res.filename} (${formatBytes(res.size_bytes)}) via direct streaming...`
      );
      // Refresh dataset list so cached zip size reflects accurately
      loadDatasets(false);
    } catch (err: any) {
      setError(`ZIP bundle download failed: ${err.message}`);
    } finally {
      setDownloadingZipId(null);
    }
  };

  const handleDownloadStylometricMatrix = async (ds: ResearchDataset) => {
    setError(null);
    setDownloadingMatrixId(ds.id);
    try {
      await apiDownloadBlob(
        `/api/datasets/${ds.id}/export-stylometric-matrix`,
        `${ds.name.replace(/\s+/g, '_')}_v${ds.version}_full_stylometric_matrix.csv`
      );
      setStatusBanner(`Downloaded complete 124-feature stylometric + detector matrix CSV for ${ds.name}.`);
    } catch (err: any) {
      setError(`Stylometric matrix export failed: ${err.message}`);
    } finally {
      setDownloadingMatrixId(null);
    }
  };

  const handleRebuildDataset = async (ds: ResearchDataset) => {
    setError(null);
    setRebuildingId(ds.id);
    try {
      await apiRequest(`/api/datasets/${ds.id}/build`, { method: 'POST' });
      setStatusBanner(`Rebuild queued for ${ds.name} v${ds.version}. Click Refresh Datasets in a moment.`);
      await loadDatasets(false);
    } catch (err: any) {
      setError(`Rebuild failed: ${err.message}`);
    } finally {
      setRebuildingId(null);
    }
  };

  const handleImportDetectorResults = async (file: File) => {
    setError(null);
    setStatusBanner(null);
    setImportingDetector(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const token = getToken();
      const resp = await fetch(`${API_BASE}/api/excerpts/detector-results/import`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: fd,
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(txt || `Import failed (${resp.status})`);
      }
      const res = await resp.json();
      setStatusBanner(
        `Imported ${res.imported_count} external AI detector results (${res.skipped_unmatched} unmatched). False-positive stylometric analysis refreshed.`
      );
      if (selectedDataset) {
        loadDocumentExcerpts(selectedDataset, docPage);
        loadFalsePositiveAnalysis(selectedDataset);
      }
    } catch (err: any) {
      setError(`Detector import failed: ${err.message}`);
    } finally {
      setImportingDetector(false);
      if (detectorFileRef.current) detectorFileRef.current.value = '';
    }
  };

  const handleCreateDataset = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCreating(true);
    try {
      const created = await apiRequest<ResearchDataset>('/api/datasets', {
        method: 'POST',
        body: JSON.stringify({
          name: name.trim(),
          version: version.trim(),
          description: description.trim() || null,
          cutoff_date: cutoffDate.trim() || null,
          random_seed: randomSeed,
          filter_config: {
            repository_ids: selectedRepoIds.length > 0 ? selectedRepoIds : null,
            require_before_cutoff: requireBeforeCutoff,
            require_ml_compatible_license: requireMlLicense,
          },
          text_processing_config: {
            word_lengths: [100, 250, 500, 1000],
            excerpts_per_document: 1,
            extraction_strategy: 'middle_body',
            extraction_method: 'exact_word_count',
            enable_ocr: enableOcr,
            remove_references: removeReferences,
            remove_appendices: removeAppendices,
            remove_repetitive_headers: removeHeaders,
            deduplication: dedupMode,
            drop_duplicates: dedupMode !== 'none',
            export_paragraphs: exportParagraphs,
            include_linguistic_features: includeLinguisticFeatures,
            anonymize: anonymizeExport,
            retain_original_documents: retainOriginals,
            group_by_export: groupByExport || null,
            min_quality_score: 0.55,
            min_word_count: 20,
            paragraph_min_words: 25,
          },
          split_config: {
            group_by: groupBy,
            train_ratio: trainRatio,
            val_ratio: valRatio,
            test_ratio: testRatio,
            holdout_institutions: holdoutInstitutions
              .split(',')
              .map((s) => s.trim())
              .filter(Boolean),
          },
          auto_build: true,
        }),
      });
      setName('');
      setShowCreateForm(false);
      setStatusBanner(`Dataset "${created.name} v${created.version}" build started with all 124 stylometric & linguistic features.`);
      await loadDatasets(false);
      handleSelectDataset(created);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const openManifest = async (ds: ResearchDataset) => {
    try {
      const data = await apiRequest<any>(`/api/datasets/${ds.id}/manifest`);
      setModalDoc({ title: `Reproducibility Manifest — ${ds.name} v${ds.version}`, content: JSON.stringify(data, null, 2) });
    } catch (err: any) {
      setError(err.message);
    }
  };

  const openMethodology = async (ds: ResearchDataset) => {
    try {
      const data = await apiRequest<{ markdown: string }>(`/api/datasets/${ds.id}/methodology`);
      setModalDoc({ title: `Research Methodology Summary — ${ds.name} v${ds.version}`, content: data.markdown });
    } catch (err: any) {
      setError(err.message);
    }
  };

  const toggleDocExpand = (docId: number) => {
    setExpandedDocs((prev) => {
      const next = new Set(prev);
      if (next.has(docId)) next.delete(docId);
      else next.add(docId);
      return next;
    });
  };

  const copyExcerpt = async (id: number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1600);
    } catch {
      // ignore
    }
  };

  const toggleRepoSelection = (id: number) => {
    setSelectedRepoIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const featureDimensions: FeatureDimensionDef[] =
    docData?.feature_dimensions || fpData?.feature_dimensions || [];

  const filteredDrivers = useMemo(() => {
    const list: any[] = fpData?.top_drivers || [];
    const q = fpSearch.trim().toLowerCase();
    return list.filter((row) => {
      if (fpDimFilter !== 'all' && row.dimension_id !== fpDimFilter) return false;
      if (q && !row.feature.toLowerCase().includes(q) && !row.dimension_label.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [fpData, fpDimFilter, fpSearch]);

  const docTotalPages = docData ? Math.max(1, Math.ceil((docData.total_documents || 0) / (docData.page_size || 20))) : 1;

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Research Dataset Builder & Stylometric Workbench
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Inspect every pre-AI document and its extracted excerpts (100 / 250 / 500 / 1,000 words), download full streaming ZIP bundles, extract 124 stylometric & linguistic features, and identify which features trigger false AI classifications.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowCreateForm((v) => !v)}
            className="btn-primary"
          >
            <Database className="h-4 w-4" />
            {showCreateForm ? 'Hide Builder Form' : 'New Dataset Bundle'}
          </button>
          <button type="button" onClick={() => loadDatasets(false)} className="btn-secondary">
            <RefreshCw className="h-4 w-4" />
            Refresh Datasets
          </button>
        </div>
      </div>

      {statusBanner && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200">
          <span>{statusBanner}</span>
          <button type="button" onClick={() => setStatusBanner(null)} className="text-emerald-600 hover:text-emerald-800">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-red-500 hover:text-red-700">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* Thesis Campaigns Direct Dataset & Document Downloads */}
      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Thesis Campaigns — Download Harvested Campaign Datasets
            </h2>
            <p className="text-xs text-slate-500">
              Download original harvested PDFs, complete MSc Thesis Bundles (corpus metadata, View A text, Turnitin/DrillBit DOCX batches), or Master 289-Column Features &amp; AI CSVs directly from any Thesis Campaign.
            </p>
          </div>
          <span className="font-mono text-xs text-slate-500">{campaigns.length} campaign(s)</span>
        </div>
        {campaigns.length === 0 ? (
          <div className="px-5 py-6 text-center text-xs text-slate-400">
            No Thesis Campaigns launched yet. Create one on the Thesis Campaigns page to download campaign datasets here.
          </div>
        ) : (
          <div className="divide-y divide-slate-200 dark:divide-slate-800">
            {campaigns.map((camp) => (
              <div key={camp.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-xs hover:bg-slate-50 dark:hover:bg-slate-900/40">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-900 dark:text-white">
                      #{camp.id}: {camp.name}
                    </span>
                    <StatusBadge status={camp.status} />
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                    Years: {camp.min_year}–{camp.max_year} · Target: {camp.target_total_docs} · Included: {camp.included_count ?? camp.progress_snapshot?.admitted_total ?? 0} · Repos: {(camp.repository_ids || []).length}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={campaignDlBusy === `pdfs_${camp.id}`}
                    onClick={() => handleDownloadCampaignPdfs(camp, 'all_downloaded')}
                    className="btn-primary bg-emerald-600 hover:bg-emerald-700 px-3 py-1.5 text-xs"
                  >
                    {campaignDlBusy === `pdfs_${camp.id}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                    Download All PDFs (ZIP)
                  </button>
                  <button
                    type="button"
                    disabled={campaignDlBusy === `bundle_${camp.id}`}
                    onClick={() => handleDownloadCampaignBundle(camp)}
                    className="btn-secondary px-3 py-1.5 text-xs"
                  >
                    {campaignDlBusy === `bundle_${camp.id}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderArchive className="h-3.5 w-3.5" />}
                    MSc Thesis Bundle (ZIP)
                  </button>
                  <button
                    type="button"
                    disabled={campaignDlBusy === `csv_${camp.id}`}
                    onClick={() => handleDownloadCampaignFeaturesCsv(camp)}
                    className="btn-secondary px-3 py-1.5 text-xs"
                  >
                    {campaignDlBusy === `csv_${camp.id}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileSpreadsheet className="h-3.5 w-3.5" />}
                    Features &amp; AI CSV
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Collapsible Dataset Creation Form */}
      {showCreateForm && (
        <form onSubmit={handleCreateDataset} className="card p-6 space-y-5">
          <div className="flex items-center gap-2 border-b border-slate-200 pb-3 dark:border-slate-800">
            <Database className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Create Reproducible Pre-AI Corpus & Stylometric Dataset
            </h2>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="lg:col-span-2">
              <label className="mb-1 block text-xs font-medium">Dataset Name</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Pre-2021 East African Theses Stylometric Corpus"
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium">Version</label>
              <input type="text" required value={version} onChange={(e) => setVersion(e.target.value)} className="input-field font-mono" />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium">Random Seed</label>
              <input type="number" min={0} value={randomSeed} onChange={(e) => setRandomSeed(Number(e.target.value))} className="input-field font-mono" />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            <div className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Historical Cutoff & Scope
              </h3>
              <div>
                <label className="mb-1 block text-xs font-medium">Pre-AI Historical Cutoff Date</label>
                <input
                  type="text"
                  value={cutoffDate}
                  onChange={(e) => setCutoffDate(e.target.value)}
                  placeholder="2021-01-01"
                  className="input-field font-mono"
                />
                <p className="mt-1 text-[11px] text-slate-500">
                  Documents predating this cutoff establish your pre-AI human corpus for false-positive AI detector studies.
                </p>
              </div>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={requireBeforeCutoff} onChange={(e) => setRequireBeforeCutoff(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Include only documents strictly predating cutoff
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={requireMlLicense} onChange={(e) => setRequireMlLicense(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Require explicitly ML-compatible open license
              </label>
              {repos.length > 0 && (
                <div>
                  <div className="mb-1 text-xs font-medium">Filter Repositories (optional)</div>
                  <div className="max-h-24 space-y-1 overflow-y-auto text-xs">
                    {repos.map((r) => (
                      <label key={r.id} className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={selectedRepoIds.includes(r.id)}
                          onChange={() => toggleRepoSelection(r.id)}
                          className="rounded border-slate-300 text-brand-600"
                        />
                        <span className="truncate">{r.name}</span>
                      </label>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="space-y-2.5 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Excerpts & 124 Stylometric Features
              </h3>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={includeLinguisticFeatures} onChange={(e) => setIncludeLinguisticFeatures(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Extract & export all 124 stylometric, syntactic, readability & discourse features
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={removeHeaders} onChange={(e) => setRemoveHeaders(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Remove repetitive running headers & footers
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={removeReferences} onChange={(e) => setRemoveReferences(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Remove References / Bibliography section
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={removeAppendices} onChange={(e) => setRemoveAppendices(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Remove Appendices
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={enableOcr} onChange={(e) => setEnableOcr(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Enable Tesseract OCR fallback for scanned PDFs
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={exportParagraphs} onChange={(e) => setExportParagraphs(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Also include paragraph-level splits
              </label>
              <div className="pt-1">
                <label className="mb-1 block text-xs font-medium">Duplicate Handling</label>
                <select value={dedupMode} onChange={(e) => setDedupMode(e.target.value)} className="input-field text-xs">
                  <option value="near">Exact + Near-Duplicate Removal (SimHash + MinHash)</option>
                  <option value="exact">Exact Duplicate Removal Only</option>
                  <option value="none">Keep Duplicates (Group in Same Split)</option>
                </select>
              </div>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={anonymizeExport} onChange={(e) => setAnonymizeExport(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Anonymize export (exclude author names & PII)
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={retainOriginals} onChange={(e) => setRetainOriginals(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                Include original_documents/ PDFs in ZIP bundle (larger ZIP)
              </label>
            </div>

            <div className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Leakage-Free Splits & Notes
              </h3>
              <div>
                <label className="mb-1 block text-xs font-medium">Group Isolation Level</label>
                <select value={groupBy} onChange={(e) => setGroupBy(e.target.value as any)} className="input-field text-xs">
                  <option value="document">Document & Duplicate Cluster Grouping</option>
                  <option value="author">Author-Level + Duplicate Cluster Grouping</option>
                  <option value="institution">Institution-Level + Duplicate Cluster Grouping</option>
                </select>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="mb-1 block text-[11px]">Train</label>
                  <input type="number" step="0.05" min={0} max={1} value={trainRatio} onChange={(e) => setTrainRatio(Number(e.target.value))} className="input-field font-mono text-xs" />
                </div>
                <div>
                  <label className="mb-1 block text-[11px]">Val</label>
                  <input type="number" step="0.05" min={0} max={1} value={valRatio} onChange={(e) => setValRatio(Number(e.target.value))} className="input-field font-mono text-xs" />
                </div>
                <div>
                  <label className="mb-1 block text-[11px]">Test</label>
                  <input type="number" step="0.05" min={0} max={1} value={testRatio} onChange={(e) => setTestRatio(Number(e.target.value))} className="input-field font-mono text-xs" />
                </div>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">External University Holdout (optional)</label>
                <input
                  type="text"
                  value={holdoutInstitutions}
                  onChange={(e) => setHoldoutInstitutions(e.target.value)}
                  placeholder="e.g. Strathmore University"
                  className="input-field text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">Additional Grouped CSV Export</label>
                <select value={groupByExport} onChange={(e) => setGroupByExport(e.target.value)} className="input-field text-xs">
                  <option value="">Standard per-length & combined exports only</option>
                  <option value="institution">Also group by Institution</option>
                  <option value="year">Also group by Publication Year</option>
                  <option value="discipline">Also group by Academic Discipline</option>
                  <option value="section">Also group by Academic Section</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">Description</label>
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Thesis experiment notes..."
                  className="input-field text-xs"
                />
              </div>
            </div>
          </div>

          <div className="flex justify-end">
            <button type="submit" disabled={creating || !name.trim()} className="btn-primary">
              <Play className="h-4 w-4" />
              {creating ? 'Building Dataset Bundle...' : 'Build & Export Dataset'}
            </button>
          </div>
        </form>
      )}

      {/* Prepared Research Datasets Table */}
      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Prepared Research Datasets</h2>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              Click any dataset row below to browse every document&apos;s excerpts and analyze all 124 stylometric features, or download the complete streaming ZIP bundle directly.
            </p>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
            <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
              <tr>
                <th className="px-5 py-3">Dataset</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Cutoff / Seed</th>
                <th className="px-4 py-3">Corpus Size</th>
                <th className="px-4 py-3">Archive Size</th>
                <th className="px-4 py-3 text-right">Downloads & Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {datasets.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-slate-400">
                    No research datasets built yet. Click &quot;New Dataset Bundle&quot; to build one from your harvested documents.
                  </td>
                </tr>
              ) : (
                datasets.map((ds) => (
                  <tr
                    key={ds.id}
                    onClick={() => handleSelectDataset(ds)}
                    className={`cursor-pointer transition hover:bg-slate-50 dark:hover:bg-slate-800/40 ${
                      selectedDataset?.id === ds.id ? 'bg-brand-50/60 dark:bg-brand-950/30' : ''
                    }`}
                  >
                    <td className="px-5 py-3">
                      <div className="font-semibold text-slate-900 dark:text-white">
                        {ds.name} <span className="font-mono text-slate-400">v{ds.version}</span>
                      </div>
                      {ds.description && <div className="text-[11px] text-slate-500">{ds.description}</div>}
                    </td>
                    <td className="px-4 py-3"><StatusBadge status={ds.status} /></td>
                    <td className="px-4 py-3 font-mono text-[11px]">
                      {ds.cutoff_date || 'None'} · seed={ds.random_seed}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px]">
                      <span className="font-semibold text-slate-800 dark:text-slate-100">{ds.total_documents}</span> docs ·{' '}
                      <span className="font-semibold text-brand-700 dark:text-brand-300">{ds.total_excerpts || 0}</span> excerpts
                      {ds.total_words ? ` · ${(ds.total_words / 1000).toFixed(1)}k w` : ''}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-500">
                      {ds.zip_size_bytes ? formatBytes(ds.zip_size_bytes) : '—'}
                    </td>
                    <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                        {ds.status === 'ready' && (
                          <>
                            <button
                              type="button"
                              disabled={downloadingZipId === ds.id}
                              onClick={() => handleDownloadZipBundle(ds)}
                              className="btn-primary px-2.5 py-1 text-[11px]"
                              title="Stream complete dataset ZIP (all CSVs, pure .txt excerpts, 124 stylometric features, manifests)"
                            >
                              {downloadingZipId === ds.id ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Download className="h-3.5 w-3.5" />
                              )}
                              {downloadingZipId === ds.id ? 'Preparing ZIP...' : 'Download Full ZIP'}
                            </button>
                            <button
                              type="button"
                              disabled={downloadingMatrixId === ds.id}
                              onClick={() => handleDownloadStylometricMatrix(ds)}
                              className="btn-secondary px-2 py-1 text-[11px]"
                              title="Download 124-feature stylometric + detector matrix CSV ready for R/Python/SPSS"
                            >
                              {downloadingMatrixId === ds.id ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
                              )}
                              124-Feature CSV
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          disabled={rebuildingId === ds.id}
                          onClick={() => handleRebuildDataset(ds)}
                          className="btn-secondary px-2 py-1 text-[11px]"
                          title="Rebuild dataset with latest 124 stylometric features & cached ZIP"
                        >
                          <RotateCw className={`h-3.5 w-3.5 ${rebuildingId === ds.id ? 'animate-spin' : ''}`} />
                          Rebuild
                        </button>
                        {ds.has_manifest && (
                          <button type="button" onClick={() => openManifest(ds)} className="btn-secondary px-2 py-1 text-[11px]">
                            <FileCode2 className="h-3.5 w-3.5" />
                            Manifest
                          </button>
                        )}
                        {ds.has_methodology && (
                          <button type="button" onClick={() => openMethodology(ds)} className="btn-secondary px-2 py-1 text-[11px]">
                            <FileText className="h-3.5 w-3.5" />
                            Methods
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Selected Dataset Workbench */}
      {selectedDataset && (
        <div className="card overflow-hidden">
          {/* Tab Header */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-brand-600" />
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                {selectedDataset.name} <span className="font-mono text-slate-400">v{selectedDataset.version}</span>
              </h3>
              <span className="rounded bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300">
                124 Stylometric & Linguistic Features
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5 text-xs">
              <button
                type="button"
                onClick={() => setActiveTab('documents')}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium ${
                  activeTab === 'documents'
                    ? 'bg-brand-600 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                <BookOpen className="h-3.5 w-3.5" />
                Documents &amp; Excerpts ({docData?.total_documents ?? selectedDataset.total_documents})
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('analysis')}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium ${
                  activeTab === 'analysis'
                    ? 'bg-brand-600 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                <BarChart3 className="h-3.5 w-3.5" />
                False-Positive Feature Analysis
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('members')}
                className={`rounded-md px-3 py-1.5 font-medium ${
                  activeTab === 'members'
                    ? 'bg-brand-600 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                Split Audit ({members.length})
              </button>
            </div>
          </div>

          {/* TAB 1: DOCUMENTS & EXCERPTS (Grouped by Document — NO manual human labeling!) */}
          {activeTab === 'documents' && (
            <div className="p-5 space-y-4">
              {/* Filter Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative w-64">
                    <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                    <input
                      type="text"
                      value={docSearch}
                      onChange={(e) => setDocSearch(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          setDocPage(1);
                          loadDocumentExcerpts(selectedDataset, 1);
                        }
                      }}
                      placeholder="Search document title, university, sample ID..."
                      className="input-field py-1.5 pl-8 text-xs"
                    />
                  </div>
                  <select
                    value={docWordLen}
                    onChange={(e) => {
                      setDocWordLen(e.target.value);
                      setDocPage(1);
                    }}
                    className="input-field w-36 py-1.5 text-xs"
                  >
                    <option value="">All Word Lengths</option>
                    <option value="100">100 words</option>
                    <option value="250">250 words</option>
                    <option value="500">500 words</option>
                    <option value="1000">1,000 words</option>
                  </select>
                  <select
                    value={docDetectorStatus}
                    onChange={(e) => {
                      setDocDetectorStatus(e.target.value as any);
                      setDocPage(1);
                    }}
                    className="input-field w-48 py-1.5 text-xs"
                  >
                    <option value="all">All External Test Statuses</option>
                    <option value="flagged_ai">Flagged AI (False Positives)</option>
                    <option value="human">Classified Human (True Neg)</option>
                    <option value="untested">Not Yet Tested Externally</option>
                  </select>
                  <button
                    type="button"
                    onClick={() => {
                      setDocPage(1);
                      loadDocumentExcerpts(selectedDataset, 1);
                    }}
                    className="btn-secondary py-1.5 text-xs"
                  >
                    Filter
                  </button>
                </div>
                <div className="text-xs text-slate-500">
                  Showing <span className="font-mono font-semibold">{docData?.total_documents ?? 0}</span> source documents ·{' '}
                  <span className="font-mono font-semibold">{docData?.total_excerpts ?? 0}</span> excerpts
                </div>
              </div>

              {docLoading ? (
                <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading document excerpts &amp; 124 stylometric features...
                </div>
              ) : !docData?.items || docData.items.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-300 py-10 text-center text-xs text-slate-400 dark:border-slate-700">
                  No matching documents found in this dataset.
                </div>
              ) : (
                <div className="space-y-3">
                  {docData.items.map((doc: any) => {
                    const isOpen = expandedDocs.has(doc.document_file_id);
                    const sum = doc.doc_stylo_summary || {};
                    return (
                      <div
                        key={doc.document_file_id}
                        className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800"
                      >
                        {/* Document Header Row */}
                        <div
                          onClick={() => toggleDocExpand(doc.document_file_id)}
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
                                <span className="font-semibold text-xs text-slate-900 dark:text-white">
                                  {doc.title}
                                </span>
                                <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                                  {doc.authorship_basis}
                                </span>
                                {doc.flagged_ai_count > 0 && (
                                  <span className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-bold text-white">
                                    {doc.flagged_ai_count} FALSE POSITIVE{doc.flagged_ai_count > 1 ? 'S' : ''} (FLAGGED AI)
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                                <span>{doc.institution}</span>
                                {doc.academic_discipline && <span>· {doc.academic_discipline}</span>}
                                <span>· {doc.excerpt_count} excerpts:</span>
                                <span className="inline-flex gap-1">
                                  {(doc.word_lengths_available || []).map((wl: number) => (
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

                          {/* Compact Document Stylometric Summary */}
                          <div className="flex flex-wrap items-center gap-3 font-mono text-[10px] text-slate-600 dark:text-slate-300">
                            <span title="Measure of Textual Lexical Diversity">MTLD: <b>{fmtNum(sum.mtld, 1)}</b></span>
                            <span title="Sentence Length Burstiness CV">Burst CV: <b>{fmtNum(sum.burstiness_cv, 2)}</b></span>
                            <span title="Heylighen Formality F-Score">Formality: <b>{fmtNum(sum.heylighen_formality_f, 1)}</b></span>
                            <span title="Passive Voice Sentences %">Passive: <b>{sum.passive_voice_ratio != null ? `${fmtNum(sum.passive_voice_ratio, 0)}%` : '—'}</b></span>
                            <span title="Shannon Token Entropy">Entropy: <b>{fmtNum(sum.shannon_token_entropy, 2)}</b></span>
                            {doc.submission_url && (
                              <a
                                href={doc.submission_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                onClick={(e) => e.stopPropagation()}
                                className="rounded p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700 dark:hover:bg-slate-700"
                                title="Open source submission"
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                              </a>
                            )}
                          </div>
                        </div>

                        {/* Expanded Document Excerpts */}
                        {isOpen && (
                          <div className="divide-y divide-slate-200 bg-white dark:divide-slate-800 dark:bg-slate-950/40">
                            {(doc.excerpts || []).map((ex: any) => {
                              const f = ex.flat_features || {};
                              return (
                                <div key={ex.id} className="p-4 space-y-2.5">
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div className="flex flex-wrap items-center gap-2 text-xs">
                                      <span className="rounded bg-brand-50 px-2 py-0.5 font-mono text-[11px] font-bold text-brand-700 dark:bg-brand-950/60 dark:text-brand-300">
                                        {ex.target_word_count}w ({ex.actual_word_count} actual)
                                      </span>
                                      <span className="font-mono text-[11px] text-slate-500">{ex.sample_id}</span>
                                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                        {ex.section_name || 'body'}
                                      </span>
                                      {ex.start_page != null && (
                                        <span className="text-[10px] text-slate-400">
                                          pp. {ex.start_page}–{ex.end_page ?? ex.start_page}
                                        </span>
                                      )}
                                      {(ex.detector_results || []).map((dr: any) => (
                                        <span
                                          key={dr.id}
                                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                            dr.is_false_positive === true
                                              ? 'bg-red-100 text-red-700 dark:bg-red-950/70 dark:text-red-300'
                                              : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300'
                                          }`}
                                        >
                                          {dr.detector_name}: {dr.predicted_label || dr.ai_score}{' '}
                                          {dr.is_false_positive === true ? '(FP)' : '(Human)'}
                                        </span>
                                      ))}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      <button
                                        type="button"
                                        onClick={() =>
                                          setFeatureModal({
                                            excerpt: ex,
                                            title: doc.title,
                                            institution: doc.institution,
                                            submissionUrl: doc.submission_url,
                                          })
                                        }
                                        className="btn-primary px-2.5 py-1 text-[11px]"
                                      >
                                        <Sparkles className="h-3 w-3" />
                                        Inspect All 124 Features
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => copyExcerpt(ex.id, ex.excerpt_text)}
                                        className="btn-secondary px-2 py-1 text-[11px]"
                                      >
                                        {copiedId === ex.id ? (
                                          <Check className="h-3 w-3 text-emerald-600" />
                                        ) : (
                                          <Copy className="h-3 w-3" />
                                        )}
                                        {copiedId === ex.id ? 'Copied' : 'Copy'}
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() =>
                                          apiDownloadBlob(`/api/excerpts/${ex.id}/txt`, `${ex.sample_id}.txt`)
                                        }
                                        className="btn-secondary px-2 py-1 text-[11px]"
                                      >
                                        <Download className="h-3 w-3" />
                                        .txt
                                      </button>
                                    </div>
                                  </div>

                                  {/* Verbatim excerpt preview */}
                                  <p className="line-clamp-3 text-xs leading-relaxed text-slate-700 dark:text-slate-300">
                                    {ex.excerpt_text}
                                  </p>

                                  {/* Key stylometric strip */}
                                  <div className="grid grid-cols-2 gap-1.5 pt-1 text-[10px] sm:grid-cols-4 lg:grid-cols-8">
                                    {[
                                      ['MTLD', fmtNum(f.stylo_mtld, 1)],
                                      ['MATTR', fmtNum(f.stylo_mattr, 3)],
                                      ['Burst CV', fmtNum(f.ling_burstiness_cv, 3)],
                                      ['Formality F', fmtNum(f.stylo_heylighen_formality_f, 1)],
                                      ['Passive', f.ling_passive_voice_ratio !== '' && f.ling_passive_voice_ratio != null ? `${(Number(f.ling_passive_voice_ratio) * 100).toFixed(0)}%` : '—'],
                                      ['Nominaliz.', f.stylo_nominalization_ratio !== '' && f.stylo_nominalization_ratio != null ? `${(Number(f.stylo_nominalization_ratio) * 100).toFixed(1)}%` : '—'],
                                      ['Tree Depth', fmtNum(f.ling_mean_parse_tree_depth, 2)],
                                      ['Entropy', fmtNum(f.ai_shannon_token_entropy, 2)],
                                    ].map(([lbl, val]) => (
                                      <div key={lbl} className="rounded bg-slate-50 px-2 py-1 dark:bg-slate-900">
                                        <div className="text-slate-400">{lbl}</div>
                                        <div className="font-mono font-semibold text-slate-800 dark:text-slate-200">{val}</div>
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Pagination */}
              {docTotalPages > 1 && (
                <div className="flex items-center justify-between pt-2 text-xs">
                  <span className="text-slate-500">
                    Page {docPage} of {docTotalPages}
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={docPage <= 1}
                      onClick={() => setDocPage((p) => Math.max(1, p - 1))}
                      className="btn-secondary px-3 py-1 text-xs"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={docPage >= docTotalPages}
                      onClick={() => setDocPage((p) => Math.min(docTotalPages, p + 1))}
                      className="btn-secondary px-3 py-1 text-xs"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* TAB 2: FALSE-POSITIVE STYLOMETRIC FEATURE ANALYSIS */}
          {activeTab === 'analysis' && (
            <div className="p-5 space-y-5">
              {/* Research Workflow Action Bar */}
              <div className="rounded-lg border border-indigo-200 bg-indigo-50/50 p-4 dark:border-indigo-900/70 dark:bg-indigo-950/30">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="max-w-2xl">
                    <div className="text-xs font-semibold text-indigo-900 dark:text-indigo-200">
                      False-Positive Stylometric Discovery Workflow (Pre-AI Human Corpus)
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-indigo-800/80 dark:text-indigo-300/80">
                      All pre-2021 academic excerpts in this dataset are human-written. Step 1: Export pure text excerpts or the 14-column Detector Testing CSV and run them through external AI detectors (Turnitin, GPTZero, Originality.ai, ZeroGPT). Step 2: Import the detector output CSV/JSONL below (matched by <code className="font-mono">sample_id</code>). ARH automatically compares all 124 stylometric &amp; linguistic features between <b>Falsely Flagged AI</b> excerpts vs <b>Classified Human</b> excerpts using Cohen&apos;s d effect size.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        apiDownloadBlob(
                          '/api/excerpts/export',
                          `${selectedDataset.name}_detector_testing_dataset.csv`,
                          {
                            method: 'POST',
                            body: JSON.stringify({
                              format: 'detector_csv',
                              validation_status: 'accepted',
                              auto_extract_missing: false,
                            }),
                          }
                        )
                      }
                      className="btn-secondary px-2.5 py-1.5 text-xs"
                    >
                      <Download className="h-3.5 w-3.5" />
                      1. Detector Testing CSV
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        apiDownloadBlob(
                          '/api/excerpts/export',
                          `${selectedDataset.name}_anonymized_txt.zip`,
                          {
                            method: 'POST',
                            body: JSON.stringify({
                              format: 'txt_zip',
                              validation_status: 'accepted',
                              txt_group_by: 'word_count',
                              anonymize_filenames: true,
                              auto_extract_missing: false,
                            }),
                          }
                        )
                      }
                      className="btn-secondary px-2.5 py-1.5 text-xs"
                    >
                      <FolderArchive className="h-3.5 w-3.5" />
                      1b. Anonymized TXT ZIP
                    </button>
                    <input
                      ref={detectorFileRef}
                      type="file"
                      accept=".csv,.jsonl,.json"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) handleImportDetectorResults(f);
                      }}
                    />
                    <button
                      type="button"
                      disabled={importingDetector}
                      onClick={() => detectorFileRef.current?.click()}
                      className="btn-primary px-3 py-1.5 text-xs"
                    >
                      {importingDetector ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                      2. Import Detector Results
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDownloadStylometricMatrix(selectedDataset)}
                      className="btn-secondary px-2.5 py-1.5 text-xs"
                    >
                      <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
                      Export 124-Feature Matrix CSV
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        apiDownloadBlob(
                          `/api/datasets/${selectedDataset.id}/export-fp-comparison-csv`,
                          `${selectedDataset.name}_false_positive_feature_comparison.csv`
                        )
                      }
                      className="btn-secondary px-2.5 py-1.5 text-xs"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Export Cohen&apos;s d CSV
                    </button>
                  </div>
                </div>
              </div>

              {fpLoading ? (
                <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Computing Cohen&apos;s d across all 124 stylometric &amp; linguistic features...
                </div>
              ) : fpData ? (
                <>
                  {/* Mode Indicator */}
                  {fpData.mode === 'exploratory_predictability_quartiles' ? (
                    <div className="flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50/80 px-4 py-3 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-200">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                      <div>
                        <b>Exploratory Preview Mode (No External Detector Results Imported Yet):</b> Currently comparing the <b>Top 25% highest-predictability</b> pre-AI excerpts (n={fpData.summary.false_positives_count}) vs <b>Bottom 25% lowest-predictability</b> excerpts (n={fpData.summary.true_negatives_count}). Once you click <b>&quot;2. Import Detector Results&quot;</b> above with Turnitin/GPTZero/Originality.ai outputs, this table automatically switches to exact <b>External False Positives vs True Negatives</b>.
                      </div>
                    </div>
                  ) : (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-900 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-200">
                      <b>External Detector Mode Active:</b> Comparing pre-AI human excerpts <b>falsely flagged as AI</b> (n={fpData.summary.false_positives_count}) vs <b>correctly classified Human</b> (n={fpData.summary.true_negatives_count}) across {fpData.summary.compared_feature_count} numeric stylometric &amp; linguistic features.
                    </div>
                  )}

                  {/* Filters & KPI Summary */}
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                      <div className="text-[11px] text-slate-500">Total Excerpts</div>
                      <div className="mt-1 font-mono text-lg font-bold">{fpData.summary.total_excerpts}</div>
                    </div>
                    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                      <div className="text-[11px] text-slate-500">Externally Tested</div>
                      <div className="mt-1 font-mono text-lg font-bold">{fpData.summary.tested_excerpts}</div>
                    </div>
                    <div className="rounded-lg border border-red-200 bg-red-50/40 p-3 dark:border-red-900/60 dark:bg-red-950/20">
                      <div className="text-[11px] text-red-700 dark:text-red-300">
                        {fpData.mode === 'external_detectors' ? 'False Positives (AI)' : 'Top 25% High-Pred'}
                      </div>
                      <div className="mt-1 font-mono text-lg font-bold text-red-700 dark:text-red-300">
                        {fpData.summary.false_positives_count}
                      </div>
                    </div>
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50/40 p-3 dark:border-emerald-900/60 dark:bg-emerald-950/20">
                      <div className="text-[11px] text-emerald-700 dark:text-emerald-300">
                        {fpData.mode === 'external_detectors' ? 'True Negatives (Human)' : 'Bottom 25% Low-Pred'}
                      </div>
                      <div className="mt-1 font-mono text-lg font-bold text-emerald-700 dark:text-emerald-300">
                        {fpData.summary.true_negatives_count}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                      <div className="text-[11px] text-slate-500">Features Compared</div>
                      <div className="mt-1 font-mono text-lg font-bold text-brand-700 dark:text-brand-300">
                        {fpData.summary.compared_feature_count} / {fpData.summary.feature_count}
                      </div>
                    </div>
                  </div>

                  {/* Breakdown by Word Length & Section */}
                  <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
                      <div className="mb-2 text-xs font-semibold text-slate-900 dark:text-white">
                        Breakdown by Excerpt Word Length (100 / 250 / 500 / 1,000w)
                      </div>
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                        {(fpData.by_word_length || []).map((row: any) => (
                          <div key={row.word_length} className="rounded bg-slate-50 p-2.5 text-xs dark:bg-slate-900">
                            <div className="font-mono font-bold text-brand-700 dark:text-brand-300">{row.word_length} words</div>
                            <div className="mt-1 text-[11px] text-slate-500">{row.total} samples</div>
                            <div className="font-mono text-[11px] font-semibold text-red-600 dark:text-red-400">
                              {row.fp_rate_pct}% flagged
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
                      <div className="mb-2 text-xs font-semibold text-slate-900 dark:text-white">
                        Breakdown by Academic Section
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {(fpData.by_section || []).slice(0, 8).map((row: any) => (
                          <div key={row.section_name} className="rounded bg-slate-50 px-2.5 py-1.5 text-[11px] dark:bg-slate-900">
                            <span className="font-medium text-slate-800 dark:text-slate-200">{row.section_name}</span>{' '}
                            <span className="font-mono text-slate-500">({row.total})</span>{' '}
                            <span className="font-mono font-semibold text-red-600 dark:text-red-400">{row.fp_rate_pct}%</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* Table Controls */}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                      {fpData.detectors_present?.length > 0 && (
                        <select
                          value={fpDetector}
                          onChange={(e) => setFpDetector(e.target.value)}
                          className="input-field w-44 py-1.5 text-xs"
                        >
                          <option value="all">All Imported Detectors</option>
                          {fpData.detectors_present.map((d: string) => (
                            <option key={d} value={d}>{d}</option>
                          ))}
                        </select>
                      )}
                      <select
                        value={fpWordLen}
                        onChange={(e) => setFpWordLen(e.target.value)}
                        className="input-field w-36 py-1.5 text-xs"
                      >
                        <option value="">All Lengths</option>
                        <option value="100">100 words</option>
                        <option value="250">250 words</option>
                        <option value="500">500 words</option>
                        <option value="1000">1,000 words</option>
                      </select>
                      <select
                        value={fpDimFilter}
                        onChange={(e) => setFpDimFilter(e.target.value)}
                        className="input-field w-60 py-1.5 text-xs"
                      >
                        <option value="all">All 9 Feature Dimensions</option>
                        {featureDimensions.map((dim) => (
                          <option key={dim.id} value={dim.id}>{dim.label}</option>
                        ))}
                      </select>
                      <div className="relative w-56">
                        <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                        <input
                          type="text"
                          value={fpSearch}
                          onChange={(e) => setFpSearch(e.target.value)}
                          placeholder="Search feature name..."
                          className="input-field py-1.5 pl-8 text-xs"
                        />
                      </div>
                    </div>
                    <div className="text-xs text-slate-500">
                      Ranked by <span className="font-mono font-semibold">|Cohen&apos;s d|</span> (strongest stylometric separators first)
                    </div>
                  </div>

                  {/* Ranked Feature Comparison Table */}
                  <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-4 py-2.5">Stylometric / Linguistic Feature</th>
                          <th className="px-3 py-2.5">Dimension</th>
                          <th className="px-3 py-2.5 text-right">
                            {fpData.mode === 'external_detectors' ? 'False Positive Mean ± SD' : 'High-Pred Mean ± SD'}
                          </th>
                          <th className="px-3 py-2.5 text-right">
                            {fpData.mode === 'external_detectors' ? 'Human Mean ± SD' : 'Low-Pred Mean ± SD'}
                          </th>
                          <th className="px-3 py-2.5 text-right">Cohen&apos;s d</th>
                          <th className="px-3 py-2.5">Effect Size &amp; Direction</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                        {filteredDrivers.map((row) => {
                          const barPct = Math.min(100, Math.round((row.abs_cohens_d / 1.5) * 100));
                          return (
                            <tr key={row.feature} className="hover:bg-slate-50 dark:hover:bg-slate-900/50">
                              <td className="px-4 py-2">
                                <div className="font-semibold text-slate-900 dark:text-white">
                                  {formatFeatureName(row.feature)}
                                </div>
                                <div className="font-mono text-[10px] text-slate-400">{row.feature}</div>
                              </td>
                              <td className="px-3 py-2 text-[11px] text-slate-500">{row.dimension_label}</td>
                              <td className="px-3 py-2 text-right font-mono text-[11px]">
                                {fmtNum(row.fp_mean, 3)} <span className="text-slate-400">± {fmtNum(row.fp_sd, 3)}</span>
                              </td>
                              <td className="px-3 py-2 text-right font-mono text-[11px]">
                                {fmtNum(row.tn_mean, 3)} <span className="text-slate-400">± {fmtNum(row.tn_sd, 3)}</span>
                              </td>
                              <td className="px-3 py-2 text-right font-mono font-bold">
                                <span className={row.cohens_d > 0 ? 'text-red-600 dark:text-red-400' : 'text-blue-600 dark:text-blue-400'}>
                                  {row.cohens_d > 0 ? '+' : ''}{fmtNum(row.cohens_d, 3)}
                                </span>
                              </td>
                              <td className="px-3 py-2">
                                <div className="flex items-center gap-2">
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                                      row.effect_magnitude === 'large'
                                        ? 'bg-red-100 text-red-700 dark:bg-red-950/70 dark:text-red-300'
                                        : row.effect_magnitude === 'medium'
                                        ? 'bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300'
                                        : row.effect_magnitude === 'small'
                                        ? 'bg-blue-100 text-blue-700 dark:bg-blue-950/70 dark:text-blue-300'
                                        : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
                                    }`}
                                  >
                                    {row.effect_magnitude}
                                  </span>
                                  <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                                    <div
                                      className={`h-full ${row.cohens_d > 0 ? 'bg-red-500' : 'bg-blue-500'}`}
                                      style={{ width: `${barPct}%` }}
                                    />
                                  </div>
                                  <span className="text-[10px] text-slate-500">
                                    {row.cohens_d > 0.01 ? 'Higher in FP' : row.cohens_d < -0.01 ? 'Lower in FP' : 'Neutral'}
                                  </span>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : null}
            </div>
          )}

          {/* TAB 3: SPLIT MEMBERSHIP & LEAKAGE AUDIT */}
          {activeTab === 'members' && (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-4 py-2.5">Document</th>
                    <th className="px-4 py-2.5">Split</th>
                    <th className="px-4 py-2.5">Group Key (Leakage Isolation)</th>
                    <th className="px-4 py-2.5">Duplicate Cluster</th>
                    <th className="px-4 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {members.map((m) => (
                    <tr key={m.id}>
                      <td className="max-w-xs truncate px-4 py-2.5 font-medium">{m.title || `Doc #${m.document_file_id}`}</td>
                      <td className="px-4 py-2.5 font-mono uppercase">{m.split}</td>
                      <td className="px-4 py-2.5 font-mono text-slate-500">{m.group_key}</td>
                      <td className="px-4 py-2.5 font-mono text-slate-500">{m.duplicate_cluster_id || '—'}</td>
                      <td className="px-4 py-2.5">
                        {m.included ? (
                          <StatusBadge status="approved" />
                        ) : (
                          <span className="text-red-600">{m.exclusion_reason}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* 124-Feature Stylometric Inspector Modal */}
      {featureModal && (
        <StylometricFeatureModal
          excerpt={featureModal.excerpt}
          dimensions={featureDimensions}
          title={featureModal.title}
          institution={featureModal.institution}
          submissionUrl={featureModal.submissionUrl}
          onClose={() => setFeatureModal(null)}
        />
      )}

      {/* Manifest / Methodology Modal */}
      {modalDoc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="card flex max-h-[85vh] w-full max-w-4xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
              <h3 className="text-sm font-semibold">{modalDoc.title}</h3>
              <button type="button" onClick={() => setModalDoc(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>
            <pre className="flex-1 overflow-auto whitespace-pre-wrap bg-slate-950 p-5 font-mono text-xs text-slate-100">
              {modalDoc.content}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
};
