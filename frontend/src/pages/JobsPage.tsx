import React, { useEffect, useState } from 'react';
import {
  FileWarning,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Square,
  X,
} from 'lucide-react';
import { apiRequest, formatBytes, formatDuration } from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { HarvestingJob } from '../types';

export const JobsPage: React.FC = () => {
  const [jobs, setJobs] = useState<HarvestingJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attemptsModalJob, setAttemptsModalJob] = useState<HarvestingJob | null>(null);
  const [attempts, setAttempts] = useState<any[]>([]);
  const [onlyFailed, setOnlyFailed] = useState(false);

  const loadJobs = async () => {
    try {
      const list = await apiRequest<HarvestingJob[]>('/api/jobs');
      setJobs(list);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadJobs();
    const timer = setInterval(loadJobs, 3000);
    return () => clearInterval(timer);
  }, []);

  const controlJob = async (jobId: number, action: 'pause' | 'resume' | 'cancel' | 'retry-failed') => {
    setError(null);
    try {
      await apiRequest(`/api/jobs/${jobId}/${action}`, { method: 'POST' });
      await loadJobs();
    } catch (err: any) {
      setError(err.message);
    }
  };

  const openAttempts = async (job: HarvestingJob, failedOnly = false) => {
    setAttemptsModalJob(job);
    setOnlyFailed(failedOnly);
    try {
      const data = await apiRequest<any[]>(`/api/jobs/${job.id}/attempts?only_failed=${failedOnly}`);
      setAttempts(data);
    } catch (err: any) {
      setError(err.message);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Harvesting Jobs
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Real-time download progress, transfer speeds, ETA, pause/resume/cancel controls, and failed download reports.
          </p>
        </div>
        <button type="button" onClick={loadJobs} className="btn-secondary">
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {jobs.length === 0 ? (
        <div className="card p-12 text-center text-sm text-slate-500">
          No harvesting jobs yet. Add a repository or launch a harvest from the Repository Explorer.
        </div>
      ) : (
        <div className="space-y-4">
          {jobs.map((job) => {
            const doneTotal = job.downloads_completed + job.downloads_failed + job.duplicates_skipped;
            const pct = job.total_eligible > 0 ? Math.min(Math.round((doneTotal / job.total_eligible) * 100), 100) : job.status === 'completed' ? 100 : 0;
            return (
              <div key={job.id} className="card p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2.5">
                      <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                        Job #{job.id} — {job.repository_name || `Repository #${job.repository_id}`}
                      </h2>
                      <StatusBadge status={job.status} />
                      <span className="rounded bg-brand-50 px-2 py-0.5 font-mono text-[11px] uppercase text-brand-700 dark:bg-brand-950 dark:text-brand-300">
                        {(job.operating_mode || 'excerpt_only').replace(/_/g, ' ')}
                      </span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] uppercase text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                        {job.job_type.replace(/_/g, ' ')}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                      Stage: <span className="font-mono">{job.current_stage}</span>
                      {job.current_item ? ` · Current: ${job.current_item}` : ''}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {(job.status === 'running' || job.status === 'queued') && (
                      <button type="button" onClick={() => controlJob(job.id, 'pause')} className="btn-secondary text-xs">
                        <Pause className="h-3.5 w-3.5" />
                        Pause
                      </button>
                    )}
                    {(job.status === 'paused' || job.status === 'failed') && (
                      <button type="button" onClick={() => controlJob(job.id, 'resume')} className="btn-primary text-xs">
                        <Play className="h-3.5 w-3.5" />
                        Resume
                      </button>
                    )}
                    {job.downloads_failed > 0 && (
                      <button type="button" onClick={() => controlJob(job.id, 'retry-failed')} className="btn-secondary text-xs">
                        <RotateCcw className="h-3.5 w-3.5" />
                        Retry Failed
                      </button>
                    )}
                    {['queued', 'running', 'paused'].includes(job.status) && (
                      <button type="button" onClick={() => controlJob(job.id, 'cancel')} className="btn-danger text-xs">
                        <Square className="h-3.5 w-3.5" />
                        Cancel
                      </button>
                    )}
                    <button type="button" onClick={() => openAttempts(job, false)} className="btn-secondary text-xs">
                      <FileWarning className="h-3.5 w-3.5" />
                      Attempts Report
                    </button>
                  </div>
                </div>

                {/* Progress Bar */}
                <div>
                  <div className="mb-1 flex justify-between text-xs">
                    <span className="text-slate-500">Completion progress</span>
                    <span className="font-mono font-semibold text-slate-800 dark:text-slate-200">{pct}%</span>
                  </div>
                  <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        job.status === 'failed'
                          ? 'bg-red-600'
                          : job.status === 'paused'
                          ? 'bg-amber-500'
                          : 'bg-brand-600'
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>

                {/* Telemetry Grid */}
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Discovered</div>
                    <div className="font-mono text-sm font-bold">{job.total_discovered}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Eligible</div>
                    <div className="font-mono text-sm font-bold">{job.total_eligible}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Completed</div>
                    <div className="font-mono text-sm font-bold text-emerald-600">{job.downloads_completed}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Remaining</div>
                    <div className="font-mono text-sm font-bold">{job.downloads_remaining}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Failed</div>
                    <div className="font-mono text-sm font-bold text-red-600">{job.downloads_failed}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Duplicates</div>
                    <div className="font-mono text-sm font-bold text-purple-600">{job.duplicates_skipped}</div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Speed / Data</div>
                    <div className="font-mono text-xs font-semibold">
                      {formatBytes(job.download_speed_bps)}/s
                      <div className="text-[10px] font-normal text-slate-400">{formatBytes(job.bytes_transferred)}</div>
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Excerpts / Rejected</div>
                    <div className="font-mono text-sm font-bold text-brand-600">
                      {(job.excerpts_extracted || 0).toLocaleString()}
                      <span className="text-xs font-normal text-slate-400"> / {job.excerpts_rejected || 0}</span>
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Words Collected</div>
                    <div className="font-mono text-sm font-bold text-teal-600">
                      {(job.words_collected || 0).toLocaleString()}
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500">Est. Remaining</div>
                    <div className="font-mono text-sm font-bold">
                      {job.status === 'completed' ? 'Done' : formatDuration(job.eta_seconds)}
                    </div>
                  </div>
                </div>

                {job.error_summary && (
                  <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
                    Error: {job.error_summary}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Attempts / Failed Download Report Modal */}
      {attemptsModalJob && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="card flex max-h-[85vh] w-full max-w-4xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
              <div>
                <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                  Download Attempts Report — Job #{attemptsModalJob.id}
                </h3>
                <div className="mt-1 flex items-center gap-3 text-xs">
                  <button
                    type="button"
                    onClick={() => openAttempts(attemptsModalJob, false)}
                    className={!onlyFailed ? 'font-semibold text-brand-600' : 'text-slate-500'}
                  >
                    All Attempts
                  </button>
                  <button
                    type="button"
                    onClick={() => openAttempts(attemptsModalJob, true)}
                    className={onlyFailed ? 'font-semibold text-red-600' : 'text-slate-500'}
                  >
                    Failed Only
                  </button>
                </div>
              </div>
              <button type="button" onClick={() => setAttemptsModalJob(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                <thead className="bg-slate-50 text-left font-semibold uppercase text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-4 py-2.5">File</th>
                    <th className="px-3 py-2.5">Try</th>
                    <th className="px-3 py-2.5">Status</th>
                    <th className="px-3 py-2.5">HTTP</th>
                    <th className="px-3 py-2.5">Bytes / Resumed</th>
                    <th className="px-4 py-2.5">Error Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {attempts.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="px-4 py-8 text-center text-slate-400">
                        No download attempts recorded for this filter.
                      </td>
                    </tr>
                  ) : (
                    attempts.map((a) => (
                      <tr key={a.id}>
                        <td className="max-w-xs truncate px-4 py-2 font-medium">{a.filename || `File #${a.document_file_id}`}</td>
                        <td className="px-3 py-2 font-mono">#{a.attempt_number}</td>
                        <td className="px-3 py-2"><StatusBadge status={a.status} /></td>
                        <td className="px-3 py-2 font-mono">{a.http_status || '—'}</td>
                        <td className="px-3 py-2 font-mono">
                          {formatBytes(a.bytes_downloaded)}
                          {a.resumed_from_byte > 0 ? ` (+${formatBytes(a.resumed_from_byte)})` : ''}
                        </td>
                        <td className="max-w-sm truncate px-4 py-2 text-red-600 dark:text-red-400" title={a.error_message || ''}>
                          {a.error_message || '—'}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
