import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  CheckCircle2,
  FolderOpen,
  FolderUp,
  Loader2,
  Upload,
} from 'lucide-react';
import { apiRequest, getToken } from '../lib/api';

const PRESET_LENGTHS = [100, 250, 500, 1000];

export const LocalProcessingPage: React.FC = () => {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [directoryPath, setDirectoryPath] = useState('');
  const [institutionName, setInstitutionName] = useState('Local Research Corpus');
  const [discipline, setDiscipline] = useState('');
  const [publicationDate, setPublicationDate] = useState('2020-06-01');

  const [wordLengths, setWordLengths] = useState<number[]>([100, 250, 500, 1000]);
  const [customLengthsText, setCustomLengthsText] = useState('');
  const [excerptsPerDoc, setExcerptsPerDoc] = useState(1);
  const [strategy, setStrategy] = useState<'middle_body' | 'random' | 'section_specific' | 'stratified'>('middle_body');
  const [method, setMethod] = useState<'exact_word_count' | 'sentence_preserving'>('exact_word_count');
  const [tolerancePct, setTolerancePct] = useState(15);
  const [nestedMode, setNestedMode] = useState(false);
  const [retainOriginals, setRetainOriginals] = useState(false);
  const [enableOcr, setEnableOcr] = useState(false);
  const [seed, setSeed] = useState(42);
  const [minQuality, setMinQuality] = useState(0.55);

  const [processing, setProcessing] = useState(false);
  const [result, setResult] = useState<any | null>(null);
  const [error, setError] = useState<string | null>(null);

  const toggleLength = (len: number) => {
    setWordLengths((prev) => (prev.includes(len) ? prev.filter((x) => x !== len) : [...prev, len].sort((a, b) => a - b)));
  };

  const buildExtractionConfig = () => {
    const custom = customLengthsText
      .split(',')
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => !Number.isNaN(n) && n >= 20);
    const merged = Array.from(new Set([...wordLengths, ...custom])).sort((a, b) => a - b);
    return {
      word_lengths: merged.length ? merged : [250],
      excerpts_per_document: excerptsPerDoc,
      extraction_strategy: strategy,
      extraction_method: method,
      sentence_tolerance_pct: tolerancePct,
      nested_mode: nestedMode,
      retain_original_documents: retainOriginals,
      enable_ocr: enableOcr,
      random_seed: seed,
      min_quality_score: minQuality,
      cutoff_date: '2021-01-01',
    };
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (selectedFiles.length === 0) return;
    setProcessing(true);
    setError(null);
    setResult(null);
    try {
      const formData = new FormData();
      selectedFiles.forEach((f) => formData.append('files', f));
      formData.append('institution_name', institutionName.trim() || 'Local Research Corpus');
      if (discipline.trim()) formData.append('academic_discipline', discipline.trim());
      if (publicationDate.trim()) formData.append('publication_date', publicationDate.trim());
      formData.append('extraction_config_json', JSON.stringify(buildExtractionConfig()));

      const token = getToken();
      const resp = await fetch('/api/excerpts/local-upload', {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: formData,
      });
      const text = await resp.text();
      const parsed = text ? JSON.parse(text) : {};
      if (!resp.ok) {
        throw new Error(parsed.detail || `Upload failed (${resp.status})`);
      }
      setResult(parsed);
      setSelectedFiles([]);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setProcessing(false);
    }
  };

  const handleDirectorySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!directoryPath.trim()) return;
    setProcessing(true);
    setError(null);
    setResult(null);
    try {
      const res = await apiRequest<any>('/api/excerpts/local-directory', {
        method: 'POST',
        body: JSON.stringify({
          directory_path: directoryPath.trim(),
          institution_name: institutionName.trim() || 'Local Research Corpus',
          academic_discipline: discipline.trim() || null,
          publication_date: publicationDate.trim() || null,
          extraction_config: buildExtractionConfig(),
        }),
      });
      setResult(res);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setProcessing(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
          Mode D: Local Document Processing
        </h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Upload existing PDF, Word (.docx), or text documents — or process a local directory under <span className="font-mono">datasets/</span> — for automated academic segmentation, content exclusion, and multi-length excerpt extraction.
        </p>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {result && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-5 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200 space-y-2">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-2 font-semibold">
              <CheckCircle2 className="h-5 w-5" />
              Processed {result.files_processed} document(s) — {result.total_excerpts_accepted} accepted excerpts ({(result.total_words_collected || 0).toLocaleString()} words)
            </div>
            <Link to="/excerpts" className="btn-primary text-xs">
              Open Excerpt Review Workspace
            </Link>
          </div>
          {(result.errors || []).length > 0 && (
            <div className="text-xs text-amber-800 dark:text-amber-300">
              Warnings/Errors: {result.errors.map((e: any) => `${e.filename}: ${e.error}`).join(' | ')}
            </div>
          )}
        </div>
      )}

      {/* Shared Extraction Parameters */}
      <div className="card p-6 space-y-4">
        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Extraction & Provenance Settings</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium">Institution / Corpus Name</label>
            <input type="text" value={institutionName} onChange={(e) => setInstitutionName(e.target.value)} className="input-field" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Academic Discipline</label>
            <input type="text" value={discipline} onChange={(e) => setDiscipline(e.target.value)} placeholder="e.g. Computer Science, Medicine" className="input-field" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Publication Date (for candidate_human cutoff)</label>
            <input type="text" value={publicationDate} onChange={(e) => setPublicationDate(e.target.value)} placeholder="YYYY-MM-DD or YYYY" className="input-field font-mono" />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="lg:col-span-2">
            <label className="mb-1.5 block text-xs font-medium">Target Excerpt Lengths (words)</label>
            <div className="flex flex-wrap items-center gap-2">
              {PRESET_LENGTHS.map((L) => (
                <button
                  key={L}
                  type="button"
                  onClick={() => toggleLength(L)}
                  className={`rounded-md border px-3 py-1.5 font-mono text-xs font-semibold ${
                    wordLengths.includes(L)
                      ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-950 dark:text-brand-300'
                      : 'border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-400'
                  }`}
                >
                  {L}w
                </button>
              ))}
              <input
                type="text"
                value={customLengthsText}
                onChange={(e) => setCustomLengthsText(e.target.value)}
                placeholder="Custom e.g. 150, 750"
                className="input-field w-40 font-mono text-xs"
              />
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Extraction Strategy</label>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value as any)} className="input-field">
              <option value="middle_body">Middle Body (30–70% eligible)</option>
              <option value="random">Random (Seeded)</option>
              <option value="stratified">Stratified Across Sections</option>
              <option value="section_specific">Section-Specific</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Word Count Mode</label>
            <select value={method} onChange={(e) => setMethod(e.target.value as any)} className="input-field">
              <option value="exact_word_count">Exact Word Count</option>
              <option value="sentence_preserving">Sentence-Preserving (±{tolerancePct}%)</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div>
            <label className="mb-1 block text-xs font-medium">Excerpts / Length / Doc</label>
            <input type="number" min={1} max={10} value={excerptsPerDoc} onChange={(e) => setExcerptsPerDoc(Number(e.target.value))} className="input-field font-mono" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Random Seed</label>
            <input type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} className="input-field font-mono" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Min Quality Score</label>
            <input type="number" step="0.05" min={0} max={1} value={minQuality} onChange={(e) => setMinQuality(Number(e.target.value))} className="input-field font-mono" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">Sentence Tolerance (%)</label>
            <input type="number" min={0} max={50} value={tolerancePct} onChange={(e) => setTolerancePct(Number(e.target.value))} className="input-field font-mono" />
          </div>
        </div>

        <div className="flex flex-wrap gap-5 text-xs text-slate-600 dark:text-slate-300">
          <label className="inline-flex items-center gap-2">
            <input type="checkbox" checked={nestedMode} onChange={(e) => setNestedMode(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
            Nested excerpt mode (controlled length comparison from same passage)
          </label>
          <label className="inline-flex items-center gap-2">
            <input type="checkbox" checked={retainOriginals} onChange={(e) => setRetainOriginals(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
            Retain uploaded original files (default deletes temporary uploads after extraction)
          </label>
          <label className="inline-flex items-center gap-2">
            <input type="checkbox" checked={enableOcr} onChange={(e) => setEnableOcr(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
            Enable Tesseract/OCRmyPDF for scanned PDFs
          </label>
        </div>
      </div>

      {/* Two Mode D Input Paths */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <form onSubmit={handleUploadSubmit} className="card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <Upload className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Upload Local PDF / DOCX / TXT Files</h2>
          </div>
          <label className="flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 p-8 text-center transition hover:border-brand-500 dark:border-slate-700">
            <FolderUp className="mb-2 h-8 w-8 text-slate-400" />
            <span className="text-sm font-medium text-slate-700 dark:text-slate-200">
              {selectedFiles.length > 0 ? `${selectedFiles.length} file(s) selected` : 'Choose academic PDF, DOCX, or TXT files'}
            </span>
            <span className="mt-1 text-xs text-slate-400">
              {selectedFiles.length > 0
                ? selectedFiles.map((f) => f.name).slice(0, 4).join(', ')
                : 'Multiple files supported for bulk extraction'}
            </span>
            <input
              type="file"
              multiple
              accept=".pdf,.docx,.doc,.txt,.rtf,.odt"
              onChange={(e) => setSelectedFiles(Array.from(e.target.files || []))}
              className="hidden"
            />
          </label>
          <button type="submit" disabled={processing || selectedFiles.length === 0} className="btn-primary w-full justify-center">
            {processing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            {processing ? 'Processing Documents & Extracting Excerpts...' : `Extract Excerpts from ${selectedFiles.length} File(s)`}
          </button>
        </form>

        <form onSubmit={handleDirectorySubmit} className="card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <FolderOpen className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Process Server Directory Under datasets/</h2>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Specify a relative path inside the configured <span className="font-mono">datasets/</span> root (for example <span className="font-mono">DSpace</span> or <span className="font-mono">original_documents</span>) to bulk-extract excerpts from every academic document in that folder.
          </p>
          <div>
            <label className="mb-1 block text-xs font-medium">Relative Directory Path</label>
            <input
              type="text"
              required
              value={directoryPath}
              onChange={(e) => setDirectoryPath(e.target.value)}
              placeholder="e.g. DSpace"
              className="input-field font-mono"
            />
          </div>
          <button type="submit" disabled={processing || !directoryPath.trim()} className="btn-secondary w-full justify-center">
            {processing ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderOpen className="h-4 w-4" />}
            {processing ? 'Scanning & Extracting...' : 'Bulk Extract Directory'}
          </button>
        </form>
      </div>
    </div>
  );
};
