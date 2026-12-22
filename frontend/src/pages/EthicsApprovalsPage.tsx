import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  Building2,
  CheckCircle2,
  Download,
  FileText,
  FolderArchive,
  Loader2,
  Plus,
  Save,
  Scale,
  ShieldCheck,
  UserCheck,
} from 'lucide-react';
import { apiRequest, triggerBrowserDownload } from '../lib/api';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

interface ResearcherProfile {
  researcher_name: string;
  student_reg_no: string;
  national_id_no: string;
  email: string;
  phone: string;
  postal_address: string;
  institution: string;
  school_department: string;
  degree_programme: string;
  supervisor_1: string;
  supervisor_2: string;
  thesis_title: string;
  study_period: string;
  corpus_cutoff_note: string;
}

interface CoreTemplate {
  key: string;
  title: string;
  authority: string;
  category: string;
  filename: string;
  description: string;
}

interface UniversityEntry {
  university_name: string;
  slug: string;
  repository_url: string;
  doc_count: number;
  downloaded_count: number;
  country: string;
}

export const EthicsApprovalsPage: React.FC = () => {
  const [profile, setProfile] = useState<ResearcherProfile | null>(null);
  const [coreTemplates, setCoreTemplates] = useState<CoreTemplate[]>([]);
  const [universities, setUniversities] = useState<UniversityEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [profileExpanded, setProfileExpanded] = useState(true);

  // Custom university quick generator
  const [customUniName, setCustomUniName] = useState('');
  const [customRepoUrl, setCustomRepoUrl] = useState('');

  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadTemplates = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiRequest<any>('/api/ethics/templates');
      setProfile(res.profile || null);
      setCoreTemplates(res.core_templates || []);
      setUniversities(res.universities || []);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadTemplates();
  }, []);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!profile) return;
    setSavingProfile(true);
    setError(null);
    setStatusBanner(null);
    try {
      const saved = await apiRequest<ResearcherProfile>('/api/ethics/profile', {
        method: 'PUT',
        body: JSON.stringify(profile),
      });
      setProfile(saved);
      setStatusBanner(
        'Saved researcher profile. Every Word (.docx) ethics application, NACOSTI pack, university letter, and generated Chapter 4 & 5 manuscript will now automatically populate with your exact details.'
      );
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingProfile(false);
    }
  };

  const handleDownloadTemplate = async (
    docKey: string,
    label: string,
    extra?: { university_name?: string; repository_url?: string; doc_count?: number }
  ) => {
    const busyKey = extra?.university_name ? `${docKey}:${extra.university_name}` : docKey;
    setDownloadingKey(busyKey);
    setError(null);
    try {
      const link = await apiRequest<{ download_url: string }>('/api/ethics/download-link', {
        method: 'POST',
        body: JSON.stringify({
          doc_key: docKey,
          university_name: extra?.university_name,
          repository_url: extra?.repository_url,
          doc_count: extra?.doc_count || 0,
        }),
      });
      triggerBrowserDownload(`${API_BASE}${link.download_url}`);
      setStatusBanner(`Generated and downloading ready-to-sign document: ${label}`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setDownloadingKey(null);
    }
  };

  const handleCustomUniversityDownload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!customUniName.trim()) return;
    await handleDownloadTemplate('university_letter', `${customUniName.trim()} Permission Letter (.docx)`, {
      university_name: customUniName.trim(),
      repository_url: customRepoUrl.trim() || 'Institutional Digital Repository',
      doc_count: 0,
    });
  };

  const updateField = (k: keyof ResearcherProfile, val: string) => {
    setProfile((prev) => (prev ? { ...prev, [k]: val } : prev));
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Ethics, NACOSTI &amp; Institutional Approvals
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600 dark:text-slate-400">
            Print-ready, formally formatted Microsoft Word (.docx) application templates for NACOSTI, Riara University
            ISERC/IERC, Kenya Data Protection Act (2019) compliance, and customized permission letters for every university
            repository harvested in your corpus. Enter your details once, save, download, print, and sign.
          </p>
        </div>
        <button
          type="button"
          disabled={downloadingKey === 'all_zip' || loading}
          onClick={() => handleDownloadTemplate('all_zip', 'Complete Ethics, NACOSTI & University Approvals ZIP')}
          className="btn-primary bg-emerald-600 hover:bg-emerald-700"
        >
          {downloadingKey === 'all_zip' ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <FolderArchive className="h-4 w-4" />
          )}
          Download All Templates &amp; Letters (ZIP)
        </button>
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
          Loading ethics templates and registered university repositories...
        </div>
      ) : (
        <>
          {/* Researcher Profile Auto-Fill Form */}
          {profile && (
            <div className="card overflow-hidden">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
                <div className="flex items-center gap-2">
                  <UserCheck className="h-4 w-4 text-brand-600" />
                  <div>
                    <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Researcher &amp; Thesis Profile (Auto-Fills All Word Templates)
                    </h2>
                    <p className="text-xs text-slate-500">
                      Fill your personal &amp; supervisor details once and click Save Profile before downloading.
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setProfileExpanded((v) => !v)}
                  className="btn-secondary px-3 py-1 text-xs"
                >
                  {profileExpanded ? 'Collapse Form' : 'Edit Profile'}
                </button>
              </div>

              {profileExpanded && (
                <form onSubmit={handleSaveProfile} className="p-5 space-y-4">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Researcher Full Name
                      </label>
                      <input
                        type="text"
                        value={profile.researcher_name}
                        onChange={(e) => updateField('researcher_name', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Student Registration Number
                      </label>
                      <input
                        type="text"
                        value={profile.student_reg_no}
                        onChange={(e) => updateField('student_reg_no', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        National ID / Passport No.
                      </label>
                      <input
                        type="text"
                        value={profile.national_id_no}
                        onChange={(e) => updateField('national_id_no', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Institutional Email
                      </label>
                      <input
                        type="text"
                        value={profile.email}
                        onChange={(e) => updateField('email', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Telephone Number
                      </label>
                      <input
                        type="text"
                        value={profile.phone}
                        onChange={(e) => updateField('phone', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Proposed Study Period
                      </label>
                      <input
                        type="text"
                        value={profile.study_period}
                        onChange={(e) => updateField('study_period', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Home University
                      </label>
                      <input
                        type="text"
                        value={profile.institution}
                        onChange={(e) => updateField('institution', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        School / Department
                      </label>
                      <input
                        type="text"
                        value={profile.school_department}
                        onChange={(e) => updateField('school_department', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Degree Programme
                      </label>
                      <input
                        type="text"
                        value={profile.degree_programme}
                        onChange={(e) => updateField('degree_programme', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Primary Supervisor
                      </label>
                      <input
                        type="text"
                        value={profile.supervisor_1}
                        onChange={(e) => updateField('supervisor_1', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Second Supervisor (Optional)
                      </label>
                      <input
                        type="text"
                        value={profile.supervisor_2}
                        onChange={(e) => updateField('supervisor_2', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Postal Address
                      </label>
                      <input
                        type="text"
                        value={profile.postal_address}
                        onChange={(e) => updateField('postal_address', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                    <div className="sm:col-span-2 lg:col-span-3">
                      <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Official Thesis Title
                      </label>
                      <input
                        type="text"
                        value={profile.thesis_title}
                        onChange={(e) => updateField('thesis_title', e.target.value)}
                        className="input-field text-xs"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end">
                    <button type="submit" disabled={savingProfile} className="btn-primary text-xs">
                      {savingProfile ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                      Save Researcher Profile
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {/* Section 1: National & Institutional Regulatory Applications */}
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <Scale className="h-5 w-5 text-brand-600" />
              <h2 className="text-base font-bold text-slate-900 dark:text-white">
                1. National &amp; Institutional Ethics / Regulatory Templates ({coreTemplates.length})
              </h2>
            </div>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {coreTemplates.map((tmpl) => {
                const isBusy = downloadingKey === tmpl.key;
                return (
                  <div key={tmpl.key} className="card flex flex-col justify-between p-5 space-y-4">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="rounded bg-brand-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-brand-700 dark:bg-brand-950/60 dark:text-brand-300">
                          {tmpl.category}
                        </span>
                        <FileText className="h-4 w-4 text-slate-400" />
                      </div>
                      <h3 className="text-sm font-bold text-slate-900 dark:text-white">{tmpl.title}</h3>
                      <div className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                        Addressed to: {tmpl.authority}
                      </div>
                      <p className="text-xs leading-relaxed text-slate-600 dark:text-slate-300">{tmpl.description}</p>
                    </div>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleDownloadTemplate(tmpl.key, tmpl.title)}
                      className="btn-primary w-full justify-center text-xs"
                    >
                      {isBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                      Download Ready-to-Sign Word (.docx)
                    </button>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Section 2: Per-University Repository Permission Letters */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Building2 className="h-5 w-5 text-emerald-600" />
                <div>
                  <h2 className="text-base font-bold text-slate-900 dark:text-white">
                    2. Per-University Repository Permission &amp; Notification Letters ({universities.length})
                  </h2>
                  <p className="text-xs text-slate-500">
                    Automatically generated for every university repository registered or harvested in ARH, addressed to each University Librarian / Director of Postgraduate Studies.
                  </p>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {universities.map((u) => {
                const busyKey = `university_letter:${u.university_name}`;
                const isBusy = downloadingKey === busyKey;
                return (
                  <div key={u.university_name} className="card flex flex-col justify-between p-4 space-y-3">
                    <div className="space-y-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="text-sm font-bold text-slate-900 dark:text-white">{u.university_name}</h3>
                        <span className="shrink-0 rounded bg-emerald-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                          {u.downloaded_count > 0 ? `${u.downloaded_count} docs` : `${u.doc_count} indexed`}
                        </span>
                      </div>
                      <div className="truncate font-mono text-[11px] text-slate-500" title={u.repository_url}>
                        {u.repository_url}
                      </div>
                      <p className="text-xs text-slate-600 dark:text-slate-300">
                        Formal permission &amp; courtesy notification letter citing this repository&apos;s pre-2021 open-access corpus, Kenya DPA (2019) PII redaction safeguards, and official institutional stamp endorsement block.
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() =>
                        handleDownloadTemplate('university_letter', `${u.university_name} Permission Letter`, {
                          university_name: u.university_name,
                          repository_url: u.repository_url,
                          doc_count: u.downloaded_count || u.doc_count,
                        })
                      }
                      className="btn-secondary w-full justify-center text-xs"
                    >
                      {isBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                      Download Letter (.docx)
                    </button>
                  </div>
                );
              })}
            </div>

            {/* Custom Additional University Generator */}
            <form onSubmit={handleCustomUniversityDownload} className="card p-4">
              <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-800 dark:text-slate-200">
                <ShieldCheck className="h-4 w-4 text-brand-600" />
                Need a Permission Letter for Another University?
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <input
                  type="text"
                  placeholder="University Name (e.g., Technical University of Kenya)"
                  value={customUniName}
                  onChange={(e) => setCustomUniName(e.target.value)}
                  className="input-field text-xs"
                  required
                />
                <input
                  type="text"
                  placeholder="Repository URL (e.g., http://repository.tukenya.ac.ke)"
                  value={customRepoUrl}
                  onChange={(e) => setCustomRepoUrl(e.target.value)}
                  className="input-field text-xs"
                />
                <button
                  type="submit"
                  disabled={!customUniName.trim() || Boolean(downloadingKey)}
                  className="btn-primary justify-center text-xs"
                >
                  <Plus className="h-4 w-4" />
                  Generate &amp; Download Letter (.docx)
                </button>
              </div>
            </form>
          </div>
        </>
      )}
    </div>
  );
};
