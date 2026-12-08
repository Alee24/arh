import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileCheck2,
  FileText,
  HardDrive,
  Library,
  Loader2,
  Play,
  PlusCircle,
  RefreshCw,
} from 'lucide-react';
import { apiDownloadBlob, apiRequest, formatBytes, formatDuration } from '../lib/api';
import { SimpleBarChart } from '../components/SimpleBarChart';
import { StatusBadge } from '../components/StatusBadge';
import type { Repository } from '../types';

interface DashboardSummary {
  metrics: {
    registered_repositories: number;
    discovered_submissions: number;
    eligible_documents: number;
    eligible_historical_documents?: number;
    processed_documents: number;
    downloaded_documents: number;
    original_documents_retained?: number;
    extracted_excerpts: number;
    extracted_100_words?: number;
    extracted_250_words?: number;
    extracted_500_words?: number;
    extracted_1000_words?: number;
    txt_files_saved?: number;
    imported_detector_results?: number;
    total_collected_words: number;
    rejected_samples: number;
    duplicate_samples: number;
    failed_downloads: number;
    duplicate_documents: number;
    total_storage_bytes: number;
    temp_storage_bytes?: number;
    active_harvesting_jobs: number;
    research_datasets: number;
  };
  disk: {
    data_dir: string;
    total_bytes: number;
    used_bytes: number;
    free_bytes: number;
  };
  documents_by_year: { year: string; count: number }[];
  documents_by_institution: { institution: string; count: number }[];
  documents_by_discipline: { discipline: string; count: number }[];
  documents_by_format: { format: string; count: number }[];
  excerpts_by_length: { length: string; count: number }[];
  excerpts_by_section: { section: string; count: number }[];
  quality_distribution: { bucket: string; count: number }[];
  split_distribution: { split: string; count: number }[];
  recent_jobs: any[];
}

