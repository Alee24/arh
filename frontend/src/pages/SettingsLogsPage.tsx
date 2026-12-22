import React, { useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw, Save, Shield, Trash2, UserPlus } from 'lucide-react';
import { apiRequest, formatBytes } from '../lib/api';
import type { User } from '../types';

export const SettingsLogsPage: React.FC<{ currentUser: User }> = ({ currentUser }) => {
  const [settingsData, setSettingsData] = useState<any | null>(null);
  const [adapters, setAdapters] = useState<any[]>([]);
  const [appLogs, setAppLogs] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [logLevel, setLogLevel] = useState('');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Editable network/storage fields
  const [defaultConcurrency, setDefaultConcurrency] = useState(2);
  const [defaultRps, setDefaultRps] = useState(0.5);
  const [maxFileSizeMb, setMaxFileSizeMb] = useState(250);
  const [respectRobots, setRespectRobots] = useState(true);
  const [enableOcr, setEnableOcr] = useState(false);

  // New user form (admin only)
  const [newEmail, setNewEmail] = useState('');
  const [newName, setNewName] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newRole, setNewRole] = useState<'researcher' | 'viewer' | 'admin'>('researcher');

  // Danger Zone: Wipe All Data & Start Afresh (admin only)
  const [wipeConfirmText, setWipeConfirmText] = useState('');
  const [wipeRepos, setWipeRepos] = useState(false);
  const [wipeDiskFiles, setWipeDiskFiles] = useState(true);
  const [keepHfCache, setKeepHfCache] = useState(true);
  const [wiping, setWiping] = useState(false);

  const loadAll = async () => {
    setError(null);
    try {
      const [sRes, lRes, aRes] = await Promise.all([
        apiRequest<any>('/api/settings'),
        apiRequest<any>(`/api/settings/logs?limit=150${logLevel ? `&level=${logLevel}` : ''}`),
        apiRequest<any[]>('/api/settings/audit-logs?limit=100').catch(() => []),
      ]);
      setSettingsData(sRes.settings);
      setAdapters(sRes.adapters || []);
      setAppLogs(lRes.entries || []);
      setAuditLogs(aRes || []);

      if (sRes.settings?.network) {
        setDefaultConcurrency(sRes.settings.network.default_concurrency ?? 2);
        setDefaultRps(sRes.settings.network.default_rate_limit_rps ?? 0.5);
        setRespectRobots(Boolean(sRes.settings.network.respect_robots_txt ?? true));
      }
      if (sRes.settings?.storage) {
        setMaxFileSizeMb(sRes.settings.storage.max_file_size_mb ?? 250);
      }
      if (sRes.settings?.processing) {
        setEnableOcr(Boolean(sRes.settings.processing.enable_ocr ?? false));
      }

      if (currentUser.role === 'admin') {
        apiRequest<User[]>('/api/auth/users').then(setUsers).catch(() => {});
      }
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadAll();
  }, [logLevel]);

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMessage(null);
    setError(null);
    try {
      await apiRequest('/api/settings', {
        method: 'PUT',
        body: JSON.stringify({
          settings: {
            network: {
              default_concurrency: defaultConcurrency,
              default_rate_limit_rps: defaultRps,
              respect_robots_txt: respectRobots,
            },
            storage: {
              max_file_size_mb: maxFileSizeMb,
            },
            processing: {
              enable_ocr: enableOcr,
            },
          },
        }),
      });
      setMessage('Configuration saved successfully.');
      await loadAll();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      await apiRequest('/api/auth/users', {
        method: 'POST',
        body: JSON.stringify({
          email: newEmail,
          full_name: newName,
          password: newPassword,
          role: newRole,
        }),
      });
      setNewEmail('');
      setNewName('');
      setNewPassword('');
      setMessage('User account created.');
      await loadAll();
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleWipeAllData = async (e: React.FormEvent) => {
    e.preventDefault();
    if (wipeConfirmText.trim().toUpperCase() !== 'WIPE ALL DATA') {
      setError('Type "WIPE ALL DATA" exactly to confirm clearing the system.');
      return;
    }
    const ok = window.confirm(
      `This will permanently delete ALL harvested documents, submissions, excerpts, campaigns, dataset builds, and analytics runs${
        wipeRepos ? ' AND all registered university repositories' : ' (while keeping your registered repositories and settings)'
      }. Proceed?`
    );
    if (!ok) return;

    setWiping(true);
    setError(null);
    setMessage(null);
    try {
      const res = await apiRequest<any>('/api/settings/wipe-all-data', {
        method: 'POST',
        body: JSON.stringify({
          confirmation: wipeConfirmText.trim(),
          delete_repositories: wipeRepos,
          delete_disk_files: wipeDiskFiles,
          keep_hf_model_cache: keepHfCache,
        }),
      });
      setWipeConfirmText('');
      setMessage(
        `System wiped cleanly: ${res.total_rows_deleted.toLocaleString()} database record(s) removed and ${formatBytes(res.freed_bytes)} freed on disk. You can now start afresh with your existing settings${
          res.repositories_preserved ? ' and registered repositories' : ''
        }.`
      );
      await loadAll();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setWiping(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Settings & Logs
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Configure storage, rate limits, repository adapters, backups, user access, and inspect application and audit logs.
          </p>
        </div>
        <button type="button" onClick={loadAll} className="btn-secondary">
          <RefreshCw className="h-4 w-4" />
          Refresh
        </button>
      </div>

      {message && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-300">
          {message}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Runtime Configuration */}
        <form onSubmit={handleSaveSettings} className="card p-6 space-y-4">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500">
            Storage, Network & Rate Limit Defaults
          </h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 text-xs">
            <div>
              <label className="mb-1 block font-medium">Default Concurrency</label>
              <input type="number" min={1} max={16} value={defaultConcurrency} onChange={(e) => setDefaultConcurrency(Number(e.target.value))} className="input-field" />
            </div>
            <div>
              <label className="mb-1 block font-medium">Default Rate Limit (req/sec)</label>
              <input type="number" step="0.1" min={0.1} max={10} value={defaultRps} onChange={(e) => setDefaultRps(Number(e.target.value))} className="input-field" />
            </div>
            <div>
              <label className="mb-1 block font-medium">Maximum File Size (MB)</label>
              <input type="number" min={5} max={2000} value={maxFileSizeMb} onChange={(e) => setMaxFileSizeMb(Number(e.target.value))} className="input-field" />
            </div>
            <div>
              <label className="mb-1 block font-medium">Storage Root</label>
              <input type="text" disabled value={settingsData?.storage?.data_dir || 'datasets/'} className="input-field font-mono opacity-75" />
            </div>
          </div>
          <div className="space-y-2 text-xs">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={respectRobots} onChange={(e) => setRespectRobots(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Enforce robots.txt compliance globally by default
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={enableOcr} onChange={(e) => setEnableOcr(e.target.checked)} className="rounded border-slate-300 text-brand-600" />
              Enable Tesseract OCR fallback by default during dataset builds
            </label>
          </div>
          {currentUser.role === 'admin' && (
            <button type="submit" disabled={saving} className="btn-primary text-xs">
              <Save className="h-3.5 w-3.5" />
              {saving ? 'Saving...' : 'Save Settings'}
            </button>
          )}
        </form>

        {/* Supported Repository Adapters & Backups */}
        <div className="card p-6 space-y-4">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500">
            Repository Adapters & Backup Procedures
          </h2>
          <div className="space-y-2 text-xs">
            {adapters.map((ad) => (
              <div key={ad.platform_type} className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 dark:bg-slate-950">
                <div>
                  <span className="font-semibold text-slate-900 dark:text-white">{ad.name}</span>
                  <div className="text-[11px] text-slate-500">{ad.strategy}</div>
                </div>
                <span className="rounded bg-emerald-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                  ACTIVE
                </span>
              </div>
            ))}
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950">
            <div className="font-semibold">Backup & Restore Scripts</div>
            <div className="mt-1 font-mono text-[11px] text-slate-600 dark:text-slate-400">
              Backup: ./scripts/backup.sh ./backups<br />
              Restore: ./scripts/restore.sh ./backups/&lt;timestamp&gt;
            </div>
          </div>
        </div>
      </div>

      {/* Admin User Management */}
      {currentUser.role === 'admin' && (
        <div className="card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <Shield className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500">
              User Access Management (RBAC)
            </h2>
          </div>
          <form onSubmit={handleCreateUser} className="grid grid-cols-1 gap-3 sm:grid-cols-5">
            <input type="text" required placeholder="Full Name" value={newName} onChange={(e) => setNewName(e.target.value)} className="input-field" />
            <input type="email" required placeholder="Email" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} className="input-field" />
            <input type="password" required minLength={8} placeholder="Password (8+ chars)" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} className="input-field" />
            <select value={newRole} onChange={(e) => setNewRole(e.target.value as any)} className="input-field">
              <option value="researcher">Researcher</option>
              <option value="viewer">Viewer</option>
              <option value="admin">Admin</option>
            </select>
            <button type="submit" className="btn-primary text-xs">
              <UserPlus className="h-3.5 w-3.5" />
              Add User
            </button>
          </form>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead>
                <tr className="text-left text-slate-500">
                  <th className="py-2 pr-4">Name</th>
                  <th className="py-2 pr-4">Email</th>
                  <th className="py-2 pr-4">Role</th>
                  <th className="py-2">Last Login</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className="py-2 pr-4 font-medium">{u.full_name}</td>
                    <td className="py-2 pr-4 font-mono">{u.email}</td>
                    <td className="py-2 pr-4 uppercase">{u.role}</td>
                    <td className="py-2 font-mono text-slate-500">{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : 'Never'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Danger Zone: Wipe All Harvested Data & Start Afresh (Admin Only) */}
      {currentUser.role === 'admin' && (
        <form onSubmit={handleWipeAllData} className="card border-red-200 bg-red-50/30 p-6 dark:border-red-900/70 dark:bg-red-950/20 space-y-4">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-red-600 dark:text-red-400" />
            <div>
              <h2 className="text-sm font-semibold uppercase tracking-wider text-red-800 dark:text-red-300">
                Danger Zone — Wipe All Data &amp; Start Afresh
              </h2>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                Permanently clears all harvested documents, submissions, extracted excerpts, thesis campaigns, dataset builds, Chapter 4 analytics runs, and downloaded files on disk so you can start a completely clean corpus collection with your existing configuration. Your user account and app settings are always preserved.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap gap-5 text-xs text-slate-700 dark:text-slate-300">
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={wipeDiskFiles}
                onChange={(e) => setWipeDiskFiles(e.target.checked)}
                className="rounded border-red-300 text-red-600"
              />
              Delete all downloaded PDFs, View A texts &amp; export archives on disk
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={keepHfCache}
                onChange={(e) => setKeepHfCache(e.target.checked)}
                className="rounded border-slate-300 text-brand-600"
              />
              Keep downloaded HuggingFace AI model cache (~3 GB, avoids re-downloading models)
            </label>
            <label className="inline-flex items-center gap-2 font-medium text-red-700 dark:text-red-300">
              <input
                type="checkbox"
                checked={wipeRepos}
                onChange={(e) => setWipeRepos(e.target.checked)}
                className="rounded border-red-300 text-red-600"
              />
              Also remove all registered university repositories &amp; community trees
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <input
              type="text"
              value={wipeConfirmText}
              onChange={(e) => setWipeConfirmText(e.target.value)}
              placeholder='Type "WIPE ALL DATA" to enable button'
              className="input-field max-w-xs border-red-300 font-mono text-xs dark:border-red-900"
            />
            <button
              type="submit"
              disabled={wiping || wipeConfirmText.trim().toUpperCase() !== 'WIPE ALL DATA'}
              className="inline-flex items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-xs font-semibold text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {wiping ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
              {wiping ? 'Wiping System Data...' : 'Wipe All Data & Start Afresh'}
            </button>
          </div>
        </form>
      )}

      {/* Application & Audit Logs */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="card overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
            <h2 className="text-sm font-semibold">Application Logs</h2>
            <select
              value={logLevel}
              onChange={(e) => setLogLevel(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="">All Levels</option>
              <option value="INFO">INFO</option>
              <option value="WARNING">WARNING</option>
              <option value="ERROR">ERROR</option>
            </select>
          </div>
          <div className="max-h-96 overflow-y-auto bg-slate-950 p-4 font-mono text-[11px] text-slate-200">
            {appLogs.length === 0 ? (
              <div className="text-slate-500">No log entries recorded yet.</div>
            ) : (
              appLogs.map((entry, idx) => (
                <div key={idx} className="border-b border-slate-800/80 py-1.5">
                  <span className="text-slate-500">{entry.timestamp}</span>{' '}
                  <span
                    className={
                      entry.level === 'ERROR'
                        ? 'text-red-400'
                        : entry.level === 'WARNING'
                        ? 'text-amber-400'
                        : 'text-emerald-400'
                    }
                  >
                    [{entry.level}]
                  </span>{' '}
                  <span className="text-slate-400">{entry.logger}:</span> {entry.message}
                </div>
              ))
            )}
          </div>
        </div>

        <div className="card overflow-hidden">
          <div className="border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
            <h2 className="text-sm font-semibold">Security & Audit Trail</h2>
          </div>
          <div className="max-h-96 overflow-y-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead className="bg-slate-50 text-left dark:bg-slate-950">
                <tr>
                  <th className="px-4 py-2">Time</th>
                  <th className="px-3 py-2">Action</th>
                  <th className="px-3 py-2">Resource</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {auditLogs.length === 0 ? (
                  <tr>
                    <td colSpan={3} className="px-4 py-8 text-center text-slate-400">
                      No audit events logged yet.
                    </td>
                  </tr>
                ) : (
                  auditLogs.map((a) => (
                    <tr key={a.id}>
                      <td className="whitespace-nowrap px-4 py-2 font-mono text-[10px] text-slate-500">
                        {new Date(a.created_at).toLocaleString()}
                      </td>
                      <td className="px-3 py-2 font-mono font-medium">{a.action}</td>
                      <td className="px-3 py-2 text-slate-500">
                        {a.resource_type}
                        {a.resource_id ? ` #${a.resource_id}` : ''}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
