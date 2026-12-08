import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  Database,
  Download,
  FileCode2,
  FileText,
  Play,
  RefreshCw,
  ShieldCheck,
  X,
} from 'lucide-react';
import { apiDownloadBlob, apiRequest } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { Repository, ResearchDataset } from '../types';

export const DatasetBuilderPage: React.FC = () => {
  const [datasets, setDatasets] = useState<ResearchDataset[]>([]);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedDataset, setSelectedDataset] = useState<ResearchDataset | null>(null);
  const [activeTab, setActiveTab] = useState<'labels' | 'members'>('labels');
  const [labels, setLabels] = useState<any[]>([]);
  const [members, setMembers] = useState<any[]>([]);
  const [modalDoc, setModalDoc] = useState<{ title: string; content: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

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

  const loadDatasets = async () => {
    try {
      const list = await apiRequest<ResearchDataset[]>('/api/datasets');
      setDatasets(list);
      if (selectedDataset) {
        const refreshed = list.find((d) => d.id === selectedDataset.id) || null;
        setSelectedDataset(refreshed);
      }
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadDatasets();
    apiRequest<Repository[]>('/api/repositories').then(setRepos).catch(() => {});
  }, []);

  const loadDatasetDetails = async (ds: ResearchDataset) => {
    setSelectedDataset(ds);
    try {
      const [lbls, mems] = await Promise.all([
        apiRequest<any[]>(`/api/datasets/${ds.id}/labels`),
        apiRequest<any[]>(`/api/datasets/${ds.id}/members?unit_level=document`),
      ]);
      setLabels(lbls);
      setMembers(mems);
    } catch (err: any) {
      setError(err.message);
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
      await loadDatasets();
      await loadDatasetDetails(created);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleReviewLabel = async (labelId: number, newLabel: string, reviewStatus: string) => {
    if (!selectedDataset) return;
    try {
      await apiRequest(`/api/datasets/${selectedDataset.id}/labels/${labelId}`, {
        method: 'PATCH',
        body: JSON.stringify({
          label: newLabel,
          review_status: reviewStatus,
          review_notes: `Reviewed via ARH Dataset Builder (${reviewStatus})`,
        }),
      });
      await loadDatasetDetails(selectedDataset);
    } catch (err: any) {
      setError(err.message);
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

  const toggleRepoSelection = (id: number) => {
    setSelectedRepoIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Research Dataset Builder
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Extract and clean academic text, assign provisional historical candidate labels with provenance, prevent data leakage across splits, and export reproducible ML bundles.
          </p>
        </div>
        <button type="button" onClick={loadDatasets} className="btn-secondary">
          <RefreshCw className="h-4 w-4" />
          Refresh Datasets
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Dataset Creation Form */}
      <form onSubmit={handleCreateDataset} className="card p-6 space-y-5">
        <div className="flex items-center gap-2 border-b border-slate-200 pb-3 dark:border-slate-800">
          <Database className="h-4 w-4 text-brand-600" />
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Create Reproducible ML Dataset</h2>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="lg:col-span-2">
            <label className="mb-1 block text-xs font-medium">Dataset Name</label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Pre-2021 Academic Theses Human-Baseline"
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
          {/* Historical Cutoff & Eligibility */}
          <div className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Historical Cutoff & Licensing
            </h3>
            <div>
              <label className="mb-1 block text-xs font-medium">Historical Cutoff Date (candidate_human)</label>
              <input
                type="text"
                value={cutoffDate}
                onChange={(e) => setCutoffDate(e.target.value)}
                placeholder="2021-01-01"
                className="input-field font-mono"
              />
              <p className="mt-1 text-[11px] text-slate-500">
                Documents demonstrably published or deposited before this date receive provisional label{' '}
                <span className="font-mono">candidate_human</span> with full provenance for manual review.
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

          {/* Text Extraction & Cleaning */}
          <div className="space-y-2.5 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Text Extraction & Cleaning
            </h3>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={enableOcr} onChange={(e) => setEnableOcr(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Enable Tesseract OCR fallback for scanned PDFs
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
              <input type="checkbox" checked={exportParagraphs} onChange={(e) => setExportParagraphs(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Generate both document-level & paragraph-level splits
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
              <input type="checkbox" checked={includeLinguisticFeatures} onChange={(e) => setIncludeLinguisticFeatures(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Export 20 stylometric & linguistic features (linked by sample_id)
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={anonymizeExport} onChange={(e) => setAnonymizeExport(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Anonymize export (exclude author names & PII)
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={retainOriginals} onChange={(e) => setRetainOriginals(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Include original_documents/ folder in export bundle
            </label>
          </div>

          {/* Leakage-Free Split Config */}
          <div className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Data Leakage Prevention & Splits
            </h3>
            <div>
              <label className="mb-1 block text-xs font-medium">Group Isolation Level</label>
              <select
                value={groupBy}
                onChange={(e) => setGroupBy(e.target.value as any)}
                className="input-field text-xs"
              >
                <option value="author">Author-Level + Duplicate Cluster Grouping</option>
                <option value="institution">Institution-Level + Duplicate Cluster Grouping</option>
                <option value="document">Document & Duplicate Cluster Grouping</option>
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
              <label className="mb-1 block text-xs font-medium">External University Holdout (test split only, comma-separated)</label>
              <input
                type="text"
                value={holdoutInstitutions}
                onChange={(e) => setHoldoutInstitutions(e.target.value)}
                placeholder="e.g. Strathmore University, Makerere University"
                className="input-field text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium">Additional Grouped CSV Export (optional)</label>
              <select value={groupByExport} onChange={(e) => setGroupByExport(e.target.value)} className="input-field text-xs">
                <option value="">Standard per-length & combined exports only</option>
                <option value="institution">Also group by Institution</option>
                <option value="year">Also group by Publication Year</option>
                <option value="discipline">Also group by Academic Discipline</option>
                <option value="section">Also group by Academic Section</option>
                <option value="document_type">Also group by Document Type</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium">Description</label>
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Notes on research protocol..."
                className="input-field text-xs"
              />
            </div>
          </div>
        </div>

        <div className="flex justify-end">
          <button type="submit" disabled={creating || !name.trim()} className="btn-primary">
            <Play className="h-4 w-4" />
            {creating ? 'Building Reproducible Dataset...' : 'Build & Export Dataset'}
          </button>
        </div>
      </form>

      {/* Existing Datasets List */}
      <div className="card overflow-hidden">
        <div className="border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Prepared Research Datasets</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
            <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
              <tr>
                <th className="px-5 py-3">Dataset</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Cutoff / Seed</th>
                <th className="px-4 py-3">Docs / Paragraphs</th>
                <th className="px-4 py-3">Grouping</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {datasets.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-10 text-center text-slate-400">
                    No research datasets built yet.
                  </td>
                </tr>
              ) : (
                datasets.map((ds) => (
                  <tr
                    key={ds.id}
                    onClick={() => loadDatasetDetails(ds)}
                    className={`cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40 ${
                      selectedDataset?.id === ds.id ? 'bg-brand-50/50 dark:bg-brand-950/30' : ''
                    }`}
                  >
                    <td className="px-5 py-3">
                      <div className="font-semibold text-slate-900 dark:text-white">
                        {ds.name} <span className="font-mono text-slate-400">v{ds.version}</span>
                      </div>
                      {ds.description && <div className="text-slate-500">{ds.description}</div>}
                    </td>
                    <td className="px-4 py-3"><StatusBadge status={ds.status} /></td>
                    <td className="px-4 py-3 font-mono">
                      {ds.cutoff_date || 'None'} · seed={ds.random_seed}
                    </td>
                    <td className="px-4 py-3 font-mono">
                      {ds.total_documents} docs / {ds.total_paragraphs} paras
                    </td>
                    <td className="px-4 py-3 font-mono">{ds.split_config?.group_by || 'document'}</td>
                    <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex items-center gap-1.5">
                        {ds.has_manifest && (
                          <button type="button" onClick={() => openManifest(ds)} className="btn-secondary px-2 py-1 text-[11px]">
                            <FileCode2 className="h-3.5 w-3.5" />
                            Manifest
                          </button>
                        )}
                        {ds.has_methodology && (
                          <button type="button" onClick={() => openMethodology(ds)} className="btn-secondary px-2 py-1 text-[11px]">
                            <FileText className="h-3.5 w-3.5" />
                            Methodology
                          </button>
                        )}
                        {ds.status === 'ready' && (
                          <button
                            type="button"
                            onClick={() => apiDownloadBlob(`/api/datasets/${ds.id}/download-bundle`, `${ds.name}_v${ds.version}.zip`)}
                            className="btn-primary px-2.5 py-1 text-[11px]"
                          >
                            <Download className="h-3.5 w-3.5" />
                            ZIP Bundle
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

      {/* Selected Dataset Label Review & Split Audit */}
      {selectedDataset && (
        <div className="card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-brand-600" />
              <h3 className="text-sm font-semibold">
                Inspection: {selectedDataset.name} v{selectedDataset.version}
              </h3>
            </div>
            <div className="flex gap-2 text-xs">
              <button
                type="button"
                onClick={() => setActiveTab('labels')}
                className={`rounded-md px-3 py-1 font-medium ${
                  activeTab === 'labels' ? 'bg-brand-600 text-white' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                Label Provenance & Manual Review ({labels.length})
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('members')}
                className={`rounded-md px-3 py-1 font-medium ${
                  activeTab === 'members' ? 'bg-brand-600 text-white' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                Split Membership & Leakage Audit ({members.length})
              </button>
            </div>
          </div>

          {activeTab === 'labels' ? (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-4 py-2.5">Document</th>
                    <th className="px-4 py-2.5">Label</th>
                    <th className="px-4 py-2.5">Provenance & Evidence</th>
                    <th className="px-4 py-2.5">Review Status</th>
                    <th className="px-4 py-2.5 text-right">Manual Review</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {labels.map((l) => (
                    <tr key={l.id}>
                      <td className="max-w-xs truncate px-4 py-2.5 font-medium">{l.title || `Doc #${l.document_file_id}`}</td>
                      <td className="px-4 py-2.5"><StatusBadge status={l.label} /></td>
                      <td className="max-w-md px-4 py-2.5 text-[11px] text-slate-500">
                        <div className="font-mono">{l.provenance_source}</div>
                        <div>{l.evidence?.note || ''}</div>
                      </td>
                      <td className="px-4 py-2.5"><StatusBadge status={l.review_status} /></td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right">
                        <div className="inline-flex gap-1.5">
                          <button
                            type="button"
                            onClick={() => handleReviewLabel(l.id, 'verified_human', 'approved')}
                            className="btn-secondary px-2 py-1 text-[11px]"
                          >
                            <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                            Verify Human
                          </button>
                          <button
                            type="button"
                            onClick={() => handleReviewLabel(l.id, 'uncertain', 'overridden')}
                            className="btn-secondary px-2 py-1 text-[11px]"
                          >
                            Mark Uncertain
                          </button>
                          <button
                            type="button"
                            onClick={() => handleReviewLabel(l.id, 'excluded', 'rejected')}
                            className="btn-secondary px-2 py-1 text-[11px] text-red-600"
                          >
                            Exclude
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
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
