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
  const [concurrency, setConcurrency] = useState(2);
  const [rateLimitRps, setRateLimitRps] = useState(0.5);
  const [respectRobots, setRespectRobots] = useState(true);
  const [includeSupplementary, setIncludeSupplementary] = useState(false);
  const [excludeIncompatibleLicenses, setExcludeIncompatibleLicenses] = useState(false);
  const [allowedFormats, setAllowedFormats] = useState<string[]>(['pdf']);
  const [scheduleCron, setScheduleCron] = useState('');
  const [maxItems, setMaxItems] = useState<string>('50');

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

        await apiRequest('/api/jobs', {
          method: 'POST',
          body: JSON.stringify({
            repository_id: repo.id,
            job_type: 'harvest',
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
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Download Concurrency (1–16)
              </label>
              <input
                type="number"
                min={1}
                max={16}
                value={concurrency}
                onChange={(e) => setConcurrency(Number(e.target.value))}
                className="input-field"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Request Rate Limit (req/sec)
              </label>
              <input
                type="number"
                step="0.1"
                min={0.1}
                max={20}
                value={rateLimitRps}
                onChange={(e) => setRateLimitRps(Number(e.target.value))}
                className="input-field"
              />
            </div>
            <div className="sm:col-span-2">
              <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                Max Submissions per Harvest Batch (leave blank for entire scope)
              </label>
              <input
                type="number"
                min={1}
                max={100000}
                value={maxItems}
                onChange={(e) => setMaxItems(e.target.value)}
                placeholder="e.g. 50 for quick batch, or blank for unlimited"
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
