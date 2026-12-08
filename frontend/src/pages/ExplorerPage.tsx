import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  FileText,
  Folder,
  FolderOpen,
  Play,
  RefreshCw,
} from 'lucide-react';
import { apiDownloadBlob, apiRequest, formatBytes } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { Repository } from '../types';

export const ExplorerPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<number | null>(null);
  const [hierarchy, setHierarchy] = useState<any | null>(null);
  const [loading, setLoading] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [downloadingRepoZip, setDownloadingRepoZip] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(new Set());
  const [checkedComms, setCheckedComms] = useState<Set<number>>(new Set());
  const [checkedColls, setCheckedColls] = useState<Set<number>>(new Set());
  const [checkedSubs, setCheckedSubs] = useState<Set<number>>(new Set());
  const [activeSub, setActiveSub] = useState<any | null>(null);

  // Date filter for preview / harvest
  const [dateField, setDateField] = useState('publication');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [publishedBefore, setPublishedBefore] = useState('');
  const [excludeMissing, setExcludeMissing] = useState(false);
  const [maxItems, setMaxItems] = useState('');
  const [previewResult, setPreviewResult] = useState<any | null>(null);

  useEffect(() => {
    apiRequest<Repository[]>('/api/repositories')
      .then((list) => {
        setRepos(list);
        const qId = Number(searchParams.get('repoId'));
        if (qId && list.some((r) => r.id === qId)) {
          setSelectedRepoId(qId);
        } else if (list.length > 0) {
          setSelectedRepoId(list[0].id);
        }
      })
      .catch((err) => setError(err.message));
  }, [searchParams]);

  const loadHierarchy = async (repoId: number) => {
    setLoading(true);
    setError(null);
    setPreviewResult(null);
    try {
      const data = await apiRequest<any>(`/api/repositories/${repoId}/hierarchy?include_submissions=true`);
      setHierarchy(data);
      const exp = new Set<string>();
      (data.communities || []).forEach((c: any) => exp.add(`comm-${c.id}`));
      setExpandedNodes(exp);
      setCheckedComms(new Set());
      setCheckedColls(new Set());
      setCheckedSubs(new Set());
      setActiveSub(null);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (selectedRepoId) {
      loadHierarchy(selectedRepoId);
    }
  }, [selectedRepoId]);

  const handleDiscover = async (incremental: boolean) => {
    if (!selectedRepoId) return;
    setDiscovering(true);
    setError(null);
    try {
      const qs = new URLSearchParams({
        incremental: String(incremental),
      });
      const parsed = maxItems.trim() ? parseInt(maxItems.trim(), 10) : 0;
      if (parsed > 0 && !Number.isNaN(parsed)) {
        qs.set('max_items', String(parsed));
      }
      await apiRequest(`/api/repositories/${selectedRepoId}/discover?${qs.toString()}`, {
        method: 'POST',
      });
      await loadHierarchy(selectedRepoId);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDiscovering(false);
    }
  };

  const handlePreviewEligible = async () => {
    if (!selectedRepoId) return;
    setError(null);
    try {
      const res = await apiRequest<any>(`/api/repositories/${selectedRepoId}/preview-eligible`, {
        method: 'POST',
        body: JSON.stringify({
          selected_community_ids: Array.from(checkedComms),
          selected_collection_ids: Array.from(checkedColls),
          selected_submission_ids: Array.from(checkedSubs),
          date_filter: {
            date_field: dateField,
            start_date: startDate || null,
            end_date: endDate || null,
            published_before: publishedBefore || null,
            exclude_missing_or_ambiguous: excludeMissing,
          },
          allowed_formats: hierarchy?.repository?.allowed_formats || ['pdf'],
          include_supplementary: Boolean(hierarchy?.repository?.include_supplementary),
        }),
      });
      setPreviewResult(res);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleLaunchHarvest = async () => {
    if (!selectedRepoId) return;
    setError(null);
    try {
      const parsedMax = maxItems.trim() ? parseInt(maxItems.trim(), 10) : null;
      await apiRequest('/api/jobs', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: selectedRepoId,
          job_type: 'harvest',
          selected_community_ids: Array.from(checkedComms),
          selected_collection_ids: Array.from(checkedColls),
          selected_submission_ids: Array.from(checkedSubs),
          date_filter_config: {
            date_field: dateField,
            start_date: startDate || null,
            end_date: endDate || null,
            published_before: publishedBefore || null,
            exclude_missing_or_ambiguous: excludeMissing,
          },
          allowed_formats: hierarchy?.repository?.allowed_formats || ['pdf', 'docx'],
          include_supplementary: Boolean(hierarchy?.repository?.include_supplementary),
          concurrency: Math.max(Number(hierarchy?.repository?.concurrency_limit || 8), 8),
          rate_limit_rps: Math.max(Number(hierarchy?.repository?.rate_limit_rps || 6), 6),
          max_items: parsedMax && !Number.isNaN(parsedMax) && parsedMax > 0 ? parsedMax : null,
        }),
      });
      navigate('/jobs');
    } catch (err: any) {
      setError(err.message);
    }
  };

  const toggleExpand = (key: string) => {
    setExpandedNodes((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const toggleNum = (setter: React.Dispatch<React.SetStateAction<Set<number>>>, id: number) => {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderSubmission = (sub: any) => (
    <div
      key={sub.id}
      onClick={() => setActiveSub(sub)}
      className={`flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-xs transition ${
        activeSub?.id === sub.id
          ? 'bg-brand-50 text-brand-800 dark:bg-brand-900/40 dark:text-brand-200'
          : 'hover:bg-slate-100 dark:hover:bg-slate-800/70'
      }`}
    >
      <input
        type="checkbox"
        checked={checkedSubs.has(sub.id)}
        onClick={(e) => e.stopPropagation()}
        onChange={() => toggleNum(setCheckedSubs, sub.id)}
        className="rounded border-slate-300 text-brand-600"
      />
      <FileText className="h-3.5 w-3.5 shrink-0 text-slate-400" />
      <span className="truncate font-medium">{sub.title}</span>
      {sub.dates?.publication?.iso && (
        <span className="ml-auto shrink-0 font-mono text-[11px] text-slate-400">
          {sub.dates.publication.iso}
        </span>
      )}
    </div>
  );

  const renderCollection = (col: any) => {
    const key = `coll-${col.id}`;
    const open = expandedNodes.has(key);
    return (
      <div key={col.id} className="my-1">
        <div className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-slate-100 dark:hover:bg-slate-800/60">
          <button type="button" onClick={() => toggleExpand(key)} className="text-slate-400">
            {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </button>
          <input
            type="checkbox"
            checked={checkedColls.has(col.id)}
            onChange={() => toggleNum(setCheckedColls, col.id)}
            className="rounded border-slate-300 text-brand-600"
          />
          <FolderOpen className="h-4 w-4 text-brand-500" />
          <span className="font-medium text-slate-800 dark:text-slate-200">{col.name}</span>
          <span className="ml-auto rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-500 dark:bg-slate-800">
            {col.submissions?.length || col.item_count || 0}
          </span>
        </div>
        {open && (
          <div className="ml-6 border-l border-slate-200 pl-3 dark:border-slate-800">
            {(col.submissions || []).length === 0 ? (
              <div className="px-2 py-1 text-xs text-slate-400">
                No submissions discovered yet. Click "Discover Submissions" above.
              </div>
            ) : (
              col.submissions.map(renderSubmission)
            )}
          </div>
        )}
      </div>
    );
  };

  const renderCommunity = (comm: any) => {
    const key = `comm-${comm.id}`;
    const open = expandedNodes.has(key);
    return (
      <div key={comm.id} className="my-1">
        <div className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-slate-100 dark:hover:bg-slate-800/60">
          <button type="button" onClick={() => toggleExpand(key)} className="text-slate-400">
            {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </button>
          <input
            type="checkbox"
            checked={checkedComms.has(comm.id)}
            onChange={() => toggleNum(setCheckedComms, comm.id)}
            className="rounded border-slate-300 text-brand-600"
          />
          <Folder className="h-4 w-4 text-amber-500" />
          <span className="font-semibold text-slate-900 dark:text-slate-100">{comm.name}</span>
        </div>
        {open && (
          <div className="ml-6 border-l border-slate-200 pl-3 dark:border-slate-800">
            {(comm.subcommunities || []).map(renderCommunity)}
            {(comm.collections || []).map(renderCollection)}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Repository Explorer
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Inspect communities, collections, and submissions, filter by date, preview eligibility, and harvest selected scopes.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedRepoId || ''}
            onChange={(e) => setSelectedRepoId(Number(e.target.value))}
            className="input-field w-64"
          >
            {repos.length === 0 && <option value="">No registered repositories</option>}
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name} ({r.platform_type})
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!selectedRepoId || discovering}
            onClick={() => handleDiscover(false)}
            className="btn-secondary"
          >
            <RefreshCw className={`h-4 w-4 ${discovering ? 'animate-spin' : ''}`} />
            {discovering ? 'Discovering...' : 'Discover Submissions'}
          </button>
          <button
            type="button"
            disabled={!selectedRepoId || discovering}
            onClick={() => handleDiscover(true)}
            className="btn-secondary"
          >
            Incremental Sync
          </button>
          <button
            type="button"
            disabled={!selectedRepoId || downloadingRepoZip}
            onClick={async () => {
              if (!selectedRepoId) return;
              setError(null);
              setDownloadingRepoZip(true);
              try {
                await apiDownloadBlob('/api/documents/download-files', `arh_repo_${selectedRepoId}_documents.zip`, {
                  method: 'POST',
                  body: JSON.stringify({
                    download_all_matching: true,
                    repository_id: selectedRepoId,
                    preserve_folders: true,
                  }),
                });
              } catch (err: any) {
                setError(err.message);
              } finally {
                setDownloadingRepoZip(false);
              }
            }}
            className="btn-primary"
            title="Download all harvested academic documents (actual files only, no images or metadata) from this repository as a ZIP"
          >
            <Download className={`h-4 w-4 ${downloadingRepoZip ? 'animate-bounce' : ''}`} />
            {downloadingRepoZip ? 'Packaging Documents...' : 'Download All Documents (ZIP)'}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Filter & Action Toolbar */}
      <div className="card p-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <select value={dateField} onChange={(e) => setDateField(e.target.value)} className="input-field">
            <option value="publication">Publication Date</option>
            <option value="submission">Submission Date</option>
            <option value="accession">Accession Date</option>
            <option value="availability">Availability Date</option>
          </select>
          <input
            type="text"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            placeholder="Start (YYYY-MM-DD)"
            className="input-field font-mono"
          />
          <input
            type="text"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            placeholder="End (YYYY-MM-DD)"
            className="input-field font-mono"
          />
          <input
            type="text"
            value={publishedBefore}
            onChange={(e) => setPublishedBefore(e.target.value)}
            placeholder="Published Before"
            className="input-field font-mono"
          />
          <button type="button" disabled={!selectedRepoId} onClick={handlePreviewEligible} className="btn-secondary">
            <Eye className="h-4 w-4" />
            Preview Eligible
          </button>
          <button type="button" disabled={!selectedRepoId} onClick={handleLaunchHarvest} className="btn-primary">
            <Play className="h-4 w-4" />
            Harvest Selected
          </button>
        </div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={excludeMissing}
              onChange={(e) => setExcludeMissing(e.target.checked)}
              className="rounded border-slate-300 text-brand-600"
            />
            Exclude missing or ambiguous dates
          </label>
          <div className="flex items-center gap-3">
            <label className="inline-flex items-center gap-1.5">
              <span>Max items:</span>
              <input
                type="number"
                min={1}
                max={100000}
                value={maxItems}
                onChange={(e) => setMaxItems(e.target.value)}
                placeholder="All"
                className="w-20 rounded border border-slate-300 bg-white px-2 py-0.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-900"
              />
            </label>
            <span>
              Selected: {checkedComms.size} communities, {checkedColls.size} collections, {checkedSubs.size} individual submissions
            </span>
          </div>
        </div>
      </div>

      {previewResult && (
        <div className="rounded-xl border border-brand-200 bg-brand-50/70 p-4 text-sm dark:border-brand-900 dark:bg-brand-950/40">
          <div className="font-semibold text-brand-900 dark:text-brand-200">
            Eligibility Preview: {previewResult.total_eligible_files} eligible files across{' '}
            {previewResult.total_eligible_submissions} submissions
          </div>
          <div className="mt-1 text-xs text-brand-800 dark:text-brand-300">
            Scoped submissions: {previewResult.stats.total_scoped_submissions} · Excluded by date:{' '}
            {previewResult.stats.excluded_by_date} · Excluded by license: {previewResult.stats.excluded_by_license}
          </div>
        </div>
      )}

      {/* Split Tree + Metadata Preview */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        <div className="card p-4 lg:col-span-3">
          <h2 className="mb-3 text-sm font-semibold text-slate-900 dark:text-white">Hierarchy Tree</h2>
          {loading ? (
            <div className="py-12 text-center text-xs text-slate-400">Loading repository tree...</div>
          ) : !hierarchy ? (
            <div className="py-12 text-center text-xs text-slate-400">Select a repository to explore.</div>
          ) : (
            <div className="max-h-[540px] overflow-y-auto pr-1">
              {(hierarchy.communities || []).map(renderCommunity)}
              {(hierarchy.orphan_collections || []).map(renderCollection)}
              {(hierarchy.orphan_submissions || []).map(renderSubmission)}
            </div>
          )}
        </div>

        <div className="card p-5 lg:col-span-2">
          <h2 className="mb-3 text-sm font-semibold text-slate-900 dark:text-white">Submission Metadata Preview</h2>
          {!activeSub ? (
            <div className="flex h-64 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-400 dark:border-slate-800">
              Click any submission in the tree to inspect dates, authors, license, and files.
            </div>
          ) : (
            <div className="space-y-4 text-xs">
              <div>
                <div className="text-sm font-semibold text-slate-900 dark:text-white">{activeSub.title}</div>
                <div className="mt-1 text-slate-500">
                  Authors: {(activeSub.authors || []).join(', ') || 'Not listed'}
                </div>
              </div>
              <div>
                <div className="mb-1 font-semibold uppercase tracking-wide text-slate-500">Date Provenance</div>
                <div className="space-y-1 rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                  {Object.entries(activeSub.dates || {}).length === 0 ? (
                    <span className="text-slate-400">No dates recorded</span>
                  ) : (
                    Object.entries(activeSub.dates).map(([role, info]: [string, any]) => (
                      <div key={role} className="flex justify-between">
                        <span className="capitalize text-slate-500">{role}</span>
                        <span className="font-mono text-slate-800 dark:text-slate-200">
                          {info.iso || 'unknown'} ({info.precision})
                        </span>
                      </div>
                    ))
                  )}
                </div>
              </div>
              <div>
                <div className="mb-1 font-semibold uppercase tracking-wide text-slate-500">Licensing</div>
                <div className="text-slate-700 dark:text-slate-300">
                  {activeSub.license_name || 'Unspecified'}{' '}
                  {activeSub.rights_compatible_ml === true && (
                    <span className="ml-1 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
                      Open / ML-Compatible
                    </span>
                  )}
                </div>
              </div>
              <div>
                <div className="mb-1 font-semibold uppercase tracking-wide text-slate-500">
                  Associated Files ({(activeSub.files || []).length})
                </div>
                <div className="space-y-1.5">
                  {(activeSub.files || []).map((f: any) => (
                    <div
                      key={f.id}
                      className="flex items-center justify-between rounded-md border border-slate-200 px-2.5 py-1.5 dark:border-slate-800"
                    >
                      <div className="min-w-0 pr-2">
                        <div className="truncate font-medium text-slate-800 dark:text-slate-200">
                          {f.original_filename}
                        </div>
                        <div className="font-mono text-[10px] text-slate-400">
                          {(f.detected_format || 'unknown').toUpperCase()} · {formatBytes(f.file_size_bytes)}
                          {f.is_supplementary ? ' · supplementary' : ''}
                        </div>
                      </div>
                      <StatusBadge status={f.download_status} />
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
