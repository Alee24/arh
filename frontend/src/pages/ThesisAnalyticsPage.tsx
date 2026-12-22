import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Code2,
  Copy,
  Download,
  FileText,
  GraduationCap,
  Layers,
  Loader2,
  Play,
  Scale,
  ShieldAlert,
  X,
} from 'lucide-react';
import { apiRequest } from '../lib/api';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

const fmtNum = (v: any, digits = 2, fallback = '—'): string => {
  if (v === null || v === undefined || v === '') return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return n.toFixed(digits);
};

const fmtSigned = (v: any, digits = 3, fallback = '—'): string => {
  if (v === null || v === undefined || v === '') return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return n >= 0 ? `+${n.toFixed(digits)}` : n.toFixed(digits);
};

const HYPOTHESIS_BADGE = (decision?: string) => {
  if (!decision) return 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300';
  if (decision.startsWith('REJECT')) return 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200';
  if (decision.startsWith('FAIL')) return 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200';
  return 'bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300';
};

export const ThesisAnalyticsPage: React.FC = () => {
  const [detectors, setDetectors] = useState<any[]>([]);
  const [runs, setRuns] = useState<any[]>([]);
  const [activeRun, setActiveRun] = useState<any | null>(null);
  const [activeTab, setActiveTab] = useState<'obj1' | 'obj2' | 'obj3' | 'report'>('obj1');

  // Run configuration
  const [targetDetector, setTargetDetector] = useState('internal_ensemble');
  const [fpThreshold, setFpThreshold] = useState<number>(50);
  const [approach, setApproach] = useState<'approach_b' | 'approach_a'>('approach_b');
  const [includedOnly, setIncludedOnly] = useState(false);
  const [randomSeed, setRandomSeed] = useState<number>(42);

  // UI state
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [downloadingZip, setDownloadingZip] = useState(false);
  const [generatingArtifact, setGeneratingArtifact] = useState<string | null>(null);
  const [previewModal, setPreviewModal] = useState<{
    title: string;
    markdown: string;
    downloadUrl?: string;
    filename?: string;
  } | null>(null);
  const [copiedPreview, setCopiedPreview] = useState(false);
  const [copiedMd, setCopiedMd] = useState(false);
  const [subgroupDim, setSubgroupDim] = useState<'university' | 'discipline' | 'doc_type' | 'year_published' | 'text_length_bucket'>('university');
  const [ablationFilter, setAblationFilter] = useState<'all' | 'leave_one_group_out' | 'single_group_only'>('all');
  const [error, setError] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const loadInitial = async () => {
    setLoading(true);
    try {
      const [cat, runRes] = await Promise.all([
        apiRequest<any>('/api/analytics/detectors'),
        apiRequest<any>('/api/analytics/runs?limit=20'),
      ]);
      setDetectors(cat.detectors || []);
      setRuns(runRes.items || []);
      if (runRes.latest) {
        setActiveRun(runRes.latest);
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadInitial();
  }, []);

  const handleRunAnalysis = async () => {
    setError(null);
    setStatusBanner(null);
    setRunning(true);
    try {
      const res = await apiRequest<any>('/api/analytics/run', {
        method: 'POST',
        body: JSON.stringify({
          target_detector: targetDetector,
          fp_threshold_pct: fpThreshold,
          approach,
          included_only: includedOnly,
          random_seed: randomSeed,
        }),
      });
      setActiveRun(res);
      setStatusBanner(
        `Completed Chapter 4 & 5 Empirical Run (${res.run_code}) on N=${res.sample_size_n} documents (${res.fp_events_k} FPs). Out-of-fold local SHAP values have been synced back to every document's AI Score modal.`
      );
      const runList = await apiRequest<any>('/api/analytics/runs?limit=20');
      setRuns(runList.items || []);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setRunning(false);
    }
  };

  const handleSelectRun = async (runCode: string) => {
    setError(null);
    try {
      const res = await apiRequest<any>(`/api/analytics/runs/${encodeURIComponent(runCode)}`);
      setActiveRun(res);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleDownloadBundle = async () => {
    if (!activeRun?.run_code) return;
    setError(null);
    setDownloadingZip(true);
    try {
      const link = await apiRequest<any>(`/api/analytics/runs/${encodeURIComponent(activeRun.run_code)}/bundle-link`, {
        method: 'POST',
      });
      const url = `${API_BASE}${link.download_url}`;
      const a = document.createElement('a');
      a.href = url;
      a.download = link.filename || `Chapter4_5_Thesis_Analytics_${activeRun.run_code}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setStatusBanner(
        `Downloading publication ZIP (${link.filename}, ${(link.size_bytes / 1024).toFixed(1)} KB) with Tables 4.2-4.10, 300-DPI PNG figures, R lme4/logistf script, empirical report, and SHA-256 manifest.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDownloadingZip(false);
    }
  };

  const triggerArtifactDownload = (downloadPath: string, filename: string) => {
    const url = `${API_BASE}${downloadPath}`;
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const handleGenerateChapters = async () => {
    if (!activeRun?.run_code) return;
    setError(null);
    setGeneratingArtifact('chapters');
    try {
      const res = await apiRequest<any>(`/api/analytics/runs/${encodeURIComponent(activeRun.run_code)}/generate-chapters`, {
        method: 'POST',
      });
      triggerArtifactDownload(res.download_url, res.filename);
      setPreviewModal({
        title: `Full Chapter 4 & Chapter 5 Manuscript (${res.filename})`,
        markdown: res.markdown || '',
        downloadUrl: res.download_url,
        filename: res.filename,
      });
      setStatusBanner(
        `Generated complete APA 7th Chapter 4 & 5 Word manuscript (${res.filename}, ${(res.size_bytes / 1024).toFixed(1)} KB) from live run ${activeRun.run_code}.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setGeneratingArtifact(null);
    }
  };

  const handleGenerateDefenseGuide = async () => {
    if (!activeRun?.run_code) return;
    setError(null);
    setGeneratingArtifact('guide');
    try {
      const res = await apiRequest<any>(`/api/analytics/runs/${encodeURIComponent(activeRun.run_code)}/defense-guide`, {
        method: 'POST',
      });
      triggerArtifactDownload(res.download_url, res.filename);
      setPreviewModal({
        title: `Supervisor's Viva Defense & Chapter 4/5 Guide (${res.filename})`,
        markdown: res.markdown || '',
        downloadUrl: res.download_url,
        filename: res.filename,
      });
      setStatusBanner(
        `Generated Supervisor's Viva Defense & Interpretation Guide (${res.filename}, ${(res.size_bytes / 1024).toFixed(1)} KB) with 25-term glossary, table-by-table walkthrough & 20 viva Q&A.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setGeneratingArtifact(null);
    }
  };

  const handleGenerateColab = async (target: 'ipynb' | 'docx') => {
    if (!activeRun?.run_code) return;
    setError(null);
    setGeneratingArtifact(target === 'ipynb' ? 'colab_ipynb' : 'colab_docx');
    try {
      const res = await apiRequest<any>(`/api/analytics/runs/${encodeURIComponent(activeRun.run_code)}/colab-package`, {
        method: 'POST',
      });
      if (target === 'ipynb') {
        triggerArtifactDownload(res.ipynb_download_url, res.ipynb_filename);
        setStatusBanner(
          `Downloading Google Colab Notebook (${res.ipynb_filename}, ${(res.ipynb_size_bytes / 1024).toFixed(1)} KB). Upload it to colab.research.google.com along with your Master CSV!`
        );
      } else {
        triggerArtifactDownload(res.guide_docx_download_url, res.guide_docx_filename);
        setStatusBanner(
          `Downloading Printable Google Colab Step-by-Step Guide (${res.guide_docx_filename}, ${(res.guide_docx_size_bytes / 1024).toFixed(1)} KB).`
        );
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setGeneratingArtifact(null);
    }
  };

  const handleCopyMarkdown = async () => {
    if (!activeRun?.summary_markdown) return;
    try {
      await navigator.clipboard.writeText(activeRun.summary_markdown);
      setCopiedMd(true);
      window.setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      // ignore clipboard restrictions
    }
  };

  const obj1 = activeRun?.objective1;
  const obj2 = activeRun?.objective2;
  const obj3 = activeRun?.objective3;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Chapter 4 &amp; 5 Thesis Analytics Lab
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600 dark:text-slate-400">
            End-to-end empirical execution of Objectives 1–3 and Hypotheses H01–H03: Multi-detector FPR with 95% Wilson CIs,
            Cochran&apos;s Q &amp; McNemar-Holm tests, Mann-Whitney/Cliff&apos;s delta/BH-FDR, VIF &amp; Confounder-Adjusted Logistic Regression,
            Leakage-Free Grouped CV ML, Out-of-Fold TreeSHAP/LinearSHAP, Controlled Feature Ablation, and 300-DPI Publication Exports.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {activeRun?.has_bundle && (
            <button
              type="button"
              onClick={handleDownloadBundle}
              disabled={downloadingZip}
              className="btn-primary bg-emerald-600 hover:bg-emerald-700"
            >
              {downloadingZip ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
              Download Ch. 4 &amp; 5 Publication ZIP
            </button>
          )}
          <button
            type="button"
            onClick={handleRunAnalysis}
            disabled={running}
            className="btn-primary"
          >
            {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {running ? 'Running Ch. 4 & 5 Pipeline...' : 'Run Chapter 4 & 5 Analysis'}
          </button>
        </div>
      </div>

      {/* Configuration & History Bar */}
      <div className="card p-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="lg:col-span-2">
            <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Target Detector (Obj. 2 &amp; 3)
            </label>
            <select
              value={targetDetector}
              onChange={(e) => {
                const k = e.target.value;
                setTargetDetector(k);
                const spec = detectors.find((d) => d.key === k);
                if (spec?.default_threshold) setFpThreshold(spec.default_threshold);
              }}
              className="input-field text-xs"
            >
              {detectors.map((d) => (
                <option key={d.key} value={d.key}>
                  {d.label} ({d.category === 'commercial' ? 'Commercial' : d.category === 'open_source_replication' ? 'OS Replication' : 'Open-Source'})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              FP Threshold (%)
            </label>
            <select
              value={fpThreshold}
              onChange={(e) => setFpThreshold(Number(e.target.value))}
              className="input-field font-mono text-xs"
            >
              <option value={20}>&gt;= 20% AI</option>
              <option value={35}>&gt;= 35% AI</option>
              <option value={50}>&gt;= 50% AI</option>
              <option value={70}>&gt;= 70% AI</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              ML Approach (Sec. 3.12)
            </label>
            <select
              value={approach}
              onChange={(e) => setApproach(e.target.value as 'approach_b' | 'approach_a')}
              className="input-field text-xs"
            >
              <option value="approach_b">Approach B: FP Error Prediction</option>
              <option value="approach_a">Approach A: Human vs. AI Ref</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Random Seed
            </label>
            <input
              type="number"
              value={randomSeed}
              onChange={(e) => setRandomSeed(Number(e.target.value) || 42)}
              className="input-field font-mono text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Saved Run History ({runs.length})
            </label>
            <select
              value={activeRun?.run_code || ''}
              onChange={(e) => e.target.value && handleSelectRun(e.target.value)}
              className="input-field font-mono text-xs"
            >
              <option value="">Select saved run...</option>
              {runs.map((r) => (
                <option key={r.run_code} value={r.run_code}>
                  {r.run_code} ({r.target_detector}, N={r.sample_size_n})
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 text-xs dark:border-slate-800">
          <label className="inline-flex items-center gap-2 text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={includedOnly}
              onChange={(e) => setIncludedOnly(e.target.checked)}
              className="rounded border-slate-300"
            />
            Restrict strictly to pre-2021 INCLUDED thesis cohort only
          </label>
          {activeRun && (
            <div className="font-mono text-[11px] text-slate-500">
              Active Run: <span className="font-semibold text-slate-800 dark:text-slate-200">{activeRun.run_code}</span> · N={activeRun.sample_size_n} · FPs={activeRun.fp_events_k} · Seed={activeRun.random_seed}
            </div>
          )}
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {statusBanner && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{statusBanner}</span>
        </div>
      )}

      {loading ? (
        <div className="card flex items-center justify-center gap-3 py-16 text-sm text-slate-500">
          <Loader2 className="h-5 w-5 animate-spin text-brand-600" />
          Loading Chapter 4 &amp; 5 Thesis Analytics Lab...
        </div>
      ) : !activeRun ? (
        <div className="card p-10 text-center space-y-3">
          <BarChart3 className="mx-auto h-10 w-10 text-slate-400" />
          <h3 className="text-base font-semibold text-slate-900 dark:text-white">
            No Empirical Analysis Run Recorded Yet
          </h3>
          <p className="mx-auto max-w-xl text-xs text-slate-500">
            Click <strong>Run Chapter 4 &amp; 5 Analysis</strong> above to execute Objective 1 (Multi-Detector FPR &amp; Cochran&apos;s Q/McNemar),
            Objective 2 (Mann-Whitney/Cliff&apos;s delta/BH-FDR/VIF/Adjusted Regression), and Objective 3 (Grouped CV ML, Out-of-Fold SHAP &amp; Controlled Ablation)
            across your scanned pre-2021 Kenyan academic corpus.
          </p>
        </div>
      ) : (
        <>
          {/* Thesis Deliverables: Full Ch.4&5 Manuscript, Supervisor Viva Guide & Google Colab */}
          <div className="card border-indigo-200 bg-gradient-to-r from-indigo-50/70 via-white to-emerald-50/50 p-4 dark:border-indigo-900/60 dark:from-indigo-950/30 dark:via-slate-900 dark:to-emerald-950/20">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                  Thesis Manuscript, Viva Defense Guide &amp; Google Colab Replication
                </h2>
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Generated dynamically from this run&apos;s live data ({activeRun.run_code}, N={activeRun.sample_size_n}). Click again anytime after updating your corpus or detector scores to regenerate.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={generatingArtifact !== null}
                  onClick={handleGenerateChapters}
                  className="btn-primary bg-indigo-600 hover:bg-indigo-700 text-xs"
                >
                  {generatingArtifact === 'chapters' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <BookOpen className="h-4 w-4" />
                  )}
                  Generate Full Chapter 4 &amp; 5 (.docx)
                </button>
                <button
                  type="button"
                  disabled={generatingArtifact !== null}
                  onClick={handleGenerateDefenseGuide}
                  className="btn-primary bg-amber-600 hover:bg-amber-700 text-xs"
                >
                  {generatingArtifact === 'guide' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <GraduationCap className="h-4 w-4" />
                  )}
                  Supervisor&apos;s Defense Guide (.docx)
                </button>
                <button
                  type="button"
                  disabled={generatingArtifact !== null}
                  onClick={() => handleGenerateColab('ipynb')}
                  className="btn-secondary text-xs"
                >
                  {generatingArtifact === 'colab_ipynb' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Code2 className="h-4 w-4" />
                  )}
                  Google Colab Notebook (.ipynb)
                </button>
                <button
                  type="button"
                  disabled={generatingArtifact !== null}
                  onClick={() => handleGenerateColab('docx')}
                  className="btn-secondary text-xs"
                >
                  {generatingArtifact === 'colab_docx' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <FileText className="h-4 w-4" />
                  )}
                  Colab Walkthrough (.docx)
                </button>
              </div>
            </div>
          </div>

          {/* Three Formal Thesis Hypothesis Verdicts (H01, H02, H03) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            {[
              { tag: 'Objective 1 · H01 (Detector FPR)', h: obj1?.hypothesis_h01 },
              { tag: 'Objective 2 · H02 (Feature Associations)', h: obj2?.hypothesis_h02 },
              { tag: 'Objective 3 · H03 (Controlled Ablation)', h: obj3?.hypothesis_h03 },
            ].map(({ tag, h }) => (
              <div key={tag} className="card p-4 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{tag}</span>
                  <span className={`rounded px-2 py-0.5 font-mono text-[10px] font-bold ${HYPOTHESIS_BADGE(h?.decision)}`}>
                    {h?.decision || 'PENDING'}
                  </span>
                </div>
                <p className="text-xs leading-relaxed text-slate-700 dark:text-slate-300">{h?.summary}</p>
              </div>
            ))}
          </div>

          {/* Sub-Tabs */}
          <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800">
            {[
              { id: 'obj1', label: 'Objective 1: Detector FPR & Paired Tests', icon: ShieldAlert },
              { id: 'obj2', label: 'Objective 2: Univariate, VIF & Regression', icon: Scale },
              { id: 'obj3', label: 'Objective 3: Grouped CV, SHAP & Ablation', icon: Layers },
              { id: 'report', label: 'Chapter 4 & 5 Empirical Report', icon: FileText },
            ].map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                onClick={() => setActiveTab(id as any)}
                className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                  activeTab === id
                    ? 'border-brand-600 text-brand-700 dark:border-brand-400 dark:text-brand-300'
                    : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400'
                }`}
              >
                <Icon className="h-4 w-4" />
                {label}
              </button>
            ))}
          </div>

          {/* TAB 1: OBJECTIVE 1 */}
          {activeTab === 'obj1' && obj1 && (
            <div className="space-y-6">
              {/* Table 4.2: Multi-Detector Benchmark with 95% Wilson CI */}
              <div className="card overflow-hidden">
                <div className="border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Table 4.2: Multi-Detector False-Positive Rate (FPR), Specificity &amp; 95% Wilson Score CIs
                  </h3>
                </div>
                <div className="overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-4 py-2.5">Detector</th>
                        <th className="px-3 py-2.5">Category</th>
                        <th className="px-3 py-2.5 text-right">Threshold</th>
                        <th className="px-3 py-2.5 text-right">N Valid</th>
                        <th className="px-3 py-2.5 text-right">FPs (k)</th>
                        <th className="px-3 py-2.5 text-right">FPR (%)</th>
                        <th className="px-3 py-2.5">95% Wilson CI</th>
                        <th className="px-3 py-2.5 text-right">Specificity</th>
                        <th className="px-3 py-2.5 text-right">Mean ± SD</th>
                        <th className="px-3 py-2.5 text-right">Median (IQR)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                      {(obj1.detector_benchmark_table || []).map((d: any) => (
                        <tr key={d.key} className={d.n_valid === 0 ? 'opacity-45' : ''}>
                          <td className="px-4 py-2 font-sans font-semibold text-slate-900 dark:text-white">{d.label}</td>
                          <td className="px-3 py-2 font-sans text-slate-500">
                            {d.category === 'open_source_replication'
                              ? 'OS Replication'
                              : d.category === 'commercial'
                                ? 'Commercial'
                                : 'Open-Source'}
                          </td>
                          <td className="px-3 py-2 text-right">&gt;={d.threshold_pct}%</td>
                          <td className="px-3 py-2 text-right">{d.n_valid}</td>
                          <td className="px-3 py-2 text-right">{d.fp_count}</td>
                          <td className="px-3 py-2 text-right font-bold text-rose-700 dark:text-rose-300">
                            {d.fpr_pct !== null && d.fpr_pct !== undefined ? `${fmtNum(d.fpr_pct, 2)}%` : '—'}
                          </td>
                          <td className="px-3 py-2 text-slate-600 dark:text-slate-300">
                            {d.wilson_ci_low !== null && d.wilson_ci_low !== undefined
                              ? `[${fmtNum(d.wilson_ci_low, 1)}%, ${fmtNum(d.wilson_ci_high, 1)}%]`
                              : 'No data yet'}
                          </td>
                          <td className="px-3 py-2 text-right text-emerald-700 dark:text-emerald-300">
                            {d.specificity_pct !== null && d.specificity_pct !== undefined ? `${fmtNum(d.specificity_pct, 2)}%` : '—'}
                          </td>
                          <td className="px-3 py-2 text-right">
                            {d.mean_score_pct !== null && d.mean_score_pct !== undefined
                              ? `${fmtNum(d.mean_score_pct, 1)} ± ${fmtNum(d.sd_score_pct, 1)}`
                              : '—'}
                          </td>
                          <td className="px-3 py-2 text-right">
                            {d.median_score_pct !== null && d.median_score_pct !== undefined
                              ? `${fmtNum(d.median_score_pct, 1)} (${fmtNum(d.iqr_score_pct, 1)})`
                              : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Table 4.2c: Pilot Commercial Concordance & Calibration */}
              {(obj1.pilot_concordance || []).length > 0 && (
                <div className="card overflow-hidden">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Table 4.2c: Pilot Commercial Concordance &amp; Calibration (OS Architectural Replications vs. Commercial Tools)
                      </h3>
                      <p className="text-[11px] text-slate-500">
                        Validates open-source Turnitin/DrillBit/GPTZero/QuillBot replications against any real commercial pilot scores entered or imported via CSV.
                      </p>
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-4 py-2">Detector Pair</th>
                          <th className="px-3 py-2 text-right">Paired N</th>
                          <th className="px-3 py-2 text-right">Spearman rho (p)</th>
                          <th className="px-3 py-2 text-right">Pearson r</th>
                          <th className="px-3 py-2 text-right">MAE (pp)</th>
                          <th className="px-3 py-2 text-right">Agreement</th>
                          <th className="px-3 py-2 text-right">Cohen&apos;s kappa</th>
                          <th className="px-3 py-2">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {obj1.pilot_concordance.map((c: any) => (
                          <tr key={c.replication_key} className={c.n_paired === 0 ? 'opacity-60' : ''}>
                            <td className="px-4 py-2 font-sans font-medium text-slate-900 dark:text-white">{c.pair_label}</td>
                            <td className="px-3 py-2 text-right">{c.n_paired}</td>
                            <td className="px-3 py-2 text-right">
                              {c.spearman_rho !== null && c.spearman_rho !== undefined
                                ? `${c.spearman_rho} (p=${c.spearman_p})`
                                : '—'}
                            </td>
                            <td className="px-3 py-2 text-right">{c.pearson_r ?? '—'}</td>
                            <td className="px-3 py-2 text-right">{c.mae_pp !== null && c.mae_pp !== undefined ? `${c.mae_pp}` : '—'}</td>
                            <td className="px-3 py-2 text-right">
                              {c.binary_agreement_pct !== null && c.binary_agreement_pct !== undefined ? `${c.binary_agreement_pct}%` : '—'}
                            </td>
                            <td className="px-3 py-2 text-right font-bold text-indigo-700 dark:text-indigo-300">
                              {c.cohens_kappa ?? '—'}
                            </td>
                            <td className="px-3 py-2 font-sans text-[11px] text-slate-500">{c.note}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Cochran's Q + Pairwise Exact McNemar with Holm Adjustment */}
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
                <div className="card p-4 space-y-2">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Omnibus Paired Test: Cochran&apos;s Q
                  </h3>
                  <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-xs">
                    <div className="rounded bg-slate-50 p-2.5 dark:bg-slate-950">
                      <div className="text-[10px] text-slate-500">Q Statistic</div>
                      <div className="text-lg font-bold">{obj1.cochran_q?.q_statistic ?? '—'}</div>
                    </div>
                    <div className="rounded bg-slate-50 p-2.5 dark:bg-slate-950">
                      <div className="text-[10px] text-slate-500">p-value (df={obj1.cochran_q?.df ?? 0})</div>
                      <div className="text-lg font-bold text-brand-700 dark:text-brand-300">
                        {obj1.cochran_q?.p_value !== null && obj1.cochran_q?.p_value !== undefined ? obj1.cochran_q.p_value : '—'}
                      </div>
                    </div>
                  </div>
                  <p className="text-xs text-slate-500">
                    Paired documents: <strong>{obj1.cochran_q?.n_paired_docs || 0}</strong>. {obj1.cochran_q?.note}
                  </p>
                </div>

                <div className="card overflow-hidden lg:col-span-2">
                  <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Table 4.3: Pairwise Exact McNemar Tests (Holm–Bonferroni Adjusted)
                    </h3>
                  </div>
                  <div className="max-h-72 overflow-y-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-2">Detector Pair</th>
                          <th className="px-3 py-2 text-right">N</th>
                          <th className="px-3 py-2 text-right">FPR Diff (pp)</th>
                          <th className="px-3 py-2 text-right">Discordant (b / c)</th>
                          <th className="px-3 py-2 text-right">p (raw)</th>
                          <th className="px-3 py-2 text-right">p (Holm)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {(obj1.mcnemar_pairwise || []).length === 0 ? (
                          <tr>
                            <td colSpan={6} className="px-4 py-6 text-center font-sans text-slate-400">
                              No paired detector comparisons available yet.
                            </td>
                          </tr>
                        ) : (
                          obj1.mcnemar_pairwise.map((p: any, idx: number) => (
                            <tr key={idx}>
                              <td className="px-3 py-2 font-sans font-medium text-slate-800 dark:text-slate-200">
                                {p.detector_a} vs {p.detector_b}
                              </td>
                              <td className="px-3 py-2 text-right">{p.n_paired}</td>
                              <td className="px-3 py-2 text-right">{p.fpr_diff_pp > 0 ? `+${p.fpr_diff_pp}` : p.fpr_diff_pp}</td>
                              <td className="px-3 py-2 text-right">{p.b_only_a_fp} / {p.c_only_b_fp}</td>
                              <td className="px-3 py-2 text-right">{p.p_raw}</td>
                              <td className={`px-3 py-2 text-right font-bold ${p.significant_005 ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-500'}`}>
                                {p.p_holm}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>

              {/* Threshold Sensitivity + Stratified Subgroup FPR */}
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <div className="card overflow-hidden">
                  <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Threshold Sensitivity Matrix (FPR % Across Decision Cutoffs)
                    </h3>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-2">Detector</th>
                          <th className="px-2 py-2 text-right">10%</th>
                          <th className="px-2 py-2 text-right">20%</th>
                          <th className="px-2 py-2 text-right">35%</th>
                          <th className="px-2 py-2 text-right">50%</th>
                          <th className="px-2 py-2 text-right">70%</th>
                          <th className="px-2 py-2 text-right">80%</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {(obj1.threshold_sensitivity || []).map((c: any) => (
                          <tr key={c.key}>
                            <td className="px-3 py-2 font-sans font-medium">{c.label}</td>
                            <td className="px-2 py-2 text-right">{c.t_10}%</td>
                            <td className="px-2 py-2 text-right">{c.t_20}%</td>
                            <td className="px-2 py-2 text-right">{c.t_35}%</td>
                            <td className="px-2 py-2 text-right font-bold">{c.t_50}%</td>
                            <td className="px-2 py-2 text-right">{c.t_70}%</td>
                            <td className="px-2 py-2 text-right">{c.t_80}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="card overflow-hidden">
                  <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Table 4.4: Subgroup FPR ({obj1.target_detector})
                    </h3>
                    <select
                      value={subgroupDim}
                      onChange={(e) => setSubgroupDim(e.target.value as any)}
                      className="input-field w-40 py-1 text-xs"
                    >
                      <option value="university">By University</option>
                      <option value="discipline">By Discipline</option>
                      <option value="doc_type">By Degree Level</option>
                      <option value="year_published">By Year</option>
                      <option value="text_length_bucket">By Word Length</option>
                    </select>
                  </div>
                  <div className="max-h-72 overflow-y-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-2">Stratum</th>
                          <th className="px-2 py-2 text-right">N</th>
                          <th className="px-2 py-2 text-right">FPs</th>
                          <th className="px-2 py-2 text-right">FPR (%)</th>
                          <th className="px-3 py-2">95% Wilson CI</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {((obj1.subgroup_fpr || {})[subgroupDim] || []).map((g: any) => (
                          <tr key={g.group}>
                            <td className="px-3 py-2 font-sans font-medium">{g.group}</td>
                            <td className="px-2 py-2 text-right">{g.n_valid}</td>
                            <td className="px-2 py-2 text-right">{g.fp_count}</td>
                            <td className="px-2 py-2 text-right font-bold">{g.fpr_pct}%</td>
                            <td className="px-3 py-2 text-slate-500">[{g.wilson_ci_low}%, {g.wilson_ci_high}%]</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* TAB 2: OBJECTIVE 2 */}
          {activeTab === 'obj2' && obj2 && (
            <div className="space-y-6">
              {/* Table 4.5: Univariate Comparisons */}
              <div className="card overflow-hidden">
                <div className="border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Table 4.5: Univariate Feature Associations — Mann-Whitney U, Cliff&apos;s Delta (95% Bootstrap CI), Hedges&apos; g &amp; Benjamini–Hochberg FDR
                  </h3>
                  <p className="text-xs text-slate-500">
                    Comparing {obj2.n_fp} False Positives vs. {obj2.n_tn} True Negatives on {obj2.target_detector} (threshold &gt;= {obj2.fp_threshold_pct}%).
                  </p>
                </div>
                <div className="max-h-[460px] overflow-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="sticky top-0 bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-3 py-2.5">Feature &amp; Family</th>
                        <th className="px-2 py-2.5 text-right">FP Mean ± SD</th>
                        <th className="px-2 py-2.5 text-right">TN Mean ± SD</th>
                        <th className="px-2 py-2.5 text-right">Cliff&apos;s Delta (95% CI)</th>
                        <th className="px-2 py-2.5 text-right">Hedges&apos; g</th>
                        <th className="px-2 py-2.5 text-right">MW p</th>
                        <th className="px-2 py-2.5 text-right">BH-FDR q</th>
                        <th className="px-3 py-2.5">Direction</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                      {(obj2.univariate_table || []).map((u: any) => (
                        <tr key={u.feature} className={u.significant_fdr_005 ? 'bg-brand-50/30 dark:bg-brand-950/20' : ''}>
                          <td className="px-3 py-2 font-sans">
                            <div className="font-semibold text-slate-900 dark:text-white">{u.label}</div>
                            <div className="text-[10px] text-slate-400">{u.family}</div>
                          </td>
                          <td className="px-2 py-2 text-right">{fmtNum(u.fp_mean, 3)} ± {fmtNum(u.fp_sd, 2)}</td>
                          <td className="px-2 py-2 text-right">{fmtNum(u.tn_mean, 3)} ± {fmtNum(u.tn_sd, 2)}</td>
                          <td className="px-2 py-2 text-right font-semibold">
                            {fmtSigned(u.cliffs_delta, 3)}{' '}
                            <span className="text-[10px] font-normal text-slate-400">
                              [{fmtNum(u.cliffs_ci_low, 2)}, {fmtNum(u.cliffs_ci_high, 2)}]
                            </span>
                          </td>
                          <td className="px-2 py-2 text-right">{fmtSigned(u.hedges_g, 3)}</td>
                          <td className="px-2 py-2 text-right">{fmtNum(u.mann_whitney_p, 4)}</td>
                          <td className={`px-2 py-2 text-right font-bold ${u.significant_fdr_005 ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-500'}`}>
                            {fmtNum(u.primary_q_fdr, 4)}
                          </td>
                          <td className="px-3 py-2 font-sans text-[11px]">{u.direction}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Confounder-Adjusted Multivariable Regression + VIF */}
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <div className="card overflow-hidden">
                  <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Table 4.7: Confounder-Adjusted Logistic Regression (Odds Ratios)
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      {obj2.adjusted_regression?.method || obj2.adjusted_regression?.note}
                    </p>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-2">Predictor</th>
                          <th className="px-2 py-2 text-right">Beta</th>
                          <th className="px-2 py-2 text-right">Odds Ratio</th>
                          <th className="px-2 py-2">95% OR CI</th>
                          <th className="px-2 py-2 text-right">p-value</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {(obj2.adjusted_regression?.predictors || []).length === 0 ? (
                          <tr>
                            <td colSpan={5} className="px-4 py-6 text-center font-sans text-slate-400">
                              {obj2.adjusted_regression?.note}
                            </td>
                          </tr>
                        ) : (
                          obj2.adjusted_regression.predictors.map((p: any) => (
                            <tr key={p.predictor} className={p.is_confounder ? 'bg-slate-50/70 dark:bg-slate-950/40' : ''}>
                              <td className="px-3 py-2 font-sans">
                                <span className="font-medium">{p.label}</span>
                                {p.is_confounder && (
                                  <span className="ml-1.5 rounded bg-slate-200 px-1 py-0.5 text-[9px] uppercase text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                    Confounder
                                  </span>
                                )}
                              </td>
                              <td className="px-2 py-2 text-right">{fmtSigned(p.beta, 3)}</td>
                              <td className="px-2 py-2 text-right font-bold">{fmtNum(p.odds_ratio, 3)}</td>
                              <td className="px-2 py-2 text-slate-500">[{fmtNum(p.or_ci_low, 2)}, {fmtNum(p.or_ci_high, 2)}]</td>
                              <td className={`px-2 py-2 text-right font-bold ${p.significant_005 ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-500'}`}>
                                {fmtNum(p.p_value, 4)}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="card overflow-hidden">
                  <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Table 4.6: Multicollinearity Diagnostics (VIF &amp; Spearman |rho| &gt;= 0.60)
                    </h3>
                  </div>
                  <div className="max-h-72 overflow-y-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                        <tr>
                          <th className="px-3 py-2">Feature</th>
                          <th className="px-2 py-2 text-right">VIF</th>
                          <th className="px-3 py-2">Collinearity Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                        {(obj2.vif_table || []).map((v: any) => {
                          const vifNum = typeof v.vif === 'number' && Number.isFinite(v.vif) ? v.vif : null;
                          return (
                            <tr key={v.feature}>
                              <td className="px-3 py-2 font-sans font-medium">{v.label}</td>
                              <td className="px-2 py-2 text-right font-bold">{vifNum !== null ? vifNum.toFixed(2) : 'Inf (>100)'}</td>
                              <td className={`px-3 py-2 font-sans text-[11px] font-semibold ${
                                vifNum === null || vifNum > 10 ? 'text-red-600' : vifNum > 5 ? 'text-amber-600' : 'text-emerald-600'
                              }`}>
                                {v.status || (vifNum === null ? 'Severe Collinearity' : 'OK')}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* TAB 3: OBJECTIVE 3 (GROUPED CV ML, SHAP & CONTROLLED FEATURE ABLATION) */}
          {activeTab === 'obj3' && obj3 && (
            <div className="space-y-6">
              {obj3.status !== 'completed' ? (
                <div className="card p-6 text-sm text-amber-800 dark:text-amber-200">
                  {obj3.note}
                </div>
              ) : (
                <>
                  {/* Table 4.8: Grouped CV 4-Model Benchmark */}
                  <div className="card overflow-hidden">
                    <div className="border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                      <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                        Table 4.8: Leakage-Free Grouped Cross-Validation Model Benchmark
                      </h3>
                      <p className="text-xs text-slate-500">
                        {obj3.cv_strategy} · Best Model: <strong>{obj3.best_model_label}</strong> · SHAP: {obj3.shap_method}
                      </p>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                        <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                          <tr>
                            <th className="px-4 py-2.5">Model</th>
                            <th className="px-2 py-2.5 text-right">Features</th>
                            <th className="px-2 py-2.5 text-right">ROC-AUC</th>
                            <th className="px-2 py-2.5 text-right">PR-AUC</th>
                            <th className="px-2 py-2.5 text-right">F1</th>
                            <th className="px-2 py-2.5 text-right">Bal. Acc</th>
                            <th className="px-2 py-2.5 text-right">Precision</th>
                            <th className="px-2 py-2.5 text-right">Recall</th>
                            <th className="px-2 py-2.5 text-right">Brier</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                          {(obj3.models || []).map((m: any) => (
                            <tr key={m.key} className={m.key === obj3.best_model_key ? 'bg-brand-50/40 dark:bg-brand-950/20' : ''}>
                              <td className="px-4 py-2 font-sans font-semibold text-slate-900 dark:text-white">
                                {m.label}
                                {m.key === obj3.best_model_key && (
                                  <span className="ml-2 rounded bg-brand-100 px-1.5 py-0.5 text-[10px] text-brand-800 dark:bg-brand-900 dark:text-brand-200">
                                    Selected for SHAP &amp; Ablation
                                  </span>
                                )}
                              </td>
                              <td className="px-2 py-2 text-right">{m.n_features}</td>
                              <td className="px-2 py-2 text-right font-bold text-brand-700 dark:text-brand-300">{fmtNum(m.roc_auc, 4)}</td>
                              <td className="px-2 py-2 text-right font-bold">{fmtNum(m.pr_auc, 4)}</td>
                              <td className="px-2 py-2 text-right">{fmtNum(m.f1, 4)}</td>
                              <td className="px-2 py-2 text-right">{fmtNum(m.balanced_accuracy, 4)}</td>
                              <td className="px-2 py-2 text-right">{fmtNum(m.precision, 4)}</td>
                              <td className="px-2 py-2 text-right">{fmtNum(m.recall, 4)}</td>
                              <td className="px-2 py-2 text-right">{fmtNum(m.brier_score, 4)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  {/* Global SHAP & Family Grouped SHAP */}
                  <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    <div className="card overflow-hidden">
                      <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                        <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Table 4.9: Top Out-of-Fold Global SHAP Feature Importance
                        </h3>
                      </div>
                      <div className="max-h-96 overflow-y-auto p-4 space-y-2.5">
                        {(obj3.shap_global || []).slice(0, 15).map((s: any, idx: number) => {
                          const maxVal = obj3.shap_global[0]?.mean_abs_shap || 1;
                          const pct = Math.min(100, (s.mean_abs_shap / maxVal) * 100);
                          return (
                            <div key={s.feature} className="space-y-1 text-xs">
                              <div className="flex items-center justify-between gap-2">
                                <span className="truncate font-semibold text-slate-800 dark:text-slate-200">
                                  {idx + 1}. {s.label}
                                </span>
                                <span className="shrink-0 font-mono text-[11px] font-bold">
                                  |SHAP|={fmtNum(s.mean_abs_shap, 4)} · Perm={fmtSigned(s.perm_auc_drop, 3)}
                                </span>
                              </div>
                              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                                <div
                                  className={`h-full rounded-full ${s.feature_shap_spearman >= 0 ? 'bg-rose-500' : 'bg-blue-500'}`}
                                  style={{ width: `${Math.max(4, pct)}%` }}
                                />
                              </div>
                              <div className="flex justify-between text-[10px] text-slate-400">
                                <span>{s.family}</span>
                                <span>{s.direction}</span>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    <div className="card overflow-hidden">
                      <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
                        <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Grouped Feature-Family SHAP Share (Table 3.3 Families)
                        </h3>
                      </div>
                      <div className="p-4 space-y-3">
                        {(obj3.shap_families || []).map((f: any) => (
                          <div key={f.family} className="space-y-1 text-xs">
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-slate-800 dark:text-slate-200">{f.family}</span>
                              <span className="font-mono font-bold text-indigo-700 dark:text-indigo-300">
                                {fmtNum(f.share_pct, 1)}% ({f.feature_count} feats)
                              </span>
                            </div>
                            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                              <div className="h-full rounded-full bg-indigo-500" style={{ width: `${Math.max(3, f.share_pct)}%` }} />
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* Table 4.10: Controlled Feature Ablation */}
                  <div className="card overflow-hidden">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                      <div>
                        <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                          Table 4.10: Controlled Feature Ablation Experiments (Identical Grouped CV Folds)
                        </h3>
                        <p className="text-xs text-slate-500">
                          Paired Delta ROC-AUC with 95% Clustered Bootstrap CIs &amp; Holm-adjusted McNemar p-values.
                        </p>
                      </div>
                      <select
                        value={ablationFilter}
                        onChange={(e) => setAblationFilter(e.target.value as any)}
                        className="input-field w-52 py-1 text-xs"
                      >
                        <option value="all">All Ablation Configs</option>
                        <option value="leave_one_group_out">Leave-One-Group-Out (LOGO)</option>
                        <option value="single_group_only">Single-Group Models Only</option>
                      </select>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                        <thead className="bg-slate-50 text-left text-[10px] font-semibold uppercase text-slate-500 dark:bg-slate-950">
                          <tr>
                            <th className="px-4 py-2.5">Configuration</th>
                            <th className="px-2 py-2.5 text-right">Feats</th>
                            <th className="px-2 py-2.5 text-right">ROC-AUC</th>
                            <th className="px-2 py-2.5 text-right">Delta ROC-AUC (95% CI)</th>
                            <th className="px-2 py-2.5 text-right">PR-AUC</th>
                            <th className="px-2 py-2.5 text-right">F1</th>
                            <th className="px-2 py-2.5 text-right">McNemar p (Holm)</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 font-mono dark:divide-slate-800">
                          {(obj3.ablation_results || [])
                            .filter((a: any) =>
                              ablationFilter === 'all' ? true : a.config_type === 'baseline' || a.config_type === ablationFilter
                            )
                            .map((a: any, idx: number) => (
                              <tr key={idx} className={a.config_type === 'baseline' ? 'bg-slate-50 font-semibold dark:bg-slate-950' : ''}>
                                <td className="px-4 py-2 font-sans font-medium text-slate-900 dark:text-white">{a.config_name}</td>
                                <td className="px-2 py-2 text-right">{a.n_features}</td>
                                <td className="px-2 py-2 text-right font-bold">{fmtNum(a.roc_auc, 4)}</td>
                                <td className={`px-2 py-2 text-right font-bold ${
                                  (a.delta_roc_auc ?? 0) < -0.01 ? 'text-rose-700 dark:text-rose-300' : (a.delta_roc_auc ?? 0) > 0.01 ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-500'
                                }`}>
                                  {fmtSigned(a.delta_roc_auc, 4)}{' '}
                                  <span className="text-[10px] font-normal text-slate-400">
                                    [{fmtNum(a.delta_roc_ci_low ?? 0, 3)}, {fmtNum(a.delta_roc_ci_high ?? 0, 3)}]
                                  </span>
                                </td>
                                <td className="px-2 py-2 text-right">{fmtNum(a.pr_auc, 4)}</td>
                                <td className="px-2 py-2 text-right">{fmtNum(a.f1, 4)}</td>
                                <td className="px-2 py-2 text-right">{fmtNum(a.mcnemar_p_holm ?? 1, 4)}</td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          {/* TAB 4: CHAPTER 4 & 5 EMPIRICAL REPORT */}
          {activeTab === 'report' && (
            <div className="card overflow-hidden">
              <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3 dark:border-slate-800">
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                  Auto-Generated Chapter 4 &amp; Chapter 5 Empirical Findings Summary (Markdown)
                </h3>
                <button type="button" onClick={handleCopyMarkdown} className="btn-secondary px-3 py-1 text-xs">
                  <Copy className="h-3.5 w-3.5" />
                  {copiedMd ? 'Copied!' : 'Copy Markdown'}
                </button>
              </div>
              <pre className="max-h-[640px] overflow-auto whitespace-pre-wrap p-5 font-mono text-xs leading-relaxed text-slate-800 dark:text-slate-200">
                {activeRun.summary_markdown}
              </pre>
            </div>
          )}
        </>
      )}

      {/* On-Screen Preview Modal for Generated Manuscript or Defense Guide */}
      {previewModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
              <h3 className="truncate text-sm font-bold text-slate-900 dark:text-white">{previewModal.title}</h3>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(previewModal.markdown);
                      setCopiedPreview(true);
                      window.setTimeout(() => setCopiedPreview(false), 2000);
                    } catch {
                      // ignore
                    }
                  }}
                  className="btn-secondary px-2.5 py-1 text-xs"
                >
                  <Copy className="h-3.5 w-3.5" />
                  {copiedPreview ? 'Copied!' : 'Copy Text'}
                </button>
                {previewModal.downloadUrl && previewModal.filename && (
                  <button
                    type="button"
                    onClick={() => triggerArtifactDownload(previewModal.downloadUrl!, previewModal.filename!)}
                    className="btn-primary px-3 py-1 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Download .docx Again
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setPreviewModal(null)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-auto whitespace-pre-wrap p-5 font-mono text-xs leading-relaxed text-slate-800 dark:text-slate-200">
              {previewModal.markdown}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
};