export const DashboardPage: React.FC = () => {
  const navigate = useNavigate();
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoIds, setSelectedRepoIds] = useState<Set<number>>(new Set());
  const [downloadingRepoId, setDownloadingRepoId] = useState<number | null>(null);
  const [downloadingCsvKey, setDownloadingCsvKey] = useState<string | null>(null);
  const [downloadingBulkZip, setDownloadingBulkZip] = useState(false);
  const [harvestingKey, setHarvestingKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, repoList] = await Promise.all([
        apiRequest<DashboardSummary>('/api/dashboard/summary'),
        apiRequest<Repository[]>('/api/repositories'),
      ]);
      setData(res);
      setRepos(repoList || []);
    } catch (err: any) {
      setError(err.message || 'Failed to load dashboard.');
    } finally {
      setLoading(false);
    }
  };

  const toggleRepoSelect = (repoId: number) => {
    setSelectedRepoIds((prev) => {
      const next = new Set(prev);
      if (next.has(repoId)) next.delete(repoId);
      else next.add(repoId);
      return next;
    });
  };

  const allReposSelected = repos.length > 0 && repos.every((r) => selectedRepoIds.has(r.id));
  const toggleSelectAllRepos = () => {
    if (allReposSelected) {
      setSelectedRepoIds(new Set());
    } else {
      setSelectedRepoIds(new Set(repos.map((r) => r.id)));
    }
  };

  const handleDownloadRepoDocuments = async (repo: Repository) => {
    setError(null);
    setDownloadingRepoId(repo.id);
    try {
      await apiDownloadBlob('/api/documents/download-files', `repo_${repo.id}_documents.zip`, {
        method: 'POST',
        body: JSON.stringify({
          download_all_matching: true,
          repository_id: repo.id,
          preserve_folders: true,
        }),
      });
    } catch (err: any) {
      setError(err.message || 'Failed to download repository documents.');
    } finally {
      setDownloadingRepoId(null);
    }
  };

  const handleDownloadBulkRepoFiles = async (useAll: boolean) => {
    setError(null);
    setDownloadingBulkZip(true);
    try {
      const ids = useAll ? null : Array.from(selectedRepoIds);
      await apiDownloadBlob('/api/documents/download-files', 'all_repositories_documents.zip', {
        method: 'POST',
        body: JSON.stringify({
          download_all_matching: true,
          repository_ids: ids && ids.length > 0 ? ids : null,
          preserve_folders: true,
        }),
      });
    } catch (err: any) {
      setError(err.message || 'Failed to download files for selected repositories.');
    } finally {
      setDownloadingBulkZip(false);
    }
  };

  const handleDownloadExcerptsCsv = async (
    repoIds: number[] | null,
    key: string,
    nameTag: string,
    exportFormat: 'csv' | 'document_summary_csv' | 'research_csv' | 'detector_csv' | 'research_bundle_zip' = 'csv'
  ) => {
    setError(null);
    setDownloadingCsvKey(key);
    try {
      const suffixMap: Record<string, string> = {
        csv: 'thesis_excerpts_stylometrics_ai.csv',
        document_summary_csv: 'per_document_stylometrics_ai.csv',
        research_csv: 'research_dataset.csv',
        detector_csv: 'detector_testing_dataset.csv',
        research_bundle_zip: 'research_dataset_bundle.zip',
      };
      await apiDownloadBlob('/api/excerpts/export', `${nameTag}_${suffixMap[exportFormat]}`, {
        method: 'POST',
        body: JSON.stringify({
          format: exportFormat,
          dataset_name: nameTag,
          repository_ids: repoIds && repoIds.length > 0 ? repoIds : null,
          auto_extract_missing: true,
          validation_status: 'accepted',
          include_linguistic_features: true,
        }),
      });
      await load();
    } catch (err: any) {
      setError(err.message || 'Failed to export dataset.');
    } finally {
      setDownloadingCsvKey(null);
    }
  };

  const handleLaunchFastUnlimitedHarvest = async (repoIds: number[], key: string) => {
    if (repoIds.length === 0) return;
    setError(null);
    setHarvestingKey(key);
    try {
      for (const rid of repoIds) {
        await apiRequest('/api/jobs', {
          method: 'POST',
          body: JSON.stringify({
            repository_id: rid,
            job_type: 'harvest',
            operating_mode: 'combined',
            allowed_formats: ['pdf', 'docx'],
            concurrency: 12,
            rate_limit_rps: 10.0,
            max_items: null,
            extraction_config: {
              word_lengths: [100, 250, 500, 1000],
              excerpts_per_document: 1,
              extraction_strategy: 'middle_body',
              extraction_method: 'exact_word_count',
              retain_original_documents: true,
              random_seed: 42,
              cutoff_date: '2021-01-01',
            },
          }),
        });
      }
      navigate('/jobs');
    } catch (err: any) {
      setError(err.message || 'Failed to launch unlimited high-speed harvest.');
    } finally {
      setHarvestingKey(null);
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, []);

  const m = data?.metrics;
  const statCards = [
    { label: 'Registered Repositories', value: m?.registered_repositories ?? 0, icon: Library, tone: 'text-brand-600' },
    { label: 'Discovered Documents', value: m?.discovered_submissions ?? 0, icon: FileText, tone: 'text-indigo-600' },
    { label: 'Eligible Historical (<2021)', value: m?.eligible_historical_documents ?? m?.eligible_documents ?? 0, icon: Database, tone: 'text-sky-600' },
    { label: 'Processed Documents', value: m?.processed_documents ?? 0, icon: CheckCircle2, tone: 'text-emerald-600' },
    { label: 'Failed Documents', value: m?.failed_downloads ?? 0, icon: AlertTriangle, tone: 'text-red-500' },
    { label: 'Extracted Excerpts', value: m?.extracted_excerpts ?? 0, icon: FileCheck2, tone: 'text-brand-600' },
    { label: 'Total Extracted Words', value: m?.total_collected_words ?? 0, icon: BookOpen, tone: 'text-teal-600' },
    { label: 'Rejected / Duplicate', value: `${(m?.rejected_samples ?? 0).toLocaleString()} / ${(m?.duplicate_samples ?? 0).toLocaleString()}`, icon: Copy, tone: 'text-purple-600' },
    { label: 'Originals Retained', value: m?.original_documents_retained ?? 0, icon: HardDrive, tone: 'text-slate-700 dark:text-slate-300' },
    { label: 'Temp Storage / Active Jobs', value: `${formatBytes(m?.temp_storage_bytes ?? 0)} · ${m?.active_harvesting_jobs ?? 0}`, icon: Activity, tone: 'text-amber-600' },
  ];

  const diskPct = data?.disk.total_bytes
    ? Math.round((data.disk.used_bytes / data.disk.total_bytes) * 100)
    : 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">Research Dashboard</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Academic corpus collection metrics, excerpt quality distributions, leak-free split balances, and repository downloads.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={load} className="btn-secondary">
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <Link to="/excerpts" className="btn-secondary">
            <FileCheck2 className="h-4 w-4" />
            Excerpt Review
          </Link>
          <Link to="/repositories/add" className="btn-primary">
            <PlusCircle className="h-4 w-4" />
            Add & Configure Repository
          </Link>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* KPI Grid (Section 17) */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {statCards.map((card) => {
          const Icon = card.icon;
          return (
            <div key={card.label} className="card p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  {card.label}
                </span>
                <Icon className={`h-4 w-4 ${card.tone}`} />
              </div>
              <div className="mt-2 text-xl font-bold text-slate-900 dark:text-white">
                {typeof card.value === 'number' ? card.value.toLocaleString() : card.value}
              </div>
            </div>
          );
        })}
      </div>

      {/* Per-Word-Length Excerpt Counts Strip (Section 15) */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { label: '100-Word Samples', val: m?.extracted_100_words ?? 0 },
          { label: '250-Word Samples', val: m?.extracted_250_words ?? 0 },
          { label: '500-Word Samples', val: m?.extracted_500_words ?? 0 },
          { label: '1,000-Word Samples', val: m?.extracted_1000_words ?? 0 },
        ].map((item) => (
          <div key={item.label} className="card flex items-center justify-between px-4 py-3">
            <span className="text-xs font-medium text-slate-500 dark:text-slate-400">{item.label}</span>
            <span className="font-mono text-base font-bold text-brand-700 dark:text-brand-400">
              {item.val.toLocaleString()}
            </span>
          </div>
        ))}
      </div>

      {/* Excerpt & Corpus Distribution Charts (Section 17) */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-4">
        <SimpleBarChart
          title="Excerpts by Word Length"
          subtitle="100 / 250 / 500 / 1,000-word buckets"
          data={(data?.excerpts_by_length || []).map((x) => ({ label: x.length, value: x.count }))}
        />
        <SimpleBarChart
          title="Excerpts by Academic Section"
          subtitle="Segmented eligible body sections"
          data={(data?.excerpts_by_section || []).map((x) => ({ label: x.section, value: x.count }))}
        />
        <SimpleBarChart
          title="Text Quality Distribution"
          subtitle="12-metric excerpt validation scores"
          data={(data?.quality_distribution || []).map((x) => ({ label: x.bucket, value: x.count }))}
        />
        <SimpleBarChart
          title="Dataset Split Distribution"
          subtitle="Leak-free train / validation / test"
          data={(data?.split_distribution || []).map((x) => ({ label: x.split, value: x.count }))}
        />
      </div>

      {/* Document Provenance Charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <SimpleBarChart
          title="Documents by Publication Year"
          subtitle="Grouped by original publication date"
          data={(data?.documents_by_year || []).map((x) => ({ label: x.year, value: x.count }))}
        />
        <SimpleBarChart
          title="Documents by Institution"
          subtitle="Top contributing university repositories"
          data={(data?.documents_by_institution || []).map((x) => ({ label: x.institution, value: x.count }))}
        />
        <SimpleBarChart
          title="Documents by Discipline"
          subtitle="Academic faculties & departments"
          data={(data?.documents_by_discipline || []).map((x) => ({ label: x.discipline, value: x.count }))}
        />
      </div>

      {/* Registered Repositories — Checkbox Multi-Select CSV & ZIP Downloads */}
      {repos.length > 0 && (() => {
        const selectedRepos = repos.filter((r) => selectedRepoIds.has(r.id));
        const selectedExcerptsCount = selectedRepos.reduce((acc, r) => acc + (r.stats?.extracted_excerpts ?? 0), 0);
        const selectedFilesCount = selectedRepos.reduce((acc, r) => acc + (r.stats?.downloaded_files ?? 0), 0);
        const totalExcerptsAcrossRepos = repos.reduce((acc, r) => acc + (r.stats?.extracted_excerpts ?? 0), 0);
        const totalFilesAcrossRepos = repos.reduce((acc, r) => acc + (r.stats?.downloaded_files ?? 0), 0);

        return (
        <div className="card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Scanned Repositories — Stylometric, Linguistic & AI Predictability CSV Downloads
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Check one, several, or all repositories to export the complete 96-column dataset CSV (metadata, verbatim excerpts, 19 stylometric metrics, 19 linguistic/POS/readability metrics, and 12 AI predictability scores), a 1-row-per-file Document Summary CSV, or raw PDF/DOCX files as a ZIP.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {selectedRepoIds.size > 0 && (
                <button
                  type="button"
                  disabled={harvestingKey !== null}
                  onClick={() => handleLaunchFastUnlimitedHarvest(Array.from(selectedRepoIds), 'selected_harvest')}
                  className="btn-primary bg-emerald-600 py-1.5 text-xs hover:bg-emerald-700"
                  title="Launch unlimited high-speed streaming harvest (12x parallel · files + excerpts + AI scores) for checked repositories"
                >
                  {harvestingKey === 'selected_harvest' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  {harvestingKey === 'selected_harvest'
                    ? 'Launching...'
                    : `Harvest All Docs (${selectedRepoIds.size} repos)`}
                </button>
              )}
              <button
                type="button"
                disabled={selectedRepoIds.size === 0 || downloadingCsvKey !== null}
                onClick={() =>
                  handleDownloadExcerptsCsv(
                    Array.from(selectedRepoIds),
                    'selected_csv',
                    `selected_${selectedRepoIds.size}_repos`,
                    'csv'
                  )
                }
                className="btn-primary py-1.5 text-xs"
                title="Download 96-column CSV with excerpts, stylometrics, linguistics & AI predictability scores for checked repositories"
              >
                {downloadingCsvKey === 'selected_csv' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FileCheck2 className="h-3.5 w-3.5" />
                )}
                {downloadingCsvKey === 'selected_csv'
                  ? 'Building CSV...'
                  : `Selected Excerpts + AI CSV (${selectedRepoIds.size} repos · ${selectedExcerptsCount.toLocaleString()})`}
              </button>
              <button
                type="button"
                disabled={
                  (totalExcerptsAcrossRepos === 0 && totalFilesAcrossRepos === 0) ||
                  downloadingCsvKey !== null
                }
                onClick={() => handleDownloadExcerptsCsv(null, 'all_csv', 'all_repositories', 'csv')}
                className="btn-secondary py-1.5 text-xs"
                title="Download 96-column CSV with excerpts, stylometrics, linguistics & AI predictability scores from ALL repositories"
              >
                {downloadingCsvKey === 'all_csv' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {downloadingCsvKey === 'all_csv'
                  ? 'Building All CSV...'
                  : `All Excerpts + AI CSV (${totalExcerptsAcrossRepos.toLocaleString()})`}
              </button>
              <button
                type="button"
                disabled={
                  (totalExcerptsAcrossRepos === 0 && totalFilesAcrossRepos === 0) ||
                  downloadingCsvKey !== null
                }
                onClick={() =>
                  handleDownloadExcerptsCsv(
                    selectedRepoIds.size > 0 ? Array.from(selectedRepoIds) : null,
                    'doc_summary_csv',
                    selectedRepoIds.size > 0 ? `selected_${selectedRepoIds.size}_repos` : 'all_repositories',
                    'document_summary_csv'
                  )
                }
                className="btn-secondary py-1.5 text-xs"
                title="Download 1-row-per-file CSV with per-document stylometric, linguistic & AI predictability scores"
              >
                {downloadingCsvKey === 'doc_summary_csv' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Activity className="h-3.5 w-3.5" />
                )}
                {downloadingCsvKey === 'doc_summary_csv'
                  ? 'Scoring Files...'
                  : selectedRepoIds.size > 0
                  ? `Selected Per-File AI CSV`
                  : `All Per-File AI CSV`}
              </button>
              <button
                type="button"
                disabled={
                  (totalExcerptsAcrossRepos === 0 && totalFilesAcrossRepos === 0) ||
                  downloadingCsvKey !== null
                }
                onClick={() =>
                  handleDownloadExcerptsCsv(
                    selectedRepoIds.size > 0 ? Array.from(selectedRepoIds) : null,
                    'research_bundle',
                    selectedRepoIds.size > 0 ? `selected_${selectedRepoIds.size}_repos` : 'all_repositories',
                    'research_bundle_zip'
                  )
                }
                className="btn-secondary py-1.5 text-xs"
                title="Download complete research_dataset/ ZIP tree (pure UTF-8 TXT files + 38-col CSVs + detector_testing_dataset.csv + manifest)"
              >
                {downloadingCsvKey === 'research_bundle' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {downloadingCsvKey === 'research_bundle' ? 'Packaging...' : 'Research Dataset (TXT+CSV ZIP)'}
              </button>
              <button
                type="button"
                disabled={
                  (totalExcerptsAcrossRepos === 0 && totalFilesAcrossRepos === 0) ||
                  downloadingCsvKey !== null
                }
                onClick={() =>
                  handleDownloadExcerptsCsv(
                    selectedRepoIds.size > 0 ? Array.from(selectedRepoIds) : null,
                    'detector_csv',
                    selectedRepoIds.size > 0 ? `selected_${selectedRepoIds.size}_repos` : 'all_repositories',
                    'detector_csv'
                  )
                }
                className="btn-secondary py-1.5 text-xs"
                title="Download simplified 14-column detector_testing_dataset.csv with empty detector columns ready for external AI text detectors"
              >
                {downloadingCsvKey === 'detector_csv' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FileText className="h-3.5 w-3.5" />
                )}
                {downloadingCsvKey === 'detector_csv' ? 'Exporting...' : 'Detector Testing CSV'}
              </button>
              <button
                type="button"
                disabled={
                  (selectedRepoIds.size > 0 ? selectedFilesCount === 0 : totalFilesAcrossRepos === 0) ||
                  downloadingBulkZip
                }
                onClick={() => handleDownloadBulkRepoFiles(selectedRepoIds.size === 0)}
                className="btn-secondary py-1.5 text-xs"
                title="Download actual PDF/DOCX files from checked repositories (or all repositories if none checked)"
              >
                {downloadingBulkZip ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {downloadingBulkZip
                  ? 'Packaging ZIP...'
                  : selectedRepoIds.size > 0
                  ? `Selected Files ZIP (${selectedFilesCount})`
                  : `All Files ZIP (${totalFilesAcrossRepos})`}
              </button>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
                <tr>
                  <th className="w-11 px-4 py-3">
                    <input
                      type="checkbox"
                      checked={allReposSelected}
                      onChange={toggleSelectAllRepos}
                      title="Select all repositories"
                      aria-label="Select all repositories"
                      className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                    />
                  </th>
                  <th className="px-4 py-3">Repository</th>
                  <th className="px-4 py-3">Platform</th>
                  <th className="px-4 py-3">Extracted Thesis Excerpts</th>
                  <th className="px-4 py-3">Retained Files</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {repos.map((repo) => {
                  const dlCount = repo.stats?.downloaded_files ?? 0;
                  const exCount = repo.stats?.extracted_excerpts ?? 0;
                  const wordsCount = repo.stats?.collected_words ?? 0;
                  const isBusyZip = downloadingRepoId === repo.id;
                  const isBusyCsv = downloadingCsvKey === `repo_${repo.id}`;
                  const isChecked = selectedRepoIds.has(repo.id);
                  return (
                    <tr
                      key={repo.id}
                      className={`hover:bg-slate-50 dark:hover:bg-slate-800/40 ${
                        isChecked ? 'bg-brand-50/40 dark:bg-brand-950/20' : ''
                      }`}
                    >
                      <td className="px-4 py-3">
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={() => toggleRepoSelect(repo.id)}
                          aria-label={`Select ${repo.name}`}
                          className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                        />
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-900 dark:text-slate-100">{repo.name}</div>
                        <a
                          href={repo.entry_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 font-mono text-[11px] text-brand-600 hover:underline dark:text-brand-400"
                        >
                          {repo.entry_url}
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-600 dark:text-slate-400">
                        {repo.platform_type}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs">
                        <span className="font-semibold text-brand-700 dark:text-brand-400">
                          {exCount.toLocaleString()} excerpts
                        </span>
                        {wordsCount > 0 && (
                          <div className="text-[10px] text-slate-400">{wordsCount.toLocaleString()} words</div>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                        {dlCount.toLocaleString()} files
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                          <button
                            type="button"
                            disabled={harvestingKey !== null}
                            onClick={() => handleLaunchFastUnlimitedHarvest([repo.id], `harvest_${repo.id}`)}
                            className="btn-secondary border-emerald-300 py-1 text-xs text-emerald-700 hover:bg-emerald-50 dark:border-emerald-800 dark:text-emerald-300 dark:hover:bg-emerald-950"
                            title="Scan and harvest ALL documents in this repository at high speed (unlimited · 12x concurrency)"
                          >
                            {harvestingKey === `harvest_${repo.id}` ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Play className="h-3.5 w-3.5" />
                            )}
                            Harvest All
                          </button>
                          <Link to={`/explorer?repoId=${repo.id}`} className="btn-secondary py-1 text-xs">
                            Explore
                          </Link>
                          <button
                            type="button"
                            disabled={(exCount === 0 && dlCount === 0) || isBusyCsv}
                            onClick={() =>
                              handleDownloadExcerptsCsv(
                                [repo.id],
                                `repo_${repo.id}`,
                                repo.name.replace(/[^A-Za-z0-9]+/g, '_').slice(0, 40),
                                'csv'
                              )
                            }
                            className="btn-primary py-1 text-xs"
                            title="Download 96-column CSV with excerpts, stylometrics, linguistics & AI predictability scores for this repository"
                          >
                            {isBusyCsv ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <FileCheck2 className="h-3.5 w-3.5" />
                            )}
                            {isBusyCsv ? 'CSV...' : `Excerpts + AI CSV (${exCount})`}
                          </button>
                          <button
                            type="button"
                            disabled={(exCount === 0 && dlCount === 0) || downloadingCsvKey === `repo_doc_${repo.id}`}
                            onClick={() =>
                              handleDownloadExcerptsCsv(
                                [repo.id],
                                `repo_doc_${repo.id}`,
                                repo.name.replace(/[^A-Za-z0-9]+/g, '_').slice(0, 40),
                                'document_summary_csv'
                              )
                            }
                            className="btn-secondary py-1 text-xs"
                            title="Download 1-row-per-file stylometric, linguistic & AI predictability CSV for this repository"
                          >
                            {downloadingCsvKey === `repo_doc_${repo.id}` ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Activity className="h-3.5 w-3.5" />
                            )}
                            {downloadingCsvKey === `repo_doc_${repo.id}` ? 'Scoring...' : 'Per-File CSV'}
                          </button>
                          <button
                            type="button"
                            disabled={dlCount === 0 || isBusyZip}
                            onClick={() => handleDownloadRepoDocuments(repo)}
                            className="btn-secondary py-1 text-xs"
                            title="Download actual PDF/DOCX files from this repository as ZIP"
                          >
                            {isBusyZip ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Download className="h-3.5 w-3.5" />
                            )}
                            {isBusyZip ? 'ZIP...' : `Files (${dlCount})`}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
        );
      })()}

      {/* Active & Recent Jobs + Storage Health */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="card overflow-hidden lg:col-span-2">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Recent Extraction & Harvesting Jobs</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">Live progress across excerpt-only, full-download, and combined runs</p>
            </div>
            <Link to="/jobs" className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-400">
              View all jobs
            </Link>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
                <tr>
                  <th className="px-5 py-3">Repository</th>
                  <th className="px-4 py-3">Mode</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Docs / Excerpts</th>
                  <th className="px-4 py-3">Words</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {(data?.recent_jobs || []).length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-5 py-8 text-center text-xs text-slate-400">
                      No jobs launched yet. Register a repository to begin excerpt extraction or harvesting.
                    </td>
                  </tr>
                ) : (
                  data!.recent_jobs.map((job) => (
                    <tr key={job.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                      <td className="px-5 py-3 font-medium text-slate-900 dark:text-slate-100">
                        {job.repository_name}
                      </td>
                      <td className="px-4 py-3 font-mono text-[11px] uppercase text-slate-600 dark:text-slate-400">
                        {(job.operating_mode || 'excerpt_only').replace(/_/g, ' ')}
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={job.status} />
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-600 dark:text-slate-300">
                        {job.downloads_completed}/{job.total_eligible} docs · {job.excerpts_extracted || 0} excerpts
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-500 dark:text-slate-400">
                        {job.status === 'running' ? formatDuration(job.eta_seconds) : (job.words_collected || 0).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card flex flex-col justify-between p-5">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Storage Volume Health</h2>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Data root: <span className="font-mono">{data?.disk.data_dir || 'datasets/'}</span>
            </p>
            <div className="mt-5">
              <div className="mb-1.5 flex justify-between text-xs">
                <span className="font-medium text-slate-700 dark:text-slate-300">Disk utilization</span>
                <span className="font-mono text-slate-500">{diskPct}%</span>
              </div>
              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                <div
                  className={`h-full rounded-full ${diskPct > 85 ? 'bg-red-600' : 'bg-brand-600'}`}
                  style={{ width: `${Math.min(diskPct, 100)}%` }}
                />
              </div>
              <dl className="mt-4 space-y-2 text-xs">
                <div className="flex justify-between">
                  <dt className="text-slate-500 dark:text-slate-400">Available space</dt>
                  <dd className="font-mono font-medium text-slate-900 dark:text-slate-100">
                    {formatBytes(data?.disk.free_bytes)}
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-slate-500 dark:text-slate-400">Total volume</dt>
                  <dd className="font-mono text-slate-700 dark:text-slate-300">
                    {formatBytes(data?.disk.total_bytes)}
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-slate-500 dark:text-slate-400">Prepared datasets</dt>
                  <dd className="font-mono font-medium text-slate-900 dark:text-slate-100">
                    {m?.research_datasets ?? 0}
                  </dd>
                </div>
              </dl>
            </div>
          </div>

          <div className="mt-6 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
            Default Mode A (Excerpt Extraction Only) deletes temporary original documents immediately after extraction and labels pre-cutoff historical prose as <span className="font-mono">candidate_human</span>.
          </div>
        </div>
      </div>
    </div>
  );
};
