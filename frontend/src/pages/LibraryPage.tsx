import React, { useEffect, useState } from 'react';
import {
  Download,
  ExternalLink,
  Eye,
  FileDown,
  FileSearch,
  FolderArchive,
  Loader2,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import {
  apiDownloadBlob,
  apiRequest,
  downloadDocumentsStream,
  downloadSingleDocumentStream,
  formatBytes,
  openSingleDocumentPreview,
  triggerBrowserDownload,
} from '../lib/api';
import { StatusBadge } from '../components/StatusBadge';
import type { DocumentRow, Repository } from '../types';

export const LibraryPage: React.FC = () => {
  const [items, setItems] = useState<DocumentRow[]>([]);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [total, setTotal] = useState(0);
  const [completedTotal, setCompletedTotal] = useState(0);
  const [completedTotalBytes, setCompletedTotalBytes] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);

  const [search, setSearch] = useState('');
  const [repoFilter, setRepoFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [formatFilter, setFormatFilter] = useState('');
  const [yearFilter, setYearFilter] = useState('');
  const [mlOnly, setMlOnly] = useState(false);

  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [downloadingZip, setDownloadingZip] = useState(false);
  const [downloadingDocId, setDownloadingDocId] = useState<number | null>(null);
  const [inspectDoc, setInspectDoc] = useState<DocumentRow | null>(null);
  const [loading, setLoading] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<Repository[]>('/api/repositories').then(setRepos).catch(() => {});
  }, []);

  const loadDocuments = async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
      });
      if (search.trim()) qs.set('search', search.trim());
      if (repoFilter) qs.set('repository_id', repoFilter);
      if (statusFilter) qs.set('download_status', statusFilter);
      if (formatFilter) qs.set('detected_format', formatFilter);
      if (yearFilter) qs.set('year', yearFilter);
      if (mlOnly) qs.set('ml_compatible_only', 'true');

      const res = await apiRequest<any>(`/api/documents?${qs.toString()}`);
      setItems(res.items || []);
      setTotal(res.total || 0);
      setCompletedTotal(res.completed_total ?? 0);
      setCompletedTotalBytes(res.completed_total_bytes ?? 0);
      setTotalPages(res.total_pages || 1);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setSelectAllMatching(false);
    loadDocuments();
  }, [page, pageSize, repoFilter, statusFilter, formatFilter, yearFilter, mlOnly]);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    setSelectAllMatching(false);
    loadDocuments();
  };

  const openInspector = async (docId: number) => {
    try {
      const detail = await apiRequest<DocumentRow>(`/api/documents/${docId}`);
      setInspectDoc(detail);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleDownloadThesisFeaturesCsv = async () => {
    setError(null);
    try {
      const link = await apiRequest<any>('/api/features/export-csv-link', {
        method: 'POST',
        body: JSON.stringify({
          repository_id: repoFilter ? Number(repoFilter) : null,
          included_only: false,
          extracted_only: false,
        }),
      });
      triggerBrowserDownload(link.download_url, link.filename);
      setStatusBanner(
        `Streaming Thesis Features + 5 AI Detectors CSV (${link.row_count.toLocaleString()} documents x ${link.column_count} columns: Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks).`
      );
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleBulkExport = async (fmt: 'csv' | 'json' | 'jsonl') => {
    try {
      await apiDownloadBlob('/api/documents/export', `arh_metadata_export.${fmt}`, {
        method: 'POST',
        body: JSON.stringify({
          format: fmt,
          document_ids: !selectAllMatching && selectedIds.size > 0 ? Array.from(selectedIds) : null,
          repository_id: repoFilter ? Number(repoFilter) : null,
        }),
      });
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleDownloadSingleFile = async (doc: DocumentRow) => {
    setError(null);
    setDownloadingDocId(doc.document_file_id);
    try {
      const tok = await downloadSingleDocumentStream(doc.document_file_id);
      setStatusBanner(`Streaming "${tok.filename}" (${formatBytes(tok.size_bytes)}) directly to your drive.`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDownloadingDocId(null);
    }
  };

  const handleDownloadBulkFiles = async (downloadAll: boolean) => {
    setError(null);
    setDownloadingZip(true);
    try {
      const useAll = downloadAll || selectAllMatching;
      const ticket = await downloadDocumentsStream({
        document_ids: useAll ? null : Array.from(selectedIds),
        download_all_matching: useAll,
        repository_id: repoFilter ? Number(repoFilter) : null,
        detected_format: formatFilter || null,
        year: yearFilter ? Number(yearFilter) : null,
        search: search.trim() || null,
        ml_compatible_only: mlOnly,
        preserve_folders: true,
      });
      setStatusBanner(
        `Streaming ${ticket.file_count.toLocaleString()} document(s) (${formatBytes(ticket.estimated_zip_bytes)}) directly to your drive via native browser download — check your browser Downloads bar for live progress.`
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDownloadingZip(false);
    }
  };

  const openFilePreview = async (docId: number) => {
    setError(null);
    try {
      await openSingleDocumentPreview(docId);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const downloadableOnPage = items.filter((d) => d.download_status === 'completed' && d.local_path);
  const allPageDownloadableSelected =
    downloadableOnPage.length > 0 &&
    downloadableOnPage.every((d) => selectedIds.has(d.document_file_id));

  const toggleSelectAllOnPage = () => {
    setSelectAllMatching(false);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allPageDownloadableSelected) {
        downloadableOnPage.forEach((d) => next.delete(d.document_file_id));
      } else {
        downloadableOnPage.forEach((d) => next.add(d.document_file_id));
      }
      return next;
    });
  };

  const toggleSelect = (id: number) => {
    setSelectAllMatching(false);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const clearSelection = () => {
    setSelectedIds(new Set());
    setSelectAllMatching(false);
  };

  const effectiveSelectedCount = selectAllMatching ? completedTotal : selectedIds.size;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Document Library
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Actual academic documents only (PDF, DOCX, DOC, TXT, RTF, ODT) — images, thumbnails, and license files are automatically excluded. Check documents or download an entire repository to your computer as a ZIP of actual files.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={downloadingZip || effectiveSelectedCount === 0}
            onClick={() => handleDownloadBulkFiles(false)}
            className="btn-primary text-xs"
          >
            {downloadingZip ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Download className="h-4 w-4" />
            )}
            {downloadingZip
              ? 'Preparing ZIP...'
              : `Download Selected Files (${effectiveSelectedCount})`}
          </button>
          <button
            type="button"
            disabled={downloadingZip || completedTotal === 0}
            onClick={() => handleDownloadBulkFiles(true)}
            className="btn-primary text-xs bg-emerald-600 hover:bg-emerald-700"
            title="Stream all successfully harvested files matching current filters directly to your drive as a ZIP64 archive (no size limit)"
          >
            {downloadingZip ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <FolderArchive className="h-4 w-4" />
            )}
            Download All Harvested ({completedTotal.toLocaleString()}
            {completedTotalBytes > 0 ? ` · ${formatBytes(completedTotalBytes)}` : ''})
          </button>
          <div className="hidden h-6 w-px bg-slate-200 dark:bg-slate-800 sm:block" />
          <button
            type="button"
            disabled={completedTotal === 0}
            onClick={handleDownloadThesisFeaturesCsv}
            className="btn-secondary text-xs text-brand-700 dark:text-brand-300"
            title="Download master thesis CSV with file_name, university, date_published, 134 extracted features, and Drillbit/Turnitin/GPTZero/QuillBot/Copyleaks columns"
          >
            Features + AI Detectors CSV
          </button>
          <button type="button" onClick={() => handleBulkExport('csv')} className="btn-secondary text-xs">
            Metadata CSV
          </button>
          <button type="button" onClick={() => handleBulkExport('json')} className="btn-secondary text-xs">
            JSON
          </button>
          <button type="button" onClick={() => handleBulkExport('jsonl')} className="btn-secondary text-xs">
            JSONL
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
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Search & Filter Bar */}
      <form onSubmit={handleSearchSubmit} className="card p-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search title, abstract, DOI, filename, institution..."
              className="input-field pl-10"
            />
          </div>
          <select value={repoFilter} onChange={(e) => { setRepoFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Repositories</option>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
          <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Statuses</option>
            <option value="completed">Completed</option>
            <option value="pending">Pending</option>
            <option value="failed">Failed</option>
            <option value="skipped_duplicate">Duplicate</option>
          </select>
          <select value={formatFilter} onChange={(e) => { setFormatFilter(e.target.value); setPage(1); }} className="input-field">
            <option value="">All Formats</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="doc">DOC</option>
            <option value="txt">TXT</option>
          </select>
          <div className="flex gap-2">
            <input
              type="number"
              value={yearFilter}
              onChange={(e) => { setYearFilter(e.target.value); setPage(1); }}
              placeholder="Year"
              className="input-field font-mono"
            />
            <button type="submit" className="btn-primary shrink-0 px-3">
              Filter
            </button>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={mlOnly}
              onChange={(e) => { setMlOnly(e.target.checked); setPage(1); }}
              className="rounded border-slate-300 text-brand-600"
            />
            Only explicitly ML-compatible open licenses
          </label>
          <div className="flex items-center gap-3">
            <span>
              {total.toLocaleString()} total ({completedTotal.toLocaleString()} downloaded · {effectiveSelectedCount.toLocaleString()} selected)
            </span>
            <select
              value={pageSize}
              onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1); }}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              <option value={10}>10 / page</option>
              <option value={25}>25 / page</option>
              <option value={50}>50 / page</option>
              <option value={100}>100 / page</option>
            </select>
            <button type="button" onClick={loadDocuments} className="text-brand-600 hover:underline">
              <RefreshCw className={`inline h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>
      </form>

      {/* Select All Matching Banner */}
      {(allPageDownloadableSelected || selectAllMatching) && completedTotal > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-brand-200 bg-brand-50 px-4 py-2.5 text-xs text-brand-900 dark:border-brand-900 dark:bg-brand-950/60 dark:text-brand-200">
          {selectAllMatching ? (
            <span>
              All <strong>{completedTotal.toLocaleString()}</strong> successfully harvested documents matching your current filters are selected for bulk download.
            </span>
          ) : (
            <span>
              All <strong>{downloadableOnPage.length}</strong> harvested documents on this page are selected.
              {completedTotal > downloadableOnPage.length && (
                <>
                  {' '}
                  <button
                    type="button"
                    onClick={() => setSelectAllMatching(true)}
                    className="font-semibold underline hover:text-brand-700 dark:hover:text-white"
                  >
                    Select all {completedTotal.toLocaleString()} harvested documents across all pages
                  </button>
                </>
              )}
            </span>
          )}
          <button type="button" onClick={clearSelection} className="font-medium underline">
            Clear selection
          </button>
        </div>
      )}

      {/* Responsive Table */}
      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
            <thead className="bg-slate-50 text-left font-semibold uppercase tracking-wider text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
              <tr>
                <th className="w-12 px-4 py-3">
                  <input
                    type="checkbox"
                    checked={allPageDownloadableSelected || selectAllMatching}
                    disabled={downloadableOnPage.length === 0}
                    onChange={toggleSelectAllOnPage}
                    title="Select all downloaded documents on this page"
                    aria-label="Select all downloaded documents on this page"
                    className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                  />
                </th>
                <th className="px-4 py-3">Document Title</th>
                <th className="px-4 py-3">Institution</th>
                <th className="px-4 py-3">Dates</th>
                <th className="px-4 py-3">Authors</th>
                <th className="px-4 py-3">Format / Size</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">File Location</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {items.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-12 text-center text-slate-400">
                    No documents match your current filters.
                  </td>
                </tr>
              ) : (
                items.map((doc) => {
                  const isDownloadable = doc.download_status === 'completed' && Boolean(doc.local_path);
                  return (
                  <tr key={doc.document_file_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                    <td className="px-4 py-3">
                      <input
                        type="checkbox"
                        checked={selectAllMatching ? isDownloadable : selectedIds.has(doc.document_file_id)}
                        disabled={!isDownloadable}
                        onChange={() => toggleSelect(doc.document_file_id)}
                        title={isDownloadable ? 'Select file for bulk download' : 'File not yet downloaded'}
                        className="rounded border-slate-300 text-brand-600 disabled:opacity-40"
                      />
                    </td>
                    <td className="max-w-xs px-4 py-3">
                      <div className="line-clamp-2 font-medium text-slate-900 dark:text-slate-100" title={doc.title}>
                        {doc.title}
                      </div>
                      {doc.doi && <div className="font-mono text-[10px] text-slate-400">DOI: {doc.doi}</div>}
                    </td>
                    <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                      <div>{doc.institution || '—'}</div>
                      <div className="text-[10px] text-slate-400">{doc.collection || doc.community || ''}</div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono text-[11px]">
                      <div>Pub: {doc.publication_date || 'Unknown'}</div>
                      {doc.submission_date && <div className="text-slate-400">Sub: {doc.submission_date}</div>}
                    </td>
                    <td className="max-w-[160px] truncate px-4 py-3 text-slate-600 dark:text-slate-300" title={(doc.authors || []).join(', ')}>
                      {(doc.authors || []).join(', ') || '—'}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-mono">
                      <span className="uppercase">{doc.file_format || '?'}</span>
                      <div className="text-[10px] text-slate-400">{formatBytes(doc.file_size_bytes)}</div>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={doc.download_status} />
                    </td>
                    <td className="max-w-[200px] truncate px-4 py-3 font-mono text-[10px] text-slate-500" title={doc.local_path || ''}>
                      {doc.local_path || 'Not downloaded'}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        {isDownloadable && (
                          <button
                            type="button"
                            disabled={downloadingDocId === doc.document_file_id}
                            onClick={() => handleDownloadSingleFile(doc)}
                            className="rounded p-1.5 text-emerald-600 hover:bg-emerald-50 dark:text-emerald-400 dark:hover:bg-emerald-950"
                            title="Download actual file to computer"
                          >
                            {downloadingDocId === doc.document_file_id ? (
                              <Loader2 className="h-4 w-4 animate-spin" />
                            ) : (
                              <FileDown className="h-4 w-4" />
                            )}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => openInspector(doc.document_file_id)}
                          className="rounded p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                          title="Inspect metadata"
                        >
                          <FileSearch className="h-4 w-4" />
                        </button>
                        {isDownloadable && (
                          <button
                            type="button"
                            onClick={() => openFilePreview(doc.document_file_id)}
                            className="rounded p-1.5 text-brand-600 hover:bg-brand-50 dark:text-brand-400 dark:hover:bg-brand-950"
                            title="Preview downloaded file"
                          >
                            <Eye className="h-4 w-4" />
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

        {/* Pagination */}
        <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-xs dark:border-slate-800">
          <span className="text-slate-500">
            Page {page} of {totalPages}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="btn-secondary py-1 text-xs"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="btn-secondary py-1 text-xs"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {/* Metadata Inspector Modal */}
      {inspectDoc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="card flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div className="min-w-0 pr-4">
                <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                  {inspectDoc.title}
                </h3>
                <p className="text-xs text-slate-500">
                  {inspectDoc.institution} · {inspectDoc.community || 'General'} / {inspectDoc.collection || 'General'}
                </p>
              </div>
              <button type="button" onClick={() => setInspectDoc(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 space-y-5 overflow-y-auto p-6 text-xs">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <div><span className="font-semibold">Authors:</span> {(inspectDoc.authors || []).join('; ') || '—'}</div>
                  <div><span className="font-semibold">Supervisors:</span> {(inspectDoc.supervisors || []).join('; ') || '—'}</div>
                  <div><span className="font-semibold">Department:</span> {inspectDoc.department || '—'}</div>
                  <div><span className="font-semibold">Document Type:</span> {inspectDoc.document_type || '—'}</div>
                  <div><span className="font-semibold">Language:</span> {inspectDoc.language || inspectDoc.detected_language || '—'}</div>
                  <div><span className="font-semibold">License:</span> {inspectDoc.license_name || 'Unspecified'}</div>
                </div>
                <div className="space-y-1.5 font-mono">
                  <div><span className="font-sans font-semibold">DOI:</span> {inspectDoc.doi || '—'}</div>
                  <div><span className="font-sans font-semibold">Handle:</span> {inspectDoc.handle || '—'}</div>
                  <div><span className="font-sans font-semibold">SHA-256:</span> <span className="break-all">{inspectDoc.sha256_checksum || '—'}</span></div>
                  <div><span className="font-sans font-semibold">Validation:</span> {inspectDoc.validation_status || '—'}</div>
                  <div><span className="font-sans font-semibold">Pages / Words:</span> {inspectDoc.page_count ?? '—'} / {inspectDoc.word_count ?? '—'}</div>
                  <div>
                    <a
                      href={inspectDoc.submission_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-sans text-brand-600 hover:underline"
                    >
                      Original Submission <ExternalLink className="h-3 w-3" />
                    </a>
                  </div>
                </div>
              </div>

              {inspectDoc.abstract && (
                <div>
                  <h4 className="mb-1 font-semibold uppercase text-slate-500">Abstract</h4>
                  <p className="rounded-lg bg-slate-50 p-3 leading-relaxed text-slate-700 dark:bg-slate-950 dark:text-slate-300">
                    {inspectDoc.abstract}
                  </p>
                </div>
              )}

              <div>
                <h4 className="mb-1.5 font-semibold uppercase text-slate-500">Independent Date Metadata & Provenance</h4>
                <table className="min-w-full divide-y divide-slate-200 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                  <thead className="bg-slate-50 text-left dark:bg-slate-950">
                    <tr>
                      <th className="px-3 py-2">Role</th>
                      <th className="px-3 py-2">Normalized</th>
                      <th className="px-3 py-2">Precision</th>
                      <th className="px-3 py-2">Raw Value</th>
                      <th className="px-3 py-2">Source Field</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                    {Object.entries(inspectDoc.date_metadata_provenance || {}).map(([role, d]: [string, any]) => (
                      <tr key={role}>
                        <td className="px-3 py-1.5 font-sans capitalize">{role}</td>
                        <td className="px-3 py-1.5">{d.normalized_iso || 'unknown'}</td>
                        <td className="px-3 py-1.5">{d.precision}</td>
                        <td className="px-3 py-1.5">{d.raw_value || '—'}</td>
                        <td className="px-3 py-1.5">{d.source_field || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {inspectDoc.extracted_text_preview && (
                <div>
                  <h4 className="mb-1 font-semibold uppercase text-slate-500">Extracted Text Preview</h4>
                  <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-mono text-[11px] dark:bg-slate-950">
                    {inspectDoc.extracted_text_preview}
                  </pre>
                </div>
              )}

              <div>
                <h4 className="mb-1 font-semibold uppercase text-slate-500">Original Repository Raw Metadata</h4>
                <pre className="max-h-56 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                  {JSON.stringify(inspectDoc.raw_metadata || {}, null, 2)}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
