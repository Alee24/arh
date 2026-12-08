import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Folder,
  Globe,
  Loader2,
  Play,
  Save,
  Search,
  ShieldAlert,
} from 'lucide-react';
import { apiRequest } from '../lib/api';

interface DirectoryRepo {
  name: string;
  institution: string;
  country: string;
  url: string;
  platform_hint: string;
  works_count?: number | null;
  source: string;
}

const FORMAT_OPTIONS = ['pdf', 'docx', 'doc', 'txt', 'rtf', 'odt'];
const DATE_FIELDS = [
  { value: 'publication', label: 'Original Publication Date' },
  { value: 'submission', label: 'Repository Submission Date' },
  { value: 'accession', label: 'Repository Accession Date' },
  { value: 'availability', label: 'Repository Availability Date' },
  { value: 'modification', label: 'Last Modification Date' },
];

export const AddRepositoryPage: React.FC = () => {
  const navigate = useNavigate();

  const [url, setUrl] = useState('');
  const [probing, setProbing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [probeResult, setProbeResult] = useState<any | null>(null);

  // Built-in academic repository search
  const [dirQuery, setDirQuery] = useState('');
  const [dirLoading, setDirLoading] = useState(false);
  const [dirResults, setDirResults] = useState<DirectoryRepo[]>([]);
  const [showDirectory, setShowDirectory] = useState(true);

  const searchDirectory = async (q: string) => {
    setDirLoading(true);
    try {
      const res = await apiRequest<{ results: DirectoryRepo[] }>(
        `/api/repositories/directory-search?q=${encodeURIComponent(q.trim())}&limit=12`
      );
      setDirResults(res.results || []);
    } catch {
      setDirResults([]);
    } finally {
      setDirLoading(false);
    }
  };

  useEffect(() => {
    searchDirectory('');
  }, []);

  // Form fields populated after probe
  const [repoName, setRepoName] = useState('');
  const [institutionName, setInstitutionName] = useState('');
  const [outputDir, setOutputDir] = useState('');
  const [concurrency, setConcurrency] = useState(8);
  const [rateLimitRps, setRateLimitRps] = useState(6.0);
  const [respectRobots, setRespectRobots] = useState(true);
  const [includeSupplementary, setIncludeSupplementary] = useState(false);
  const [excludeIncompatibleLicenses, setExcludeIncompatibleLicenses] = useState(false);
  const [allowedFormats, setAllowedFormats] = useState<string[]>(['pdf', 'docx']);
  const [scheduleCron, setScheduleCron] = useState('');
  const [maxItems, setMaxItems] = useState<string>('');

  // Section 3 & 18: Operating Mode & Excerpt Extraction Config (Mode A is Default!)
  const [operatingMode, setOperatingMode] = useState<'excerpt_only' | 'full_download' | 'combined'>('excerpt_only');
  const [wordLengths, setWordLengths] = useState<number[]>([100, 250, 500, 1000]);
  const [customLengthsText, setCustomLengthsText] = useState('');
  const [excerptsPerDoc, setExcerptsPerDoc] = useState(1);
  const [targetExcerpts, setTargetExcerpts] = useState('');
  const [targetDocuments, setTargetDocuments] = useState('');
  const [targetWords, setTargetWords] = useState('');
  const [targetPerUni, setTargetPerUni] = useState('');
  const [filenameStyle, setFilenameStyle] = useState<'doc_id' | 'with_title'>('doc_id');
  const [batchUrlsText, setBatchUrlsText] = useState('');
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [batchResult, setBatchResult] = useState<any | null>(null);
  const [extractionStrategy, setExtractionStrategy] = useState<'middle_body' | 'random' | 'section_specific' | 'stratified'>('middle_body');
  const [extractionMethod, setExtractionMethod] = useState<'exact_word_count' | 'sentence_preserving'>('exact_word_count');
  const [sentenceTolerancePct, setSentenceTolerancePct] = useState(15);
  const [nestedMode, setNestedMode] = useState(false);
  const [randomSeed, setRandomSeed] = useState(42);
  const [minQualityScore, setMinQualityScore] = useState(0.55);
  const [requiredLanguage, setRequiredLanguage] = useState('');
  const [simhashMaxDist, setSimhashMaxDist] = useState(5);
  const [enableOcr, setEnableOcr] = useState(false);
  const [excludePiiBlocks, setExcludePiiBlocks] = useState(false);
  const [eligibleSectionsText, setEligibleSectionsText] = useState('');
  const [excludedSectionsText, setExcludedSectionsText] = useState('abstract,references,bibliography,appendix');

  // Hierarchy preview selection
  const [selectedCommExt, setSelectedCommExt] = useState<Set<string>>(new Set());
  const [selectedCollExt, setSelectedCollExt] = useState<Set<string>>(new Set());
  const [expandedComms, setExpandedComms] = useState<Set<string>>(new Set());

  // Date filter settings for immediate harvest
  const [dateField, setDateField] = useState('publication');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [yearsText, setYearsText] = useState('');
  const [publishedBefore, setPublishedBefore] = useState('');
  const [uploadedBefore, setUploadedBefore] = useState('');
  const [excludeMissingDates, setExcludeMissingDates] = useState(false);

  const runProbeForUrl = async (targetUrl: string) => {
    setError(null);
    setProbing(true);
    setProbeResult(null);
    try {
      const res = await apiRequest<any>('/api/repositories/probe', {
        method: 'POST',
        body: JSON.stringify({
          url: targetUrl.trim(),
          respect_robots_txt: respectRobots,
          include_hierarchy: true,
        }),
      });
      setProbeResult(res);
      setRepoName(res.detection.repository_name || '');
      setInstitutionName(res.detection.institution_name || '');
      const allComms = new Set<string>((res.hierarchy?.communities || []).map((c: any) => c.external_id));
      setExpandedComms(allComms);
      setSelectedCommExt(new Set());
      setSelectedCollExt(new Set());
    } catch (err: any) {
      setError(err.message || 'Connection test and platform detection failed.');
    } finally {
      setProbing(false);
    }
  };

  const handleProbe = async (e: React.FormEvent) => {
    e.preventDefault();
    await runProbeForUrl(url);
  };

  const toggleFormat = (fmt: string) => {
    setAllowedFormats((prev) =>
      prev.includes(fmt) ? prev.filter((x) => x !== fmt) : [...prev, fmt]
    );
  };

  const toggleSet = (setter: React.Dispatch<React.SetStateAction<Set<string>>>, id: string) => {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleRegister = async (launchHarvest: boolean) => {
    setError(null);
    setSaving(true);
    try {
      const normalizedEntry = url.trim();
      let repo: any = null;

      try {
        repo = await apiRequest<any>('/api/repositories', {
          method: 'POST',
          body: JSON.stringify({
            entry_url: normalizedEntry,
            name: repoName || undefined,
            institution_name: institutionName || undefined,
            platform_type: probeResult?.detection?.platform_type,
            discovery_strategy: probeResult?.detection?.discovery_strategy,
            api_base_url: probeResult?.detection?.api_base_url,
            oai_pmh_url: probeResult?.detection?.oai_pmh_url,
            base_url: probeResult?.detection?.base_url,
            scope_type: probeResult?.detection?.scope_type,
            robots_policy: probeResult?.detection?.robots_policy_summary,
            concurrency_limit: concurrency,
            rate_limit_rps: rateLimitRps,
            output_directory: outputDir.trim() || undefined,
            allowed_formats: allowedFormats.length ? allowedFormats : ['pdf'],
            include_supplementary: includeSupplementary,
            respect_robots_txt: respectRobots,
            sync_schedule_cron: scheduleCron.trim() || undefined,
            run_initial_discovery: true,
            discovered_hierarchy: probeResult?.hierarchy ?? null,
          }),
        });
      } catch (regErr: any) {
        // If already registered, cleanly reuse the existing repository so harvesting can start immediately!
        if (String(regErr.message || '').toLowerCase().includes('already registered')) {
          const allRepos = await apiRequest<any[]>('/api/repositories');
          repo = allRepos.find(
            (r) =>
              r.entry_url === normalizedEntry ||
              r.entry_url.replace(/\/$/, '') === normalizedEntry.replace(/\/$/, '')
          );
          if (!repo) throw regErr;
        } else {
          throw regErr;
        }
      }

      if (launchHarvest) {
        // Resolve selected external IDs to persisted DB IDs via hierarchy endpoint
        const hier = await apiRequest<any>(`/api/repositories/${repo.id}/hierarchy?include_submissions=false`);
        const commDbIds: number[] = [];
        const collDbIds: number[] = [];
        const walkComm = (nodes: any[]) => {
          for (const n of nodes) {
            if (selectedCommExt.has(n.external_id)) commDbIds.push(n.id);
            for (const col of n.collections || []) {
              if (selectedCollExt.has(col.external_id)) collDbIds.push(col.id);
            }
            walkComm(n.subcommunities || []);
          }
        };
        walkComm(hier.communities || []);
        for (const col of hier.orphan_collections || []) {
          if (selectedCollExt.has(col.external_id)) collDbIds.push(col.id);
        }

        const years = yearsText
          .split(',')
          .map((s) => parseInt(s.trim(), 10))
          .filter((n) => !Number.isNaN(n));
        const parsedMax = maxItems.trim() ? parseInt(maxItems.trim(), 10) : null;
        const customLens = customLengthsText
          .split(',')
          .map((s) => parseInt(s.trim(), 10))
          .filter((n) => !Number.isNaN(n) && n >= 20);
        const mergedLengths = Array.from(new Set([...wordLengths, ...customLens])).sort((a, b) => a - b);
        const parsedTargetExcerpts = targetExcerpts.trim() ? parseInt(targetExcerpts.trim(), 10) : null;
        const parsedTargetDocs = targetDocuments.trim() ? parseInt(targetDocuments.trim(), 10) : null;
        const parsedTargetWords = targetWords.trim() ? parseInt(targetWords.trim(), 10) : null;
        const parsedTargetPerUni = targetPerUni.trim() ? parseInt(targetPerUni.trim(), 10) : null;

        await apiRequest('/api/jobs', {
          method: 'POST',
          body: JSON.stringify({
            repository_id: repo.id,
            job_type: 'harvest',
            operating_mode: operatingMode,
            selected_community_ids: commDbIds,
            selected_collection_ids: collDbIds,
            date_filter_config: {
              date_field: dateField,
              start_date: startDate || null,
              end_date: endDate || null,
              years,
              published_before: publishedBefore || null,
              uploaded_before: uploadedBefore || null,
              exclude_missing_or_ambiguous: excludeMissingDates,
            },
            allowed_formats: allowedFormats.length ? allowedFormats : ['pdf'],
            include_supplementary: includeSupplementary,
            exclude_incompatible_licenses: excludeIncompatibleLicenses,
            output_directory: outputDir.trim() || null,
            concurrency,
            rate_limit_rps: rateLimitRps,
            max_items: parsedMax && !Number.isNaN(parsedMax) && parsedMax > 0 ? parsedMax : null,
            extraction_config: {
              word_lengths: mergedLengths.length ? mergedLengths : [100, 250, 500, 1000],
              excerpts_per_document: excerptsPerDoc,
              extraction_strategy: extractionStrategy,
              extraction_method: extractionMethod,
              sentence_tolerance_pct: sentenceTolerancePct,
              eligible_sections: eligibleSectionsText.split(',').map((s) => s.trim()).filter(Boolean),
              excluded_sections: excludedSectionsText.split(',').map((s) => s.trim()).filter(Boolean),
              nested_mode: nestedMode,
              random_seed: randomSeed,
              enable_ocr: enableOcr,
              min_quality_score: minQualityScore,
              required_language: requiredLanguage.trim() || null,
              simhash_max_distance: simhashMaxDist,
              cutoff_date: publishedBefore.trim() || '2021-01-01',
              retain_original_documents: operatingMode !== 'excerpt_only',
              target_excerpts: parsedTargetExcerpts && !Number.isNaN(parsedTargetExcerpts) ? parsedTargetExcerpts : null,
              filename_style: filenameStyle,
              exclusion_rules: { exclude_pii_blocks: excludePiiBlocks },
            },
            collection_targets: {
              target_documents: parsedTargetDocs && !Number.isNaN(parsedTargetDocs) ? parsedTargetDocs : null,
              target_excerpts: parsedTargetExcerpts && !Number.isNaN(parsedTargetExcerpts) ? parsedTargetExcerpts : null,
              target_words: parsedTargetWords && !Number.isNaN(parsedTargetWords) ? parsedTargetWords : null,
              target_excerpts_per_university: parsedTargetPerUni && !Number.isNaN(parsedTargetPerUni) ? parsedTargetPerUni : null,
            },
          }),
        });
        navigate('/jobs');
      } else {
        navigate(`/explorer?repoId=${repo.id}`);
      }
    } catch (err: any) {
      setError(err.message || 'Failed to register repository.');
    } finally {
      setSaving(false);
    }
  };

  const communities: any[] = probeResult?.hierarchy?.communities || [];
  const collections: any[] = probeResult?.hierarchy?.collections || [];
  const rootComms = communities.filter((c) => !c.parent_external_id);
  const childCommsByParent = (pid: string) => communities.filter((c) => c.parent_external_id === pid);
  const collsByComm = (cid: string | null) => collections.filter((c) => (c.community_external_id || null) === cid);

  const renderPreviewCommunity = (comm: any, depth = 0) => {
    const isExpanded = expandedComms.has(comm.external_id);
    const subs = childCommsByParent(comm.external_id);
    const cols = collsByComm(comm.external_id);
    return (
      <div key={comm.external_id} style={{ marginLeft: depth * 18 }} className="my-1">
        <div className="flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-slate-50 dark:hover:bg-slate-800/60">
          <button
            type="button"
            onClick={() => toggleSet(setExpandedComms, comm.external_id)}
            className="text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
          >
            {isExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </button>
          <input
            type="checkbox"
            checked={selectedCommExt.has(comm.external_id)}
            onChange={() => toggleSet(setSelectedCommExt, comm.external_id)}
            className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
          />
          <Folder className="h-4 w-4 text-amber-500" />
          <span className="text-sm font-medium text-slate-800 dark:text-slate-200">{comm.name}</span>
          {comm.handle && <span className="font-mono text-xs text-slate-400">({comm.handle})</span>}
        </div>
        {isExpanded && (
          <div className="ml-6 border-l border-slate-200 pl-3 dark:border-slate-800">
            {subs.map((sc) => renderPreviewCommunity(sc, depth + 1))}
            {cols.map((col) => (
              <label
                key={col.external_id}
                className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1 text-sm hover:bg-slate-50 dark:hover:bg-slate-800/60"
              >
                <input
                  type="checkbox"
                  checked={selectedCollExt.has(col.external_id)}
                  onChange={() => toggleSet(setSelectedCollExt, col.external_id)}
                  className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                />
                <span className="text-slate-700 dark:text-slate-300">{col.name}</span>
                {col.item_count > 0 && (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-500 dark:bg-slate-800">
                    {col.item_count} items
                  </span>
                )}
              </label>
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">Add Repository</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Enter a repository homepage, community URL, subcommunity URL, collection URL, or individual submission URL.
        </p>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      {/* Built-in Open Academic Repository Search */}
      <div className="card p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Search Open Academic Repositories
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Find university and institutional repositories by name, country, or discipline, then load the link directly below.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowDirectory((v) => !v)}
            className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
          >
            {showDirectory ? 'Hide Directory' : 'Show Directory'}
          </button>
        </div>

        {showDirectory && (
          <>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                searchDirectory(dirQuery);
              }}
              className="flex flex-col gap-2 sm:flex-row"
            >
              <div className="relative flex-1">
                <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={dirQuery}
                  onChange={(e) => setDirQuery(e.target.value)}
                  placeholder="Search repositories (e.g. Kenya, Nairobi, MIT, medicine, computer science, Uganda)..."
                  className="input-field pl-10"
                />
              </div>
              <button type="submit" disabled={dirLoading} className="btn-secondary shrink-0">
                {dirLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                Search Repositories
              </button>
            </form>

            {dirResults.length > 0 ? (
              <div className="grid max-h-72 grid-cols-1 gap-2.5 overflow-y-auto pr-1 md:grid-cols-2">
                {dirResults.map((repo) => (
                  <div
                    key={repo.url}
                    className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 p-3 text-xs transition hover:border-brand-300 hover:bg-slate-50 dark:border-slate-800 dark:hover:border-brand-800 dark:hover:bg-slate-900/60"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="truncate font-semibold text-slate-900 dark:text-white" title={repo.name}>
                        {repo.name}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                        {repo.country && (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono uppercase dark:bg-slate-800">
                            {repo.country}
                          </span>
                        )}
                        <span>{repo.platform_hint}</span>
                        {typeof repo.works_count === 'number' && repo.works_count > 0 && (
                          <span className="font-mono">{repo.works_count.toLocaleString()} works</span>
                        )}
                      </div>
                      <a
                        href={repo.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex max-w-full items-center gap-1 truncate font-mono text-[11px] text-brand-600 hover:underline dark:text-brand-400"
                      >
                        <span className="truncate">{repo.url}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    </div>
                    <button
                      type="button"
                      disabled={probing}
                      onClick={() => {
                        setUrl(repo.url);
                        setShowDirectory(false);
                        runProbeForUrl(repo.url);
                      }}
                      className="btn-primary shrink-0 px-2.5 py-1.5 text-[11px]"
                    >
                      Use Link
                      <ArrowRight className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              !dirLoading && (
                <p className="text-xs text-slate-400">
                  No directory matches found. Paste any repository URL directly in the box below.
                </p>
              )
            )}
          </>
        )}
      </div>

      {/* Step 1: URL & Platform Detection */}
      <form onSubmit={handleProbe} className="card p-6">
        <label className="mb-2 block text-sm font-semibold text-slate-900 dark:text-white">
          Repository or Scope URL
        </label>
        <div className="flex flex-col gap-3 sm:flex-row">
          <div className="relative flex-1">
            <Globe className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://repository.university.edu/ or .../handle/12345/678"
              className="input-field pl-10"
            />
          </div>
          <button type="submit" disabled={probing || !url.trim()} className="btn-primary shrink-0">
            {probing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
            {probing ? 'Testing Connection & Detecting...' : 'Detect Platform & Preview Hierarchy'}
          </button>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-slate-500 dark:text-slate-400">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={respectRobots}
              onChange={(e) => setRespectRobots(e.target.checked)}
              className="rounded border-slate-300 text-brand-600"
            />
            Respect robots.txt policy (recommended)
          </label>
          <span>Supports DSpace 5-8, EPrints, InvenioRDM, Digital Commons, OAI-PMH, custom web & direct links.</span>
        </div>
      </form>

      {/* Batch Multi-Repository URL Input (Section 2) */}
      <div className="card p-6 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Batch Multi-Repository URLs (Optional)
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Paste multiple university repository, community, collection, or submission URLs (one per line) to register and harvest them together with your date filters, excerpt settings, and collection targets below.
            </p>
          </div>
          <button
            type="button"
            disabled={batchSubmitting || !batchUrlsText.trim()}
            onClick={async () => {
              const urls = batchUrlsText.split(/\r?\n/).map((u) => u.trim()).filter(Boolean);
              if (urls.length === 0) return;
              setError(null);
              setBatchResult(null);
              setBatchSubmitting(true);
              try {
                const customLens = customLengthsText.split(',').map((s) => parseInt(s.trim(), 10)).filter((n) => !Number.isNaN(n) && n >= 20);
                const mergedLengths = Array.from(new Set([...wordLengths, ...customLens])).sort((a, b) => a - b);
                const parsedMax = maxItems.trim() ? parseInt(maxItems.trim(), 10) : null;
                const res = await apiRequest<any>('/api/repositories/batch', {
                  method: 'POST',
                  body: JSON.stringify({
                    urls,
                    output_directory: outputDir.trim() || null,
                    concurrency_limit: concurrency,
                    rate_limit_rps: rateLimitRps,
                    respect_robots_txt: respectRobots,
                    allowed_formats: allowedFormats.length ? allowedFormats : ['pdf', 'docx'],
                    auto_harvest: true,
                    operating_mode: operatingMode,
                    max_items: parsedMax && !Number.isNaN(parsedMax) && parsedMax > 0 ? parsedMax : null,
                    date_filter_config: {
                      date_field: dateField,
                      start_date: startDate || null,
                      end_date: endDate || null,
                      published_before: publishedBefore || null,
                      uploaded_before: uploadedBefore || null,
                      exclude_missing_or_ambiguous: excludeMissingDates,
                    },
                    extraction_config: {
                      word_lengths: mergedLengths.length ? mergedLengths : [100, 250, 500, 1000],
                      excerpts_per_document: excerptsPerDoc,
                      extraction_strategy: extractionStrategy,
                      extraction_method: extractionMethod,
                      nested_mode: nestedMode,
                      random_seed: randomSeed,
                      enable_ocr: enableOcr,
                      filename_style: filenameStyle,
                      cutoff_date: publishedBefore.trim() || '2021-01-01',
                      retain_original_documents: operatingMode !== 'excerpt_only',
                    },
                    collection_targets: {
                      target_documents: targetDocuments.trim() ? parseInt(targetDocuments.trim(), 10) : null,
                      target_excerpts: targetExcerpts.trim() ? parseInt(targetExcerpts.trim(), 10) : null,
                      target_words: targetWords.trim() ? parseInt(targetWords.trim(), 10) : null,
                      target_excerpts_per_university: targetPerUni.trim() ? parseInt(targetPerUni.trim(), 10) : null,
                    },
                  }),
                });
                setBatchResult(res);
                if ((res.jobs_launched || []).length > 0 && (res.errors || []).length === 0) {
                  navigate('/jobs');
                }
              } catch (err: any) {
                setError(err.message || 'Batch repository submission failed.');
              } finally {
                setBatchSubmitting(false);
              }
            }}
            className="btn-primary text-xs"
          >
            {batchSubmitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {batchSubmitting ? 'Registering & Launching...' : 'Register & Harvest All URLs'}
          </button>
        </div>
        <textarea
          rows={3}
          value={batchUrlsText}
          onChange={(e) => setBatchUrlsText(e.target.value)}
          placeholder={'https://erepository.uonbi.ac.ke/\nhttps://su-plus.strathmore.edu/\nhttps://ir-library.ku.ac.ke/'}
          className="input-field font-mono text-xs"
        />
        {batchResult && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
            Batch completed: {batchResult.created_count} created, {batchResult.reused_count} reused, {(batchResult.jobs_launched || []).length} jobs launched, {(batchResult.errors || []).length} errors.
          </div>
        )}
      </div>

      {/* Detection Banner */}
      {probeResult && (
        <div className="card p-6 space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200 pb-4 dark:border-slate-800">
            <div className="flex items-start gap-3">
              {probeResult.detection.connection_ok && probeResult.detection.robots_allowed ? (
                <CheckCircle2 className="mt-0.5 h-5 w-5 text-emerald-600" />
              ) : (
                <ShieldAlert className="mt-0.5 h-5 w-5 text-amber-600" />
              )}
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Platform Detected: <span className="font-mono uppercase">{probeResult.detection.platform_type}</span>
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Strategy: <span className="font-mono">{probeResult.detection.discovery_strategy}</span> · Scope:{' '}
                  <span className="font-mono">{probeResult.detection.scope_type}</span> · Confidence:{' '}
                  {Math.round((probeResult.detection.confidence || 0) * 100)}% · HTTP {probeResult.detection.http_status || 'OK'}
                </p>
                <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                  Robots policy: {probeResult.detection.robots_policy_summary}
                </p>
                {(probeResult.detection.notes || []).length > 0 && (
                  <ul className="mt-2 list-disc pl-4 text-xs text-slate-500 dark:text-slate-400">
                    {probeResult.detection.notes.map((n: string, i: number) => (
                      <li key={i}>{n}</li>
                    ))}
                  </ul>
                )}
                {(probeResult.hierarchy?.warnings || []).length > 0 && (
                  <div className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-200">
                    {probeResult.hierarchy.warnings.join(' | ')}
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Hierarchy Tree Preview */}
          <div>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                Discovered Repository Hierarchy Preview
              </h3>
              <span className="text-xs text-slate-500">
                {communities.length} communities, {collections.length} collections
                {selectedCommExt.size + selectedCollExt.size > 0
                  ? ` (${selectedCommExt.size + selectedCollExt.size} selected)`
                  : ' (leave unchecked to include entire scope)'}
              </span>
            </div>
            <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50/50 p-3 dark:border-slate-800 dark:bg-slate-950/60">
              {rootComms.map((c) => renderPreviewCommunity(c))}
              {collsByComm(null).map((col) => (
                <label
                  key={col.external_id}
                  className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <input
                    type="checkbox"
                    checked={selectedCollExt.has(col.external_id)}
                    onChange={() => toggleSet(setSelectedCollExt, col.external_id)}
                    className="rounded border-slate-300 text-brand-600"
                  />
                  <span className="font-medium text-slate-800 dark:text-slate-200">{col.name}</span>
                  {col.item_count > 0 && (
                    <span className="font-mono text-xs text-slate-400">({col.item_count} items)</span>
                  )}
                </label>
              ))}
              {communities.length === 0 && collections.length === 0 && (
                <p className="text-xs text-slate-500">
                  No nested communities reported during preview; submissions will be discovered directly from the entered URL.
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Operating Mode & Section 18 Excerpt Extraction Configuration */}
      <div className="card p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Collection Operating Mode & Excerpt Extraction Settings
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Mode A (Excerpt Extraction Only) is the default — retrieves documents temporarily, extracts clean academic prose, and deletes the temporary source file automatically.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setDateField('publication');
              setPublishedBefore('2021-01-01');
              setUploadedBefore('2021-01-01');
              setExcludeMissingDates(true);
            }}
            className="btn-secondary text-xs"
          >
            Apply Pre-2021 Research Preset (&lt; 2021-01-01)
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {[
            {
              id: 'excerpt_only',
              title: 'Mode A: Excerpt Extraction Only (Default)',
              desc: 'Temporarily retrieve document, extract 100/250/500/1,000-word excerpts, save dataset rows, delete temporary source file.',
            },
            {
              id: 'full_download',
              title: 'Mode B: Full Document Download',
              desc: 'Download and permanently retain original verified PDF/DOCX documents organized by publication date and title.',
            },
            {
              id: 'combined',
              title: 'Mode C: Combined Collection',
              desc: 'Retain original academic documents AND extract structured research excerpts in a single pass.',
            },
          ].map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => setOperatingMode(m.id as any)}
              className={`rounded-xl border p-3.5 text-left transition ${
                operatingMode === m.id
                  ? 'border-brand-600 bg-brand-50/70 dark:bg-brand-950/50'
                  : 'border-slate-200 hover:border-slate-300 dark:border-slate-800'
              }`}
            >
              <div className="text-xs font-semibold text-slate-900 dark:text-white">{m.title}</div>
              <p className="mt-1 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">{m.desc}</p>
            </button>
          ))}
        </div>

        {operatingMode !== 'full_download' && (
          <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/60 p-4 dark:border-slate-800 dark:bg-slate-950/40">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="lg:col-span-2">
                <label className="mb-1.5 block text-xs font-medium">Excerpt Word Lengths</label>
                <div className="flex flex-wrap items-center gap-2">
                  {[100, 250, 500, 1000].map((L) => {
                    const active = wordLengths.includes(L);
                    return (
                      <button
                        key={L}
                        type="button"
                        onClick={() =>
                          setWordLengths((prev) =>
                            prev.includes(L) ? prev.filter((x) => x !== L) : [...prev, L].sort((a, b) => a - b)
                          )
                        }
                        className={`rounded-md border px-2.5 py-1 font-mono text-xs font-semibold ${
                          active
                            ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-950 dark:text-brand-300'
                            : 'border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-400'
                        }`}
                      >
                        {L}w
                      </button>
                    );
                  })}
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
                <select value={extractionStrategy} onChange={(e) => setExtractionStrategy(e.target.value as any)} className="input-field text-xs">
                  <option value="middle_body">Middle Body (30–70% eligible)</option>
                  <option value="random">Random (Seeded)</option>
                  <option value="section_specific">Section-Specific</option>
                  <option value="stratified">Stratified Across Sections</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">Word Count Integrity</label>
                <select value={extractionMethod} onChange={(e) => setExtractionMethod(e.target.value as any)} className="input-field text-xs">
                  <option value="exact_word_count">Exact Word Count</option>
                  <option value="sentence_preserving">Sentence-Preserving (±{sentenceTolerancePct}%)</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
              <div>
                <label className="mb-1 block text-[11px] font-medium">Excerpts / Length</label>
                <input type="number" min={1} max={20} value={excerptsPerDoc} onChange={(e) => setExcerptsPerDoc(Number(e.target.value))} className="input-field font-mono text-xs" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Target Excerpts Cap</label>
                <input type="number" min={1} value={targetExcerpts} onChange={(e) => setTargetExcerpts(e.target.value)} placeholder="Unlimited" className="input-field font-mono text-xs" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Random Seed</label>
                <input type="number" value={randomSeed} onChange={(e) => setRandomSeed(Number(e.target.value))} className="input-field font-mono text-xs" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Min Quality (0–1)</label>
                <input type="number" step="0.05" min={0} max={1} value={minQualityScore} onChange={(e) => setMinQualityScore(Number(e.target.value))} className="input-field font-mono text-xs" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Language Filter</label>
                <input type="text" value={requiredLanguage} onChange={(e) => setRequiredLanguage(e.target.value)} placeholder="Any (or en)" className="input-field font-mono text-xs" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Dedup SimHash Dist</label>
                <input type="number" min={0} max={20} value={simhashMaxDist} onChange={(e) => setSimhashMaxDist(Number(e.target.value))} className="input-field font-mono text-xs" />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11px] font-medium">Eligible Academic Sections (optional comma-separated)</label>
                <input
                  type="text"
                  value={eligibleSectionsText}
                  onChange={(e) => setEligibleSectionsText(e.target.value)}
                  placeholder="Leave blank for all eligible body, or: literature_review, methodology, discussion"
                  className="input-field font-mono text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium">Excluded Sections</label>
                <input
                  type="text"
                  value={excludedSectionsText}
                  onChange={(e) => setExcludedSectionsText(e.target.value)}
                  className="input-field font-mono text-xs"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
              <div className="flex flex-wrap items-center gap-4 text-slate-600 dark:text-slate-300">
                <label className="inline-flex items-center gap-1.5 font-medium">
                  <span>Passage Mode:</span>
                  <select
                    value={nestedMode ? 'nested' : 'independent'}
                    onChange={(e) => setNestedMode(e.target.value === 'nested')}
                    className="input-field py-1 text-xs"
                  >
                    <option value="independent">Independent (Non-Overlapping Passages)</option>
                    <option value="nested">Nested (100/250/500 Derived from Same 1,000w Passage)</option>
                  </select>
                </label>
                <label className="inline-flex items-center gap-1.5 font-medium">
                  <span>TXT Filename:</span>
                  <select
                    value={filenameStyle}
                    onChange={(e) => setFilenameStyle(e.target.value as 'doc_id' | 'with_title')}
                    className="input-field py-1 text-xs font-mono"
                  >
                    <option value="doc_id">YYYY-MM-DD_DOC000001_100words.txt</option>
                    <option value="with_title">YYYY-MM-DD_DOC000001_Title_100words.txt</option>
                  </select>
                </label>
                <label className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={enableOcr} onChange={(e) => setEnableOcr(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                  Enable OCR for scanned PDFs
                </label>
                <label className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={excludePiiBlocks} onChange={(e) => setExcludePiiBlocks(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
                  Exclude blocks containing PII
                </label>
              </div>
              {/* Collection Targets (Section 14 — supports up to 60,000+ source documents) */}
              <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-white/70 p-3 dark:border-slate-800 dark:bg-slate-900/50 sm:grid-cols-4">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    Target Documents (up to 60,000+)
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={500000}
                    value={targetDocuments}
                    onChange={(e) => setTargetDocuments(e.target.value)}
                    placeholder="Blank = unlimited"
                    className="input-field py-1 font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    Target Accepted Excerpts
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={2000000}
                    value={targetExcerpts}
                    onChange={(e) => setTargetExcerpts(e.target.value)}
                    placeholder="Blank = unlimited"
                    className="input-field py-1 font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    Target Total Words
                  </label>
                  <input
                    type="number"
                    min={100}
                    max={500000000}
                    value={targetWords}
                    onChange={(e) => setTargetWords(e.target.value)}
                    placeholder="e.g. 500000"
                    className="input-field py-1 font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-400">
                    Target Excerpts / University
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={500000}
                    value={targetPerUni}
                    onChange={(e) => setTargetPerUni(e.target.value)}
                    placeholder="e.g. 1000"
                    className="input-field py-1 font-mono text-xs"
                  />
                </div>
              </div>
              {(() => {
                const isUnlimited = !maxItems.trim();
                const targetDocs = isUnlimited ? 0 : Math.max(1, parseInt(maxItems, 10) || 500);
                const effDocs = isUnlimited ? 0 : Math.max(1, Math.round(targetDocs * 0.85));
                const customLens = customLengthsText.split(',').map((s) => parseInt(s.trim(), 10)).filter((n) => !Number.isNaN(n) && n >= 20);
                const lens = Array.from(new Set([...wordLengths, ...customLens]));
                const rows = effDocs * excerptsPerDoc * Math.max(lens.length, 1);
                const estWords = lens.reduce((acc, L) => acc + effDocs * excerptsPerDoc * L, 0);
                return (
                  <div className="rounded-lg bg-brand-50 px-3 py-1.5 font-mono text-[11px] font-semibold text-brand-800 dark:bg-brand-950 dark:text-brand-200">
                    {isUnlimited
                      ? `Unlimited Scope: harvesting ALL eligible documents (${lens.length} excerpt length${lens.length === 1 ? '' : 's'} per doc · streaming parallel download + extraction)`
                      : `Est. Yield: ~${rows.toLocaleString()} dataset rows · ~${estWords.toLocaleString()} words (from ${targetDocs.toLocaleString()} docs)`}
                  </div>
                );
              })()}
            </div>
          </div>
        )}
      </div>

      {/* Configuration Grid */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Repository & Download Settings */}
        <div className="card space-y-4 p-6">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Repository & Harvesting Configuration
          </h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Repository Display Name
              </label>
              <input
                type="text"
                value={repoName}
                onChange={(e) => setRepoName(e.target.value)}
                placeholder="Auto-detected if blank"
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Institution Name
              </label>
              <input
                type="text"
                value={institutionName}
                onChange={(e) => setInstitutionName(e.target.value)}
                placeholder="e.g. University of Nairobi"
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Output Subdirectory (within datasets/)
              </label>
              <input
                type="text"
                value={outputDir}
                onChange={(e) => setOutputDir(e.target.value)}
                placeholder="Leave blank for default datasets/"
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Incremental Sync Cron (Optional)
              </label>
              <input
                type="text"
                value={scheduleCron}
                onChange={(e) => setScheduleCron(e.target.value)}
                placeholder="e.g. 0 2 * * 0"
                className="input-field font-mono"
              />
            </div>
            <div className="sm:col-span-2">
              <label className="mb-1.5 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Harvest Speed Profile (Streaming Discovery + Parallel Downloads)
              </label>
              <div className="flex flex-wrap gap-1.5">
                {[
                  { label: 'Fast (8x · 6 req/s)', c: 8, r: 6.0 },
                  { label: 'Turbo (16x · 15 req/s)', c: 16, r: 15.0 },
                  { label: 'Max (24x · 25 req/s)', c: 24, r: 25.0 },
                  { label: 'Polite (2x · 1 req/s)', c: 2, r: 1.0 },
                ].map((preset) => {
                  const active = concurrency === preset.c && rateLimitRps === preset.r;
                  return (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => {
                        setConcurrency(preset.c);
                        setRateLimitRps(preset.r);
                      }}
                      className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold transition ${
                        active
                          ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-200'
                          : 'border-slate-300 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300'
                      }`}
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Download Concurrency (1–32)
              </label>
              <input
                type="number"
                min={1}
                max={32}
                value={concurrency}
                onChange={(e) => setConcurrency(Number(e.target.value))}
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Request Rate Limit (req/sec, up to 50)
              </label>
              <input
                type="number"
                step="0.5"
                min={0.1}
                max={50}
                value={rateLimitRps}
                onChange={(e) => setRateLimitRps(Number(e.target.value))}
                className="input-field"
              />
            </div>
            <div className="sm:col-span-2">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                <label className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                  Max Submissions per Harvest Batch (blank = Unlimited / ALL documents)
                </label>
                <div className="flex flex-wrap gap-1">
                  {[
                    { label: 'Unlimited (All)', val: '' },
                    { label: '250', val: '250' },
                    { label: '500', val: '500' },
                    { label: '1,000', val: '1000' },
                    { label: '5,000', val: '5000' },
                  ].map((opt) => (
                    <button
                      key={opt.label}
                      type="button"
                      onClick={() => setMaxItems(opt.val)}
                      className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold transition ${
                        maxItems === opt.val
                          ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-200'
                          : 'border-slate-300 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-400'
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
              <input
                type="number"
                min={1}
                max={500000}
                value={maxItems}
                onChange={(e) => setMaxItems(e.target.value)}
                placeholder="Blank = Unlimited (harvest ALL available documents)"
                className="input-field font-mono"
              />
            </div>
          </div>

          <div>
            <label className="mb-2 block text-xs font-medium text-slate-700 dark:text-slate-300">
              Allowed Academic File Formats
            </label>
            <div className="flex flex-wrap gap-2">
              {FORMAT_OPTIONS.map((fmt) => {
                const active = allowedFormats.includes(fmt);
                return (
                  <button
                    key={fmt}
                    type="button"
                    onClick={() => toggleFormat(fmt)}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-semibold uppercase transition ${
                      active
                        ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-200'
                        : 'border-slate-300 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-400'
                    }`}
                  >
                    {fmt}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-2 pt-1 text-xs text-slate-700 dark:text-slate-300">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={includeSupplementary}
                onChange={(e) => setIncludeSupplementary(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Include supplementary attachments (excluded by default)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={excludeIncompatibleLicenses}
                onChange={(e) => setExcludeIncompatibleLicenses(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Exclude documents with unknown or ML-incompatible licenses
            </label>
          </div>
        </div>

        {/* Date Filtering Controls */}
        <div className="card space-y-4 p-6">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Date Filtering & Folder Organization
          </h2>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              Controlling Date Field
            </label>
            <select
              value={dateField}
              onChange={(e) => setDateField(e.target.value)}
              className="input-field"
            >
              {DATE_FIELDS.map((df) => (
                <option key={df.value} value={df.value}>
                  {df.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-slate-500">
              ARH preserves exact year-only and month-only dates without inventing missing components or substituting download dates.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Start Date (YYYY or YYYY-MM-DD)
              </label>
              <input
                type="text"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                placeholder="e.g. 2015-01-01"
                className="input-field font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                End Date (YYYY or YYYY-MM-DD)
              </label>
              <input
                type="text"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                placeholder="e.g. 2020-12-31"
                className="input-field font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Published Before
              </label>
              <input
                type="text"
                value={publishedBefore}
                onChange={(e) => setPublishedBefore(e.target.value)}
                placeholder="e.g. 2021-01-01"
                className="input-field font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Uploaded / Deposited Before
              </label>
              <input
                type="text"
                value={uploadedBefore}
                onChange={(e) => setUploadedBefore(e.target.value)}
                placeholder="e.g. 2021-01-01"
                className="input-field font-mono"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              Specific Years (comma-separated)
            </label>
            <input
              type="text"
              value={yearsText}
              onChange={(e) => setYearsText(e.target.value)}
              placeholder="e.g. 2018, 2019, 2020"
              className="input-field font-mono"
            />
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300">
            <input
              type="checkbox"
              checked={excludeMissingDates}
              onChange={(e) => setExcludeMissingDates(e.target.checked)}
              className="rounded border-slate-300 text-brand-600"
            />
            Exclude records with missing or ambiguous dates
          </label>
        </div>
      </div>

      {/* Action Footer */}
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-3">
        <button
          type="button"
          disabled={saving || !url.trim()}
          onClick={() => handleRegister(false)}
          className="btn-secondary"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
          {saving ? 'Saving...' : 'Register Repository & Open Explorer'}
        </button>
        <button
          type="button"
          disabled={saving || !url.trim()}
          onClick={() => handleRegister(true)}
          className="btn-primary"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
          {saving ? 'Launching Harvest...' : 'Register & Start Harvesting Job'}
        </button>
      </div>
    </div>
  );
};
