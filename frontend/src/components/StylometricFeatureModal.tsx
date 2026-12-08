import React, { useMemo, useState } from 'react';
import {
  Check,
  Copy,
  Download,
  ExternalLink,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import { apiDownloadBlob } from '../lib/api';

export interface FeatureDimensionDef {
  id: string;
  label: string;
  hypothesis: string;
  columns: string[];
}

interface StylometricFeatureModalProps {
  excerpt: any;
  dimensions: FeatureDimensionDef[];
  onClose: () => void;
  title?: string;
  institution?: string;
  submissionUrl?: string | null;
}

function formatFeatureLabel(col: string): string {
  return col
    .replace(/^(stylo_|ling_|ai_)/, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatFeatureVal(val: any): string {
  if (val === null || val === undefined || val === '') return '—';
  if (typeof val === 'number') {
    if (!Number.isFinite(val)) return '—';
    if (Number.isInteger(val)) return String(val);
    return Math.abs(val) < 0.01 ? val.toFixed(5) : val.toFixed(4).replace(/\.?0+$/, '');
  }
  return String(val);
}

export const StylometricFeatureModal: React.FC<StylometricFeatureModalProps> = ({
  excerpt,
  dimensions,
  onClose,
  title,
  institution,
  submissionUrl,
}) => {
  const [filterText, setFilterText] = useState('');
  const [copiedText, setCopiedText] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);

  const flat: Record<string, any> = excerpt?.flat_features || {};
  const detectors: any[] = excerpt?.detector_results || [];

  const filteredDimensions = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return dimensions;
    return dimensions
      .map((dim) => ({
        ...dim,
        columns: dim.columns.filter(
          (col) =>
            col.toLowerCase().includes(q) ||
            formatFeatureLabel(col).toLowerCase().includes(q) ||
            dim.label.toLowerCase().includes(q)
        ),
      }))
      .filter((dim) => dim.columns.length > 0);
  }, [dimensions, filterText]);

  const totalFeatures = useMemo(
    () => dimensions.reduce((acc, d) => acc + d.columns.length, 0),
    [dimensions]
  );

  const copyExcerptText = async () => {
    try {
      await navigator.clipboard.writeText(excerpt.excerpt_text || '');
      setCopiedText(true);
      setTimeout(() => setCopiedText(false), 1800);
    } catch {
      // ignore
    }
  };

  const copyFeaturesJson = async () => {
    try {
      await navigator.clipboard.writeText(
        JSON.stringify(
          {
            sample_id: excerpt.sample_id,
            target_word_count: excerpt.target_word_count,
            actual_word_count: excerpt.actual_word_count,
            section_name: excerpt.section_name,
            detector_results: detectors,
            features: flat,
          },
          null,
          2
        )
      );
      setCopiedJson(true);
      setTimeout(() => setCopiedJson(false), 1800);
    } catch {
      // ignore
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
      <div className="card flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="h-4 w-4 text-brand-600" />
              <span className="font-mono text-xs font-semibold text-brand-700 dark:text-brand-300">
                {excerpt.sample_id}
              </span>
              <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                {excerpt.actual_word_count || excerpt.target_word_count} words
              </span>
              <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                Section: {excerpt.section_name || 'body'}
              </span>
              <span className="rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300">
                {totalFeatures} Stylometric & Linguistic Features
              </span>
            </div>
            {(title || institution) && (
              <div className="mt-1 truncate text-xs text-slate-500 dark:text-slate-400">
                {title} {institution ? `· ${institution}` : ''}
              </div>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={copyExcerptText} className="btn-secondary px-2.5 py-1.5 text-xs">
              {copiedText ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedText ? 'Copied Prose' : 'Copy Prose'}
            </button>
            <button
              type="button"
              onClick={() => apiDownloadBlob(`/api/excerpts/${excerpt.id}/txt`, `${excerpt.sample_id}.txt`)}
              className="btn-secondary px-2.5 py-1.5 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              Download .txt
            </button>
            <button type="button" onClick={copyFeaturesJson} className="btn-secondary px-2.5 py-1.5 text-xs">
              {copiedJson ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedJson ? 'Copied JSON' : 'Copy Features JSON'}
            </button>
            {submissionUrl && (
              <a
                href={submissionUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="btn-secondary px-2.5 py-1.5 text-xs"
              >
                <ExternalLink className="h-3.5 w-3.5" />
                Source
              </a>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Close modal"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto p-5">
          {/* Verbatim Excerpt Text */}
          <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-950/60">
            <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Verbatim Pre-AI Academic Prose (Pure Text Sent to AI Detectors)
            </div>
            <p className="max-h-40 overflow-y-auto whitespace-pre-wrap text-xs leading-relaxed text-slate-800 dark:text-slate-200">
              {excerpt.excerpt_text}
            </p>
          </div>

          {/* Imported External AI Detector Results */}
          {detectors.length > 0 && (
            <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <div className="mb-2 text-xs font-semibold text-slate-900 dark:text-white">
                External AI Detector Results ({detectors.length})
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {detectors.map((d, idx) => (
                  <div
                    key={d.id || idx}
                    className={`rounded-lg border p-3 text-xs ${
                      d.is_false_positive === true
                        ? 'border-red-200 bg-red-50/70 dark:border-red-900 dark:bg-red-950/40'
                        : d.is_false_positive === false
                        ? 'border-emerald-200 bg-emerald-50/70 dark:border-emerald-900 dark:bg-emerald-950/40'
                        : 'border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-900'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-slate-900 dark:text-white">
                        {d.detector_name} {d.detector_version ? `v${d.detector_version}` : ''}
                      </span>
                      {d.is_false_positive === true ? (
                        <span className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-bold text-white">
                          FALSE POSITIVE (AI)
                        </span>
                      ) : d.is_false_positive === false ? (
                        <span className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] font-bold text-white">
                          HUMAN (TN)
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-slate-600 dark:text-slate-300">
                      AI Score: {d.ai_score ?? '—'} · Label: {d.predicted_label || '—'}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Feature Search Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h4 className="text-sm font-semibold text-slate-900 dark:text-white">
              Complete Stylometric & Linguistic Feature Profile ({totalFeatures} Metrics Across {dimensions.length} Dimensions)
            </h4>
            <div className="relative w-full sm:w-72">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder="Filter features (e.g. passive, mtld, entropy)..."
                className="input-field py-1.5 pl-8 text-xs"
              />
            </div>
          </div>

          {/* 9 Feature Dimension Cards */}
          <div className="space-y-4">
            {filteredDimensions.map((dim) => (
              <div key={dim.id} className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
                <div className="mb-2.5 border-b border-slate-100 pb-2 dark:border-slate-800">
                  <div className="text-xs font-semibold text-slate-900 dark:text-white">
                    {dim.label} ({dim.columns.length})
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                    {dim.hypothesis}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
                  {dim.columns.map((col) => (
                    <div
                      key={col}
                      className="rounded-md bg-slate-50 px-2.5 py-2 dark:bg-slate-900/80"
                    >
                      <div className="truncate text-[10px] font-medium text-slate-500 dark:text-slate-400" title={col}>
                        {formatFeatureLabel(col)}
                      </div>
                      <div className="mt-0.5 font-mono text-xs font-semibold text-slate-900 dark:text-white">
                        {formatFeatureVal(flat[col])}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
