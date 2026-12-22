import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileDown,
  FolderArchive,
  FolderTree,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCw,
  Save,
  Search,
  ShieldCheck,
  Target,
  Upload,
  Wrench,
  X,
} from 'lucide-react';
import {
  apiRequest,
  downloadSingleDocumentStream,
  formatBytes,
  getToken,
  triggerBrowserDownload,
} from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

const DISCIPLINES = [
  'Computing & Engineering',
  'Natural & Health Sciences',
  'Business & Economics',
  'Humanities, Education & Social Sciences',
];

const DOC_TYPES = [
  'Undergraduate Project',
  "Master's Thesis",
  'Doctoral Dissertation',
];

export const ThesisCampaignPage: React.FC = () => {
  const [presets, setPresets] = useState<any[]>([]);
  const [customRepos, setCustomRepos] = useState<any[]>([]);
  const [selectedCustomRepoIds, setSelectedCustomRepoIds] = useState<number[]>([]);
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [selectedCampaign, setSelectedCampaign] = useState<any | null>(null);
  const [healthMap, setHealthMap] = useState<Record<string, any>>({});
  const [checkingHealth, setCheckingHealth] = useState<string | null>(null);
  const [repairing, setRepairing] = useState(false);

  // Add custom university URL / Bulk CSV upload state
  const [showAddRepoForm, setShowAddRepoForm] = useState(false);
  const [newRepoUniv, setNewRepoUniv] = useState('');
  const [newRepoUrl, setNewRepoUrl] = useState('');
  const [newRepoCountry, setNewRepoCountry] = useState('KE');
  const [addingRepo, setAddingRepo] = useState(false);
  const [importingReposCsv, setImportingReposCsv] = useState(false);
  const csvRepoInputRef = useRef<HTMLInputElement | null>(null);

  // Community & Collection Explorer Modal state
  const [exploreModal, setExploreModal] = useState<any | null>(null);
  const [loadingExplore, setLoadingExplore] = useState(false);
  const [savingScope, setSavingScope] = useState(false);
  const [exploreSearch, setExploreSearch] = useState('');
  const [draftCommIds, setDraftCommIds] = useState<Set<string>>(new Set());
  const [draftCollIds, setDraftCollIds] = useState<Set<string>>(new Set());
  const [scopesByRepoId, setScopesByRepoId] = useState<Record<string, { community_external_ids: string[]; collection_external_ids: string[] }>>({});

  // Campaign creation form state
  const [name, setName] = useState('Kenya Pre-2021 MSc Thesis Corpus');
  const [description, setDescription] = useState('Stratified pre-2021 Kenyan academic writing corpus (2014–2020) for false-positive AI detection research.');
  const [minYear, setMinYear] = useState(2014);
  const [maxYear, setMaxYear] = useState(2020);
  const [targetTotal, setTargetTotal] = useState(200);
  const [maxInstShare, setMaxInstShare] = useState(0.4);
  const [minBodyWords, setMinBodyWords] = useState(500);
  const [minQuality, setMinQuality] = useState(0.75);
  const [politeDelay, setPoliteDelay] = useState(1.5);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([
    'uon', 'ku', 'jkuat', 'strathmore', 'egerton', 'moi', 'maseno', 'rongo',
  ]);
  const [urlOverrides, setUrlOverrides] = useState<Record<string, string>>({});
  const [discQuotas, setDiscQuotas] = useState<Record<string, number>>({
    'Computing & Engineering': 50,
    'Natural & Health Sciences': 50,
    'Business & Economics': 50,
    'Humanities, Education & Social Sciences': 50,
  });
  const [typeQuotas, setTypeQuotas] = useState<Record<string, number>>({
    'Undergraduate Project': 40,
    "Master's Thesis": 110,
    'Doctoral Dissertation': 50,
  });
  const [creating, setCreating] = useState(false);

  // Selected campaign inspection tabs
  const [activeTab, setActiveTab] = useState<'quotas' | 'funnel' | 'review'>('quotas');
  const [reviewKind, setReviewKind] = useState<'all' | 'date_conflict' | 'unassigned_discipline' | 'included'>('all');
  const [reviewItems, setReviewItems] = useState<any[]>([]);
  const [loadingReview, setLoadingReview] = useState(false);

  // Bundle & PDF document download options
  const [uploadWordCap, setUploadWordCap] = useState(6000);
  const [uploadBatchSize, setUploadBatchSize] = useState(25);
  const [pdfScope, setPdfScope] = useState<'included' | 'all_downloaded'>('included');
  const [exportingBundleId, setExportingBundleId] = useState<number | null>(null);
  const [downloadingPdfsId, setDownloadingPdfsId] = useState<number | 'ALL' | null>(null);
  const [downloadingSingleDocId, setDownloadingSingleDocId] = useState<number | null>(null);
  const [retryingId, setRetryingId] = useState<number | null>(null);

  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadAll = async (selectFirst = false) => {
    try {
      const [presetRes, campList] = await Promise.all([
        apiRequest<any>('/api/campaigns/presets'),
        apiRequest<any[]>('/api/campaigns'),
      ]);
      const pList = presetRes.kenyan_repositories || [];
      const cList = presetRes.custom_repositories || [];
      setPresets(pList);
      setCustomRepos(cList);
      const nextScopes: Record<string, { community_external_ids: string[]; collection_external_ids: string[] }> = {};
      for (const item of [...pList, ...cList]) {
        if (item.repository_id && ((item.selected_community_external_ids || []).length > 0 || (item.selected_collection_external_ids || []).length > 0)) {
          nextScopes[String(item.repository_id)] = {
            community_external_ids: item.selected_community_external_ids || [],
            collection_external_ids: item.selected_collection_external_ids || [],
          };
        }
      }
      setScopesByRepoId((prev) => ({ ...prev, ...nextScopes }));
      setCampaigns(campList || []);
      if (selectedCampaign) {
        const refreshed = (campList || []).find((c) => c.id === selectedCampaign.id) || null;
        setSelectedCampaign(refreshed);
      } else if (selectFirst && campList && campList.length > 0) {
        setSelectedCampaign(campList[0]);
      }
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadAll(true);
  }, []);

  const loadReviewQueue = async (campId: number, kind = reviewKind) => {
    setLoadingReview(true);
    try {
      const res = await apiRequest<any>(`/api/campaigns/${campId}/review-queue?kind=${kind}&limit=100`);
      setReviewItems(res.items || []);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoadingReview(false);
    }
  };

  useEffect(() => {
    if (selectedCampaign && activeTab === 'review') {
      loadReviewQueue(selectedCampaign.id, reviewKind);
    }
  }, [selectedCampaign?.id, activeTab, reviewKind]);

  const applyTargetPreset = (n: number) => {
    setTargetTotal(n);
    const perDisc = Math.floor(n / 4);
    setDiscQuotas({
      'Computing & Engineering': perDisc,
      'Natural & Health Sciences': perDisc,
      'Business & Economics': perDisc,
      'Humanities, Education & Social Sciences': n - perDisc * 3,
    });
    const m = Math.round(n * 0.55);
    const p = Math.round(n * 0.25);
    setTypeQuotas({
      'Undergraduate Project': Math.max(0, n - m - p),
      "Master's Thesis": m,
      'Doctoral Dissertation': p,
    });
  };

  const runHealthCheck = async (keys?: string[]) => {
    setError(null);
    const tag = keys && keys.length === 1 ? keys[0] : 'ALL';
    setCheckingHealth(tag);
    try {
      const body: any = {};
      if (keys && keys.length > 0) {
        body.urls = keys.map((k) => {
          const p = presets.find((x) => x.key === k);
          return (urlOverrides[k] || p?.url || '').trim();
        }).filter(Boolean);
      }
      const res = await apiRequest<any>('/api/campaigns/health-check', {
        method: 'POST',
        body: JSON.stringify(keys && keys.length > 0 ? { keys } : {}),
      });
      const nextMap = { ...healthMap };
      for (const r of res.results || []) {
        if (r.key) nextMap[r.key] = r;
      }
      setHealthMap(nextMap);
      setStatusBanner(`Connection health check completed for ${res.checked} Kenyan repository endpoint(s).`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCheckingHealth(null);
    }
  };

  const handleRepairCanonical = async () => {
    setError(null);
    setRepairing(true);
    try {
      const res = await apiRequest<any>('/api/campaigns/repair-canonical', { method: 'POST' });
      setStatusBanner(
        `Canonical repair complete: ${res.repositories_updated} repositories & ${res.institutions_updated} institutions normalized, ${res.submissions_flagged_non_academic} administrative URLs flagged (zero records deleted).`
      );
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setRepairing(false);
    }
  };

  const handleCreateCampaign = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCreating(true);
    try {
      const created = await apiRequest<any>('/api/campaigns', {
        method: 'POST',
        body: JSON.stringify({
          name: name.trim(),
          description: description.trim() || null,
          min_year: minYear,
          max_year: maxYear,
          target_total_docs: targetTotal,
          max_institution_share: maxInstShare,
          language: 'en',
          min_body_words: minBodyWords,
          min_extraction_quality: minQuality,
          preset_keys: selectedKeys,
          repository_ids: selectedCustomRepoIds,
          url_overrides: urlOverrides,
          selected_scopes_by_repo: scopesByRepoId,
          discipline_quotas: discQuotas,
          doc_type_quotas: typeQuotas,
          auto_start: true,
          polite_delay_seconds: politeDelay,
        }),
      });
      setStatusBanner(
        `Thesis Harvest Campaign "${created.name}" launched across ${selectedKeys.length + selectedCustomRepoIds.length} selected university repositories.`
      );
      await loadAll(false);
      setSelectedCampaign(created);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleDownloadThesisBundle = async (camp: any, forceRebuild = false) => {
    setError(null);
    setExportingBundleId(camp.id);
    try {
      if (!forceRebuild && camp.has_thesis_bundle) {
        const cached = await apiRequest<any>(`/api/campaigns/${camp.id}/bundle-download-link`);
        triggerBrowserDownload(cached.download_url, cached.filename);
        setStatusBanner(
          `Streaming cached MSc Thesis Bundle (${formatBytes(cached.bundle_zip_size_bytes)}) directly to your drive.`
        );
        return;
      }
      const res = await apiRequest<any>(`/api/campaigns/${camp.id}/export-thesis-bundle`, {
        method: 'POST',
        body: JSON.stringify({
          upload_word_cap: uploadWordCap,
          upload_batch_size: uploadBatchSize,
        }),
      });
      triggerBrowserDownload(res.download_url, res.filename);
      setStatusBanner(
        `Built & streaming MSc Thesis Bundle (${res.total_included} INCLUDED / ${res.total_discovered} total, ${formatBytes(res.bundle_zip_size_bytes)}) directly to your drive.`
      );
      await loadAll(false);
    } catch (err: any) {
      setError(`Thesis bundle export failed: ${err.message}`);
    } finally {
      setExportingBundleId(null);
    }
  };

  const handleDownloadCampaignPdfs = async (camp: any) => {
    setError(null);
    setDownloadingPdfsId(camp.id);
    try {
      const res = await apiRequest<any>(`/api/campaigns/${camp.id}/download-documents-ticket`, {
        method: 'POST',
        body: JSON.stringify({ scope: pdfScope }),
      });
      triggerBrowserDownload(res.download_url, res.filename);
      setStatusBanner(
        `Streaming ${res.file_count.toLocaleString()} harvested PDF(s) (${formatBytes(res.estimated_zip_bytes)}) from "${camp.name}" directly to your drive — check your browser Downloads bar for live progress.`
      );
    } catch (err: any) {
      setError(`Campaign document download failed: ${err.message}`);
    } finally {
      setDownloadingPdfsId(null);
    }
  };

  const handleDownloadAllCampaignsPdfs = async () => {
    setError(null);
    setDownloadingPdfsId('ALL');
    try {
      const res = await apiRequest<any>('/api/campaigns/download-all-documents-ticket', {
        method: 'POST',
        body: JSON.stringify({ scope: pdfScope }),
      });
      triggerBrowserDownload(res.download_url, res.filename);
      setStatusBanner(
        `Streaming ${res.file_count.toLocaleString()} harvested campaign document(s) (${formatBytes(res.estimated_zip_bytes)}) directly to your drive via ZIP64 streaming.`
      );
    } catch (err: any) {
      setError(`All-campaigns download failed: ${err.message}`);
    } finally {
      setDownloadingPdfsId(null);
    }
  };

  const handleDownloadCampaignFeaturesCsv = async (camp: any) => {
    setError(null);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({
          campaign_id: camp.id,
          included_only: pdfScope === 'included',
          extracted_only: false,
        }),
      });
      triggerBrowserDownload(link.download_url, link.filename);
      setStatusBanner(
        `Streaming Thesis Features + 5 AI Detectors CSV for "${camp.name}" (${link.row_count} docs x ${link.column_count} cols).`
      );
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleDownloadReviewPdf = async (docFileId: number) => {
    setError(null);
    setDownloadingSingleDocId(docFileId);
    try {
      const tok = await downloadSingleDocumentStream(docFileId);
      setStatusBanner(`Streaming "${tok.filename}" (${formatBytes(tok.size_bytes)}) directly to your drive.`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDownloadingSingleDocId(null);
    }
  };

  const handleRetryFailed = async (camp: any) => {
    setError(null);
    setRetryingId(camp.id);
    try {
      const res = await apiRequest<any>(`/api/campaigns/${camp.id}/retry-failed?limit=100`, { method: 'POST' });
      setStatusBanner(
        `Retry queue finished: retried=${res.retried}, recovered=${res.recovered_downloads}, newly admitted=${res.newly_admitted}, still failed=${res.still_failed}.`
      );
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setRetryingId(null);
    }
  };

  const handleAdjudicate = async (subId: number, updates: Record<string, any>) => {
    try {
      await apiRequest(`/api/campaigns/adjudicate/${subId}`, {
        method: 'PATCH',
        body: JSON.stringify(updates),
      });
      setStatusBanner(`Updated submission #${subId} provenance/covariates.`);
      if (selectedCampaign) loadReviewQueue(selectedCampaign.id, reviewKind);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const toggleKey = (key: string) => {
    setSelectedKeys((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));
  };

  const toggleCustomRepo = (id: number) => {
    setSelectedCustomRepoIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleAddSingleRepo = async () => {
    if (!newRepoUrl.trim()) {
      setError('Enter a valid university repository URL.');
      return;
    }
    setAddingRepo(true);
    setError(null);
    try {
      const res = await apiRequest<any>('/api/campaigns/add-repository', {
        method: 'POST',
        body: JSON.stringify({
          url: newRepoUrl.trim(),
          university_name: newRepoUniv.trim() || null,
          country: newRepoCountry.trim() || 'KE',
          probe_live: true,
        }),
      });
      const rid = res.repository?.repository_id;
      if (rid) {
        setSelectedCustomRepoIds((prev) => (prev.includes(rid) ? prev : [...prev, rid]));
      }
      setNewRepoUniv('');
      setNewRepoUrl('');
      setShowAddRepoForm(false);
      setStatusBanner(
        `${res.created ? 'Registered' : 'Reused existing'} university repository: ${res.repository?.institution_canonical} (${res.repository?.url}). Click "Communities" to choose specific thesis collections.`
      );
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setAddingRepo(false);
    }
  };

  const handleUploadReposCsv = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setImportingReposCsv(true);
    setError(null);
    try {
      const form = new FormData();
      form.append('file', file);
      const token = getToken();
      const resp = await fetch(`${API_BASE}/api/campaigns/import-repositories-csv?probe_live=false`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `CSV import failed (${resp.status})`);
      const newIds: number[] = [...(data.imported || []), ...(data.reused || [])]
        .map((r: any) => Number(r.repository_id))
        .filter((x: number) => Number.isFinite(x) && x > 0);
      setSelectedCustomRepoIds((prev) => Array.from(new Set([...prev, ...newIds])));
      setStatusBanner(
        `Uploaded "${file.name}": ${data.imported_count} new university repository URL(s) added, ${data.reused_count} already registered${
          data.error_count > 0 ? `, ${data.error_count} skipped` : ''
        }.`
      );
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setImportingReposCsv(false);
    }
  };

  const handleDownloadCsvTemplate = () => {
    const token = getToken();
    fetch(`${API_BASE}/api/campaigns/repositories-csv-template`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((r) => r.blob())
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'university_repositories_template.csv';
        a.click();
        URL.revokeObjectURL(url);
      })
      .catch((err) => setError(err.message));
  };

  const openCommunityExplorer = async (opts: { repository_id?: number | null; preset_key?: string; url?: string; refresh?: boolean }) => {
    setError(null);
    setLoadingExplore(true);
    setExploreSearch('');
    setExploreModal({ loading: true, repository_name: opts.url || opts.preset_key || 'Repository' });
    try {
      const tree = await apiRequest<any>('/api/campaigns/repositories/explore-communities', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: opts.repository_id || null,
          preset_key: opts.preset_key || null,
          url: opts.url || null,
          refresh: Boolean(opts.refresh),
        }),
      });
      setExploreModal(tree);
      const saved = scopesByRepoId[String(tree.repository_id)];
      setDraftCommIds(new Set(saved?.community_external_ids || tree.selected_community_external_ids || []));
      setDraftCollIds(new Set(saved?.collection_external_ids || tree.selected_collection_external_ids || []));
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
      setExploreModal(null);
    } finally {
      setLoadingExplore(false);
    }
  };

  const toggleDraftComm = (extId: string) => {
    setDraftCommIds((prev) => {
      const next = new Set(prev);
      if (next.has(extId)) next.delete(extId);
      else next.add(extId);
      return next;
    });
  };

  const toggleDraftColl = (extId: string) => {
    setDraftCollIds((prev) => {
      const next = new Set(prev);
      if (next.has(extId)) next.delete(extId);
      else next.add(extId);
      return next;
    });
  };

  const handleSelectThesesOnlyInExplorer = () => {
    if (!exploreModal) return;
    const kw = /(thesis|theses|dissertation|postgraduate|graduate|masters|doctoral|phd|research project|school of|faculty of|college of)/i;
    const nextComms = new Set<string>();
    const nextColls = new Set<string>();
    const walk = (nodes: any[]) => {
      for (const n of nodes || []) {
        if (kw.test(n.name || '')) nextComms.add(n.external_id);
        for (const col of n.collections || []) {
          if (kw.test(col.name || '')) nextColls.add(col.external_id);
        }
        walk(n.subcommunities || []);
      }
    };
    walk(exploreModal.communities || []);
    for (const oc of exploreModal.orphan_collections || []) {
      if (kw.test(oc.name || '')) nextColls.add(oc.external_id);
    }
    setDraftCommIds(nextComms);
    setDraftCollIds(nextColls);
  };

  const handleSaveCommunityScope = async () => {
    if (!exploreModal?.repository_id) return;
    setSavingScope(true);
    setError(null);
    try {
      const commArr = Array.from(draftCommIds);
      const collArr = Array.from(draftCollIds);
      await apiRequest(`/api/campaigns/repositories/${exploreModal.repository_id}/selected-communities`, {
        method: 'PUT',
        body: JSON.stringify({
          community_external_ids: commArr,
          collection_external_ids: collArr,
        }),
      });
      setScopesByRepoId((prev) => ({
        ...prev,
        [String(exploreModal.repository_id)]: {
          community_external_ids: commArr,
          collection_external_ids: collArr,
        },
      }));
      setStatusBanner(
        `Saved community/collection scope for ${exploreModal.institution_canonical}: ${commArr.length} community(ies) and ${collArr.length} collection(s) selected.`
      );
      setExploreModal(null);
      await loadAll(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingScope(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            MSc Thesis Harvest Campaigns (Kenya Pre-2021 Corpus)
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Configure stratified Discipline &times; Degree Level quotas across 8 Kenyan open-access repositories, enforce dual-date provenance &amp; DPA 2019 PII scrubbing, and export Turnitin/DrillBit + Pipeline-ready bundles.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={downloadingPdfsId === 'ALL' || campaigns.length === 0}
            onClick={handleDownloadAllCampaignsPdfs}
            className="btn-primary bg-emerald-600 hover:bg-emerald-700 text-xs"
            title="Stream all harvested original PDF documents across all campaigns straight to your drive (ZIP64, no size limit)"
          >
            {downloadingPdfsId === 'ALL' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Download className="h-3.5 w-3.5" />
            )}
            Download All Campaign Documents
          </button>
          <button type="button" disabled={repairing} onClick={handleRepairCanonical} className="btn-secondary text-xs">
            {repairing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wrench className="h-3.5 w-3.5" />}
            Repair Canonical Institutions
          </button>
          <button
            type="button"
            disabled={checkingHealth === 'ALL'}
            onClick={() => runHealthCheck()}
            className="btn-secondary text-xs"
          >
            {checkingHealth === 'ALL' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Activity className="h-3.5 w-3.5" />}
            Health-Check All 8 Kenyan Repos
          </button>
          <button type="button" onClick={() => loadAll(false)} className="btn-secondary text-xs">
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>
      </div>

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

      {/* Pre-Configured Kenyan Open-Access Repositories & Campaign Builder */}
      <form onSubmit={handleCreateCampaign} className="card p-6 space-y-6">
        <div className="flex items-center justify-between border-b border-slate-200 pb-3 dark:border-slate-800">
          <div className="flex items-center gap-2">
            <Target className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Configure Targeted MSc Thesis Harvest Campaign
            </h2>
          </div>
          <div className="flex items-center gap-1.5 text-xs">
            <span className="text-slate-500">Target Preset:</span>
            {[200, 400, 600].map((n) => (
              <button
                key={n}
                type="button"
                onClick={() => applyTargetPreset(n)}
                className={`rounded px-2.5 py-1 font-mono font-semibold ${
                  targetTotal === n
                    ? 'bg-brand-600 text-white'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                {n} docs
              </button>
            ))}
          </div>
        </div>

        {/* Core Parameters */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-6">
          <div className="lg:col-span-2">
            <label className="mb-1 block text-xs font-medium">Campaign Name</label>
            <input type="text" required value={name} onChange={(e) => setName(e.target.value)} className="input-field text-xs" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Min Year</label>
            <input type="number" min={1960} max={2020} value={minYear} onChange={(e) => setMinYear(Number(e.target.value))} className="input-field font-mono text-xs" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Max Year (Strict Pre-AI)</label>
            <input type="number" min={1960} max={2020} value={maxYear} onChange={(e) => setMaxYear(Number(e.target.value))} className="input-field font-mono text-xs" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Min Body Words</label>
            <input type="number" min={300} max={5000} value={minBodyWords} onChange={(e) => setMinBodyWords(Number(e.target.value))} className="input-field font-mono text-xs" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Min Quality / Max Inst Share</label>
            <div className="grid grid-cols-2 gap-1.5">
              <input type="number" step="0.05" min={0.3} max={0.99} value={minQuality} onChange={(e) => setMinQuality(Number(e.target.value))} className="input-field font-mono text-xs" title="Minimum extraction quality (default 0.75)" />
              <input type="number" step="0.05" min={0.1} max={1.0} value={maxInstShare} onChange={(e) => setMaxInstShare(Number(e.target.value))} className="input-field font-mono text-xs" title="Max share from any single university (default 0.40)" />
            </div>
          </div>
        </div>

        {/* Pre-Configured + Custom University Repositories Table with CSV Upload & Community Explorer */}
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                University Repositories ({selectedKeys.length + selectedCustomRepoIds.length} Selected: {selectedKeys.length}/{presets.length} Presets + {selectedCustomRepoIds.length}/{customRepos.length} Added)
              </h3>
              <p className="text-[11px] text-slate-500">
                Add any university repository URL, upload a CSV of URLs, or click <strong>Explore Communities</strong> to select specific thesis collections instead of blind full-site scanning.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setShowAddRepoForm((v) => !v)}
                className="btn-secondary px-2.5 py-1.5 text-xs"
              >
                <Plus className="h-3.5 w-3.5" />
                Add University URL
              </button>
              <input
                ref={csvRepoInputRef}
                type="file"
                accept=".csv,.txt"
                onChange={handleUploadReposCsv}
                className="hidden"
              />
              <button
                type="button"
                disabled={importingReposCsv}
                onClick={() => csvRepoInputRef.current?.click()}
                className="btn-secondary px-2.5 py-1.5 text-xs"
              >
                {importingReposCsv ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                {importingReposCsv ? 'Importing CSV...' : 'Upload University URLs CSV'}
              </button>
              <button
                type="button"
                onClick={handleDownloadCsvTemplate}
                className="text-[11px] font-medium text-brand-600 underline hover:text-brand-700"
              >
                CSV Template
              </button>
            </div>
          </div>

          {showAddRepoForm && (
            <div className="grid grid-cols-1 gap-2.5 rounded-lg border border-brand-200 bg-brand-50/40 p-3 sm:grid-cols-4 dark:border-brand-900 dark:bg-brand-950/20">
              <input
                type="text"
                placeholder="University Name (e.g. Riara University)"
                value={newRepoUniv}
                onChange={(e) => setNewRepoUniv(e.target.value)}
                className="input-field text-xs"
              />
              <input
                type="url"
                placeholder="Repository URL (e.g. https://erepo.usiu.ac.ke)"
                value={newRepoUrl}
                onChange={(e) => setNewRepoUrl(e.target.value)}
                className="input-field font-mono text-xs sm:col-span-2"
              />
              <div className="flex gap-2">
                <input
                  type="text"
                  maxLength={4}
                  placeholder="KE"
                  value={newRepoCountry}
                  onChange={(e) => setNewRepoCountry(e.target.value)}
                  className="input-field w-16 font-mono text-xs"
                />
                <button
                  type="button"
                  disabled={addingRepo}
                  onClick={handleAddSingleRepo}
                  className="btn-primary flex-1 text-xs"
                >
                  {addingRepo ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : 'Add'}
                </button>
              </div>
            </div>
          )}

          <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
            <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="w-10 px-3 py-2">Use</th>
                  <th className="px-3 py-2">Canonical University</th>
                  <th className="px-3 py-2">Repository Endpoint (Editable)</th>
                  <th className="px-3 py-2">Adapter / Scope</th>
                  <th className="px-3 py-2">Health</th>
                  <th className="px-3 py-2 text-right">Communities &amp; Test</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {presets.map((p) => {
                  const hc = healthMap[p.key];
                  const savedScope = p.repository_id ? scopesByRepoId[String(p.repository_id)] : undefined;
                  const scopedCount =
                    (savedScope?.community_external_ids?.length || p.selected_community_external_ids?.length || 0) +
                    (savedScope?.collection_external_ids?.length || p.selected_collection_external_ids?.length || 0);
                  return (
                    <tr key={p.key} className="hover:bg-slate-50 dark:hover:bg-slate-900/40">
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          checked={selectedKeys.includes(p.key)}
                          onChange={() => toggleKey(p.key)}
                          className="rounded border-slate-300 text-brand-600"
                        />
                      </td>
                      <td className="px-3 py-2 font-medium text-slate-900 dark:text-white">
                        {p.institution_canonical}
                        <span className="ml-1.5 font-mono text-[10px] text-slate-400">({p.short_name})</span>
                      </td>
                      <td className="px-3 py-2">
                        <input
                          type="text"
                          value={urlOverrides[p.key] ?? p.url}
                          onChange={(e) => setUrlOverrides({ ...urlOverrides, [p.key]: e.target.value })}
                          className="input-field py-1 font-mono text-[11px]"
                        />
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                        <div>
                          {hc?.platform_type || p.platform_detected || p.platform_hint}
                          {hc?.oai_pmh_ok ? ' + OAI-PMH' : ''}
                        </div>
                        {scopedCount > 0 ? (
                          <span className="inline-block mt-0.5 rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200">
                            {scopedCount} community/coll selected
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-400">All communities</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-[11px]">
                        {hc ? (
                          hc.reachable ? (
                            <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                              <CheckCircle2 className="h-3 w-3" />
                              OK ({hc.latency_ms}ms)
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded bg-red-50 px-2 py-0.5 font-semibold text-red-700 dark:bg-red-950/60 dark:text-red-300">
                              <AlertTriangle className="h-3 w-3" />
                              Unreachable
                            </span>
                          )
                        ) : (
                          <span className="text-slate-400">Not checked</span>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              openCommunityExplorer({
                                repository_id: p.repository_id,
                                preset_key: p.key,
                                url: urlOverrides[p.key] ?? p.url,
                              })
                            }
                            className="rounded border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950/50 dark:text-indigo-200 inline-flex items-center gap-1"
                            title="Explore & choose specific communities/collections to pull from this university"
                          >
                            <FolderTree className="h-3 w-3" />
                            Communities
                          </button>
                          <button
                            type="button"
                            disabled={checkingHealth === p.key}
                            onClick={() => runHealthCheck([p.key])}
                            className="btn-secondary px-2 py-1 text-[11px]"
                          >
                            {checkingHealth === p.key ? <Loader2 className="h-3 w-3 animate-spin" /> : 'Test'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {customRepos.map((cr) => {
                  const savedScope = scopesByRepoId[String(cr.repository_id)];
                  const scopedCount =
                    (savedScope?.community_external_ids?.length || cr.selected_community_external_ids?.length || 0) +
                    (savedScope?.collection_external_ids?.length || cr.selected_collection_external_ids?.length || 0);
                  return (
                    <tr key={cr.key} className="bg-brand-50/20 hover:bg-slate-50 dark:bg-brand-950/10 dark:hover:bg-slate-900/40">
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          checked={selectedCustomRepoIds.includes(cr.repository_id)}
                          onChange={() => toggleCustomRepo(cr.repository_id)}
                          className="rounded border-slate-300 text-brand-600"
                        />
                      </td>
                      <td className="px-3 py-2 font-medium text-slate-900 dark:text-white">
                        {cr.institution_canonical}
                        <span className="ml-1.5 rounded bg-brand-100 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-brand-800 dark:bg-brand-900 dark:text-brand-200">
                          ADDED
                        </span>
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-600 dark:text-slate-300">
                        {cr.url}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                        <div>{cr.platform_detected || 'dspace'}</div>
                        {scopedCount > 0 ? (
                          <span className="inline-block mt-0.5 rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200">
                            {scopedCount} community/coll selected
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-400">All communities</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-[11px] text-slate-400">
                        Registered
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={() => openCommunityExplorer({ repository_id: cr.repository_id, url: cr.url })}
                          className="rounded border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950/50 dark:text-indigo-200 inline-flex items-center gap-1"
                        >
                          <FolderTree className="h-3 w-3" />
                          Communities
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Stratified Quota Matrix (4 Disciplines & 3 Degree Levels) */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800 space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              4 Academic Discipline Quotas (Auto-Stop When Full)
            </h3>
            {DISCIPLINES.map((d) => (
              <div key={d} className="flex items-center justify-between gap-3 text-xs">
                <span className="text-slate-700 dark:text-slate-300">{d}</span>
                <input
                  type="number"
                  min={0}
                  value={discQuotas[d] ?? 0}
                  onChange={(e) => setDiscQuotas({ ...discQuotas, [d]: Number(e.target.value) })}
                  className="input-field w-24 py-1 text-right font-mono text-xs"
                />
              </div>
            ))}
          </div>
          <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800 space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              3 Document Level Quotas &amp; Polite Delay
            </h3>
            {DOC_TYPES.map((dt) => (
              <div key={dt} className="flex items-center justify-between gap-3 text-xs">
                <span className="text-slate-700 dark:text-slate-300">{dt}</span>
                <input
                  type="number"
                  min={0}
                  value={typeQuotas[dt] ?? 0}
                  onChange={(e) => setTypeQuotas({ ...typeQuotas, [dt]: Number(e.target.value) })}
                  className="input-field w-24 py-1 text-right font-mono text-xs"
                />
              </div>
            ))}
            <div className="flex items-center justify-between gap-3 border-t border-slate-100 pt-2 text-xs dark:border-slate-800">
              <span className="text-slate-500">Polite Delay Between Requests (1.5–3.0s)</span>
              <input
                type="number"
                step="0.5"
                min={0.5}
                max={10}
                value={politeDelay}
                onChange={(e) => setPoliteDelay(Number(e.target.value))}
                className="input-field w-24 py-1 text-right font-mono text-xs"
              />
            </div>
          </div>
        </div>

        <div className="flex justify-end">
          <button type="submit" disabled={creating || (selectedKeys.length === 0 && selectedCustomRepoIds.length === 0)} className="btn-primary">
            {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {creating ? 'Launching Stratified Campaign...' : `Launch Campaign (${targetTotal} Target Docs, ${minYear}–${maxYear})`}
          </button>
        </div>
      </form>

      {/* Active & Past Campaigns Table */}
      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Thesis Harvest Campaigns ({campaigns.length})
          </h2>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <label className="inline-flex items-center gap-1.5 text-slate-500">
              <span>PDF Scope:</span>
              <select
                value={pdfScope}
                onChange={(e) => setPdfScope(e.target.value as 'included' | 'all_downloaded')}
                className="input-field py-0.5 text-xs"
              >
                <option value="included">Included Verified PDFs</option>
                <option value="all_downloaded">All Downloaded Campaign PDFs</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1.5 text-slate-500">
              <span>Upload Word Cap:</span>
              <select value={uploadWordCap} onChange={(e) => setUploadWordCap(Number(e.target.value))} className="input-field py-0.5 text-xs">
                <option value={6000}>6,000 words (sentence trim)</option>
                <option value={3000}>3,000 words (sentence trim)</option>
                <option value={0}>Full View A Text</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1.5 text-slate-500">
              <span>Batch Size:</span>
              <select value={uploadBatchSize} onChange={(e) => setUploadBatchSize(Number(e.target.value))} className="input-field py-0.5 text-xs">
                <option value={25}>25 files/ZIP</option>
                <option value={50}>50 files/ZIP</option>
              </select>
            </label>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
            <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
              <tr>
                <th className="px-5 py-3">Campaign</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Date Cohort</th>
                <th className="px-4 py-3">Admitted / Target</th>
                <th className="px-4 py-3 text-right">Actions &amp; MSc Thesis Bundle</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {campaigns.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-5 py-8 text-center text-slate-400">
                    No thesis campaigns launched yet. Configure your quotas above and launch a targeted pre-2021 harvest.
                  </td>
                </tr>
              ) : (
                campaigns.map((c) => {
                  const snap = c.progress_snapshot || {};
                  const admitted = snap.admitted_total ?? c.screening_funnel?.funnel_counts?.final_admitted_n ?? 0;
                  const pdfCount = pdfScope === 'included' ? (c.included_pdf_count ?? 0) : (c.all_downloaded_pdf_count ?? 0);
                  const pdfBytes = pdfScope === 'included' ? (c.included_pdf_bytes ?? 0) : (c.all_downloaded_pdf_bytes ?? 0);
                  return (
                    <tr
                      key={c.id}
                      onClick={() => setSelectedCampaign(c)}
                      className={`cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40 ${
                        selectedCampaign?.id === c.id ? 'bg-brand-50/50 dark:bg-brand-950/30' : ''
                      }`}
                    >
                      <td className="px-5 py-3">
                        <div className="font-semibold text-slate-900 dark:text-white">{c.name}</div>
                        <div className="text-[11px] text-slate-500">
                          {c.repository_ids?.length || 0} repos · min {c.min_body_words}w · qual &ge; {c.min_extraction_quality}
                          {c.all_downloaded_pdf_count > 0 && (
                            <> · {c.included_pdf_count} verified / {c.all_downloaded_pdf_count} total PDFs ({formatBytes(c.all_downloaded_pdf_bytes)})</>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3"><StatusBadge status={c.status} /></td>
                      <td className="px-4 py-3 font-mono">{c.min_year}–{c.max_year} ({c.language.toUpperCase()})</td>
                      <td className="px-4 py-3 font-mono">
                        <span className="font-bold text-brand-700 dark:text-brand-300">{admitted}</span> / {c.target_total_docs}
                      </td>
                      <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                          <button
                            type="button"
                            disabled={downloadingPdfsId === c.id || (c.all_downloaded_pdf_count ?? 0) === 0}
                            onClick={() => handleDownloadCampaignPdfs(c)}
                            className="btn-primary bg-emerald-600 hover:bg-emerald-700 px-2.5 py-1 text-[11px]"
                            title="Stream all harvested original PDF documents for this campaign directly to your drive (ZIP64, no size limit)"
                          >
                            {downloadingPdfsId === c.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Download className="h-3.5 w-3.5" />
                            )}
                            Download PDFs ({pdfCount > 0 ? `${pdfCount} · ${formatBytes(pdfBytes)}` : c.all_downloaded_pdf_count ?? 0})
                          </button>
                          <button
                            type="button"
                            disabled={exportingBundleId === c.id}
                            onClick={() => handleDownloadThesisBundle(c, false)}
                            className="btn-primary px-2.5 py-1 text-[11px]"
                            title="Download Turnitin/DrillBit DOCX + View A + corpus_metadata.csv + screening_funnel.json + commercial template ZIP"
                          >
                            {exportingBundleId === c.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderArchive className="h-3.5 w-3.5" />}
                            MSc Thesis Bundle ZIP{c.has_thesis_bundle && c.thesis_bundle_size_bytes > 0 ? ` (${formatBytes(c.thesis_bundle_size_bytes)})` : ''}
                          </button>
                          {c.has_thesis_bundle && (
                            <button
                              type="button"
                              disabled={exportingBundleId === c.id}
                              onClick={() => handleDownloadThesisBundle(c, true)}
                              className="btn-secondary px-2 py-1 text-[11px]"
                              title="Rebuild MSc Thesis Bundle with current Word Cap / Batch Size settings"
                            >
                              <RefreshCw className={`h-3.5 w-3.5 ${exportingBundleId === c.id ? 'animate-spin' : ''}`} />
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={(c.all_downloaded_pdf_count ?? 0) === 0}
                            onClick={() => handleDownloadCampaignFeaturesCsv(c)}
                            className="btn-secondary px-2 py-1 text-[11px]"
                            title="Download Thesis Features + 5 AI Detectors CSV (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks) for this campaign"
                          >
                            Features CSV
                          </button>
                          <button
                            type="button"
                            disabled={retryingId === c.id}
                            onClick={() => handleRetryFailed(c)}
                            className="btn-secondary px-2 py-1 text-[11px]"
                            title="Retry failed/missing PDF downloads without re-scraping metadata"
                          >
                            <RotateCw className={`h-3.5 w-3.5 ${retryingId === c.id ? 'animate-spin' : ''}`} />
                            Retry Failed
                          </button>
                          {c.status === 'running' ? (
                            <button
                              type="button"
                              onClick={() => apiRequest(`/api/campaigns/${c.id}/pause`, { method: 'POST' }).then(() => loadAll(false))}
                              className="btn-secondary px-2 py-1 text-[11px]"
                            >
                              <Pause className="h-3.5 w-3.5" />
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => apiRequest(`/api/campaigns/${c.id}/start`, { method: 'POST' }).then(() => loadAll(false))}
                              className="btn-secondary px-2 py-1 text-[11px]"
                            >
                              <Play className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Selected Campaign Details: Live Quotas, Screening Funnel & Adjudication Review Queue */}
      {selectedCampaign && (
        <div className="card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-brand-600" />
              <h3 className="text-sm font-semibold">{selectedCampaign.name}</h3>
              <StatusBadge status={selectedCampaign.status} />
            </div>
            <div className="flex gap-1.5 text-xs">
              {[
                ['quotas', 'Stratified Quotas'],
                ['funnel', 'Table 4.1 Screening Funnel'],
                ['review', 'Date Conflicts & Discipline Override'],
              ].map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setActiveTab(key as any)}
                  className={`rounded-md px-3 py-1.5 font-medium ${
                    activeTab === key
                      ? 'bg-brand-600 text-white'
                      : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {activeTab === 'quotas' && (
            <div className="grid grid-cols-1 gap-6 p-5 lg:grid-cols-2">
              <div className="space-y-3">
                <h4 className="text-xs font-semibold uppercase text-slate-500">Discipline Strata Progress</h4>
                {DISCIPLINES.map((d) => {
                  const q = (selectedCampaign.quotas || []).find((x: any) => x.dimension === 'discipline' && x.bucket_key === d);
                  const cur = q?.current_count ?? selectedCampaign.progress_snapshot?.admitted_by_discipline?.[d] ?? 0;
                  const tgt = q?.target_count ?? selectedCampaign.discipline_quotas?.[d] ?? 0;
                  const pct = tgt > 0 ? Math.min(100, Math.round((cur / tgt) * 100)) : 0;
                  return (
                    <div key={d} className="space-y-1 text-xs">
                      <div className="flex justify-between">
                        <span className="font-medium">{d}</span>
                        <span className="font-mono">{cur} / {tgt} ({pct}%)</span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div className="h-full bg-brand-600" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
              <div className="space-y-3">
                <h4 className="text-xs font-semibold uppercase text-slate-500">Document Level &amp; Institution Cap Progress</h4>
                {DOC_TYPES.map((dt) => {
                  const q = (selectedCampaign.quotas || []).find((x: any) => x.dimension === 'doc_type' && x.bucket_key === dt);
                  const cur = q?.current_count ?? selectedCampaign.progress_snapshot?.admitted_by_doc_type?.[dt] ?? 0;
                  const tgt = q?.target_count ?? selectedCampaign.doc_type_quotas?.[dt] ?? 0;
                  const pct = tgt > 0 ? Math.min(100, Math.round((cur / tgt) * 100)) : 0;
                  return (
                    <div key={dt} className="space-y-1 text-xs">
                      <div className="flex justify-between">
                        <span className="font-medium">{dt}</span>
                        <span className="font-mono">{cur} / {tgt} ({pct}%)</span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div className="h-full bg-emerald-600" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {activeTab === 'funnel' && (
            <div className="p-5 space-y-4">
              {selectedCampaign.screening_funnel?.funnel_stages ? (
                <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-4 py-2.5">Chapter 4 Table 4.1 Screening Stage</th>
                        <th className="px-4 py-2.5 text-right">Count</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {selectedCampaign.screening_funnel.funnel_stages.map((st: any) => (
                        <tr
                          key={st.stage_key}
                          className={st.stage_key === 'final_admitted_n' ? 'bg-emerald-50/70 font-bold dark:bg-emerald-950/30' : ''}
                        >
                          <td className="px-4 py-2">{st.stage_label}</td>
                          <td className="px-4 py-2 text-right font-mono">{st.count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="text-xs text-slate-400">
                  Click &quot;MSc Thesis Bundle ZIP&quot; on this campaign to compute and export the full Table 4.1 screening funnel.
                </div>
              )}
            </div>
          )}

          {activeTab === 'review' && (
            <div className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex gap-1.5">
                  {[
                    ['all', 'Needs Adjudication'],
                    ['date_conflict', 'Date Conflicts (>2 yr)'],
                    ['unassigned_discipline', 'Unassigned Discipline'],
                    ['included', 'Included Corpus'],
                  ].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setReviewKind(k as any)}
                      className={`rounded px-2.5 py-1 font-medium ${
                        reviewKind === k
                          ? 'bg-brand-600 text-white'
                          : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <span className="font-mono text-slate-500">{reviewItems.length} item(s)</span>
              </div>

              {loadingReview ? (
                <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin" /> Loading review queue...
                </div>
              ) : (
                <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-3 py-2">Document &amp; Institution</th>
                        <th className="px-3 py-2">Dates (Repo / PDF / Verified)</th>
                        <th className="px-3 py-2">Discipline Override</th>
                        <th className="px-3 py-2">Degree Level</th>
                        <th className="px-3 py-2 text-right">Adjudicate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {reviewItems.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="px-4 py-8 text-center text-slate-400">
                            No items in this review queue.
                          </td>
                        </tr>
                      ) : (
                        reviewItems.map((it) => (
                          <tr key={it.submission_id}>
                            <td className="max-w-xs px-3 py-2">
                              <div className="line-clamp-2 font-medium text-slate-900 dark:text-white">{it.title}</div>
                              <div className="text-[10px] text-slate-500">
                                {it.institution} · {it.author_pseudonym_id || '—'} · {it.word_count ?? '—'}w
                                {it.submission_url && (
                                  <a href={it.submission_url} target="_blank" rel="noreferrer" className="ml-1.5 inline-flex text-brand-600 hover:underline">
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                )}
                              </div>
                            </td>
                            <td className="px-3 py-2 font-mono text-[11px]">
                              <div>Repo: {it.repo_year ?? '—'} · PDF: {it.internal_pdf_year ?? '—'}</div>
                              <div className="text-[10px] text-slate-500">
                                Verified: <b>{it.year_verified ?? '—'}</b> ({it.provenance_status || 'PENDING'})
                              </div>
                            </td>
                            <td className="px-3 py-2">
                              <select
                                value={it.discipline_stratum || 'Unassigned'}
                                onChange={(e) => handleAdjudicate(it.submission_id, { discipline_stratum: e.target.value })}
                                className="input-field py-1 text-[11px]"
                              >
                                <option value="Unassigned">Unassigned</option>
                                {DISCIPLINES.map((d) => <option key={d} value={d}>{d}</option>)}
                              </select>
                            </td>
                            <td className="px-3 py-2">
                              <select
                                value={it.doc_type_normalized || "Master's Thesis"}
                                onChange={(e) => handleAdjudicate(it.submission_id, { doc_type_normalized: e.target.value })}
                                className="input-field py-1 text-[11px]"
                              >
                                {DOC_TYPES.map((dt) => <option key={dt} value={dt}>{dt}</option>)}
                              </select>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right">
                              <div className="inline-flex items-center gap-1">
                                {it.has_local_file && it.document_file_id && (
                                  <button
                                    type="button"
                                    disabled={downloadingSingleDocId === it.document_file_id}
                                    onClick={() => handleDownloadReviewPdf(it.document_file_id)}
                                    className="btn-secondary px-2 py-1 text-[10px] text-emerald-700"
                                    title={`Download original PDF (${formatBytes(it.file_size_bytes)})`}
                                  >
                                    {downloadingSingleDocId === it.document_file_id ? (
                                      <Loader2 className="h-3 w-3 animate-spin" />
                                    ) : (
                                      <FileDown className="h-3 w-3" />
                                    )}
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() =>
                                    handleAdjudicate(it.submission_id, {
                                      provenance_status: 'VERIFIED_PRE_CUTOFF',
                                      year_verified: it.repo_year || it.internal_pdf_year || 2019,
                                      eligibility_status: 'INCLUDED',
                                    })
                                  }
                                  className="btn-secondary px-2 py-1 text-[10px] text-emerald-700"
                                >
                                  Admit
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    handleAdjudicate(it.submission_id, {
                                      eligibility_status: 'EXCLUDED',
                                      exclusion_reason: 'MANUAL_EXCLUSION',
                                    })
                                  }
                                  className="btn-secondary px-2 py-1 text-[10px] text-red-600"
                                >
                                  Exclude
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {/* Community & Collection Selective Harvesting Modal */}
      {exploreModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4">
          <div className="card flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
              <div className="min-w-0 pr-3">
                <div className="flex items-center gap-2">
                  <FolderTree className="h-4 w-4 text-indigo-600" />
                  <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                    Select Communities &amp; Collections: {exploreModal.institution_canonical || exploreModal.repository_name}
                  </h3>
                </div>
                {!exploreModal.loading && (
                  <p className="mt-0.5 text-xs text-slate-500">
                    {exploreModal.total_communities || 0} communities · {exploreModal.total_collections || 0} collections · {exploreModal.discovery_note}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-2">
                {!exploreModal.loading && (
                  <button
                    type="button"
                    disabled={loadingExplore}
                    onClick={() => openCommunityExplorer({ repository_id: exploreModal.repository_id, refresh: true })}
                    className="btn-secondary px-2.5 py-1 text-xs"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${loadingExplore ? 'animate-spin' : ''}`} />
                    Refresh Live
                  </button>
                )}
                <button type="button" onClick={() => setExploreModal(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>

            {loadingExplore ? (
              <div className="flex items-center justify-center gap-3 py-16 text-sm text-slate-500">
                <Loader2 className="h-5 w-5 animate-spin text-indigo-600" />
                Discovering repository communities &amp; collections live...
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50 px-5 py-2.5 text-xs dark:border-slate-800 dark:bg-slate-950">
                  <div className="relative flex-1 min-w-[200px]">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                    <input
                      type="text"
                      value={exploreSearch}
                      onChange={(e) => setExploreSearch(e.target.value)}
                      placeholder="Filter communities or collections (e.g. thesis, business, computing)..."
                      className="input-field py-1 pl-8 text-xs"
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handleSelectThesesOnlyInExplorer}
                      className="rounded border border-indigo-300 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-800 hover:bg-indigo-100 dark:border-indigo-700 dark:bg-indigo-950 dark:text-indigo-200"
                    >
                      Auto-Select Theses &amp; Faculties
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setDraftCommIds(new Set());
                        setDraftCollIds(new Set());
                      }}
                      className="btn-secondary px-2 py-1 text-[11px]"
                    >
                      Clear ({draftCommIds.size + draftCollIds.size})
                    </button>
                  </div>
                </div>

                <div className="flex-1 overflow-y-auto p-5 text-xs space-y-2">
                  {(exploreModal.communities || []).length === 0 && (exploreModal.orphan_collections || []).length === 0 ? (
                    <div className="rounded-lg border border-slate-200 p-6 text-center text-slate-500 dark:border-slate-800">
                      No communities or collections were returned by this repository endpoint. Leave selection empty to harvest all eligible scholarly items from this repository.
                    </div>
                  ) : (
                    <>
                      {(() => {
                        const q = exploreSearch.trim().toLowerCase();
                        const renderNode = (node: any, depth = 0): React.ReactNode => {
                          const nodeMatches = !q || (node.name || '').toLowerCase().includes(q);
                          const matchingColls = (node.collections || []).filter(
                            (col: any) => !q || nodeMatches || (col.name || '').toLowerCase().includes(q)
                          );
                          const renderedSubs = (node.subcommunities || [])
                            .map((sub: any) => renderNode(sub, depth + 1))
                            .filter(Boolean);
                          if (!nodeMatches && matchingColls.length === 0 && renderedSubs.length === 0) return null;
                          return (
                            <div key={node.external_id} style={{ marginLeft: depth * 16 }} className="rounded border border-slate-200/80 p-2.5 dark:border-slate-800 space-y-1.5">
                              <label className="flex items-center gap-2 font-semibold text-slate-900 dark:text-white cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={draftCommIds.has(node.external_id)}
                                  onChange={() => toggleDraftComm(node.external_id)}
                                  className="rounded border-slate-300 text-indigo-600"
                                />
                                <span>{node.name}</span>
                                <span className="font-mono text-[10px] font-normal text-slate-400">
                                  ({(node.collections || []).length} colls)
                                </span>
                              </label>
                              {matchingColls.length > 0 && (
                                <div className="ml-6 space-y-1 border-l border-slate-200 pl-3 dark:border-slate-800">
                                  {matchingColls.map((col: any) => (
                                    <label key={col.external_id} className="flex items-center justify-between gap-2 text-slate-700 dark:text-slate-300 cursor-pointer">
                                      <span className="inline-flex items-center gap-2">
                                        <input
                                          type="checkbox"
                                          checked={draftCollIds.has(col.external_id)}
                                          onChange={() => toggleDraftColl(col.external_id)}
                                          className="rounded border-slate-300 text-brand-600"
                                        />
                                        <span>{col.name}</span>
                                      </span>
                                      {col.item_count > 0 && (
                                        <span className="font-mono text-[10px] text-slate-400">{col.item_count} items</span>
                                      )}
                                    </label>
                                  ))}
                                </div>
                              )}
                              {renderedSubs.length > 0 && <div className="space-y-1.5 pt-1">{renderedSubs}</div>}
                            </div>
                          );
                        };
                        return (exploreModal.communities || []).map((c: any) => renderNode(c, 0));
                      })()}

                      {(exploreModal.orphan_collections || []).length > 0 && (
                        <div className="rounded border border-slate-200 p-3 dark:border-slate-800 space-y-1.5">
                          <div className="font-semibold text-slate-700 dark:text-slate-300">Standalone Collections / OAI-PMH Sets</div>
                          {(exploreModal.orphan_collections || [])
                            .filter((oc: any) => !exploreSearch.trim() || (oc.name || '').toLowerCase().includes(exploreSearch.trim().toLowerCase()))
                            .map((oc: any) => (
                              <label key={oc.external_id} className="flex items-center justify-between gap-2 text-slate-700 dark:text-slate-300 cursor-pointer">
                                <span className="inline-flex items-center gap-2">
                                  <input
                                    type="checkbox"
                                    checked={draftCollIds.has(oc.external_id)}
                                    onChange={() => toggleDraftColl(oc.external_id)}
                                    className="rounded border-slate-300 text-brand-600"
                                  />
                                  <span>{oc.name}</span>
                                </span>
                                {oc.item_count > 0 && <span className="font-mono text-[10px] text-slate-400">{oc.item_count} items</span>}
                              </label>
                            ))}
                        </div>
                      )}
                    </>
                  )}
                </div>

                <div className="flex items-center justify-between border-t border-slate-200 px-5 py-3.5 text-xs dark:border-slate-800">
                  <span className="text-slate-500">
                    Selected: <strong>{draftCommIds.size}</strong> communities, <strong>{draftCollIds.size}</strong> collections (empty = all scholarly items)
                  </span>
                  <div className="flex items-center gap-2">
                    <button type="button" onClick={() => setExploreModal(null)} className="btn-secondary text-xs">
                      Cancel
                    </button>
                    <button type="button" disabled={savingScope} onClick={handleSaveCommunityScope} className="btn-primary text-xs">
                      {savingScope ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                      Save Selected Scope
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
