import React, { useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import {
  Activity,
  BarChart3,
  BookOpen,
  Database,
  FileCheck2,
  FlaskConical,
  FolderTree,
  FolderUp,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  PlusCircle,
  Scale,
  Settings,
  ShieldCheck,
  Sun,
  Target,
  X,
} from 'lucide-react';
import type { User } from '../types';

interface LayoutProps {
  user: User;
  darkMode: boolean;
  onToggleDarkMode: () => void;
  onLogout: () => void;
}

const NAV_ITEMS = [
  { to: '/', label: 'Research Dashboard', icon: LayoutDashboard, end: true },
  { to: '/campaigns', label: 'Thesis Campaigns', icon: Target },
  { to: '/features', label: 'Thesis Feature Extractor', icon: FlaskConical },
  { to: '/analytics', label: 'Chapter 4 & 5 Analytics', icon: BarChart3 },
  { to: '/ethics', label: 'Ethics & Approvals', icon: Scale },
  { to: '/repositories/add', label: 'Add & Configure', icon: PlusCircle },
  { to: '/local', label: 'Local Processing', icon: FolderUp },
  { to: '/explorer', label: 'Repository Explorer', icon: FolderTree },
  { to: '/jobs', label: 'Extraction Jobs', icon: Activity },
  { to: '/excerpts', label: 'Excerpts & Features', icon: FileCheck2 },
  { to: '/library', label: 'Document Library', icon: BookOpen },
  { to: '/datasets', label: 'Dataset Builder', icon: Database },
  { to: '/settings', label: 'Settings & Logs', icon: Settings },
];

export const Layout: React.FC<LayoutProps> = ({ user, darkMode, onToggleDarkMode, onLogout }) => {
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const navContent = (
    <div className="flex h-full flex-col">
      <div className="flex h-16 items-center gap-3 border-b border-slate-200 px-5 dark:border-slate-800">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand-600 text-white shadow-sm">
          <ShieldCheck className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <div className="truncate text-sm font-bold tracking-tight text-slate-900 dark:text-white">
            ARH Workbench
          </div>
          <div className="truncate text-[11px] font-medium text-slate-500 dark:text-slate-400">
            Academic Corpus Harvester
          </div>
        </div>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={() => setSidebarOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition ${
                isActive
                  ? 'bg-brand-50 text-brand-700 dark:bg-brand-900/30 dark:text-brand-200'
                  : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100'
              }`
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-slate-200 p-4 dark:border-slate-800">
        <div className="rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-950">
          <div className="font-semibold text-slate-800 dark:text-slate-200">{user.full_name}</div>
          <div className="truncate text-slate-500 dark:text-slate-400">{user.email}</div>
          <div className="mt-1.5 inline-flex rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-700 dark:bg-slate-800 dark:text-slate-300">
            {user.role}
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-slate-50 dark:bg-slate-950">
      {/* Desktop Sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 lg:block">
        {navContent}
      </aside>

      {/* Mobile Sidebar Overlay */}
      {sidebarOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-950/60" onClick={() => setSidebarOpen(false)} />
          <aside className="relative z-10 w-64 bg-white dark:bg-slate-900">
            <button
              type="button"
              onClick={() => setSidebarOpen(false)}
              className="absolute right-3 top-4 rounded-md p-1 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Close navigation"
            >
              <X className="h-5 w-5" />
            </button>
            {navContent}
          </aside>
        </div>
      )}

      {/* Main Content Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-slate-200 bg-white/90 px-4 backdrop-blur dark:border-slate-800 dark:bg-slate-900/90 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800 lg:hidden"
              aria-label="Open navigation"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="text-sm font-medium text-slate-500 dark:text-slate-400">
              Responsible Academic Harvesting & Reproducible Dataset Preparation
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onToggleDarkMode}
              className="btn-secondary px-2.5 py-2"
              title={darkMode ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              <span className="hidden sm:inline">{darkMode ? 'Light' : 'Dark'}</span>
            </button>
            <button type="button" onClick={onLogout} className="btn-secondary px-3 py-2">
              <LogOut className="h-4 w-4" />
              <span className="hidden sm:inline">Sign Out</span>
            </button>
          </div>
        </header>

        <main className="flex-1 p-4 lg:p-8">
          <div className="mx-auto max-w-7xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
};
