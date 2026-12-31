import React, { useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { apiRequest, getLastRefreshTimestamp, getToken, refreshAuthSession, setToken } from './lib/api';
import type { User } from './types';
import { Layout } from './components/Layout';
import { AuthPage } from './pages/AuthPage';
import { DashboardPage } from './pages/DashboardPage';
import { AddRepositoryPage } from './pages/AddRepositoryPage';
import { ExplorerPage } from './pages/ExplorerPage';
import { JobsPage } from './pages/JobsPage';
import { LibraryPage } from './pages/LibraryPage';
import { ExcerptReviewPage } from './pages/ExcerptReviewPage';
import { LocalProcessingPage } from './pages/LocalProcessingPage';
import { DatasetBuilderPage } from './pages/DatasetBuilderPage';
import { ThesisCampaignPage } from './pages/ThesisCampaignPage';
import { FeatureExtractorPage } from './pages/FeatureExtractorPage';
import { ThesisAnalyticsPage } from './pages/ThesisAnalyticsPage';
import { EthicsApprovalsPage } from './pages/EthicsApprovalsPage';
import { SettingsLogsPage } from './pages/SettingsLogsPage';

export const App: React.FC = () => {
  const [user, setUser] = useState<User | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    return localStorage.getItem('arh_theme') === 'dark';
  });

  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) {
      root.classList.add('dark');
      localStorage.setItem('arh_theme', 'dark');
    } else {
      root.classList.remove('dark');
      localStorage.setItem('arh_theme', 'light');
    }
  }, [darkMode]);

  useEffect(() => {
    const onUnauthorized = () => setUser(null);
    window.addEventListener('arh:unauthorized', onUnauthorized);

    // Attempt persistent session restoration via localStorage JWT OR HttpOnly cookie
    refreshAuthSession()
      .then((res) => {
        if (res?.user) {
          setUser(res.user);
          return;
        }
        if (getToken()) {
          return apiRequest<User>('/api/auth/me')
            .then(setUser)
            .catch(() => {
              setToken(null);
              setUser(null);
            });
        }
      })
      .finally(() => setCheckingAuth(false));

    // Silently roll the 90-day persistent session forward every 6 hours & when returning to tab
    const SIX_HOURS_MS = 6 * 60 * 60 * 1000;
    const interval = window.setInterval(() => {
      if (getToken()) {
        refreshAuthSession().catch(() => {});
      }
    }, SIX_HOURS_MS);

    const onVisibility = () => {
      if (document.visibilityState === 'visible' && getToken()) {
        if (Date.now() - getLastRefreshTimestamp() > SIX_HOURS_MS) {
          refreshAuthSession().catch(() => {});
        }
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      window.removeEventListener('arh:unauthorized', onUnauthorized);
      document.removeEventListener('visibilitychange', onVisibility);
      window.clearInterval(interval);
    };
  }, []);

  const handleLogout = () => {
    apiRequest('/api/auth/logout', { method: 'POST' }).catch(() => {});
    setToken(null);
    setUser(null);
  };

  if (checkingAuth) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500 dark:bg-slate-950">
        Initializing Academic Repository Harvester...
      </div>
    );
  }

  if (!user) {
    return <AuthPage onAuthenticated={setUser} />;
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route
          element={
            <Layout
              user={user}
              darkMode={darkMode}
              onToggleDarkMode={() => setDarkMode((d) => !d)}
              onLogout={handleLogout}
            />
          }
        >
          <Route index element={<DashboardPage />} />
          <Route path="/campaigns" element={<ThesisCampaignPage />} />
          <Route path="/features" element={<FeatureExtractorPage />} />
          <Route path="/analytics" element={<ThesisAnalyticsPage />} />
          <Route path="/ethics" element={<EthicsApprovalsPage />} />
          <Route path="/repositories/add" element={<AddRepositoryPage />} />
          <Route path="/local" element={<LocalProcessingPage />} />
          <Route path="/explorer" element={<ExplorerPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/excerpts" element={<ExcerptReviewPage />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/datasets" element={<DatasetBuilderPage />} />
          <Route path="/settings" element={<SettingsLogsPage currentUser={user} />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
};

export default App;
