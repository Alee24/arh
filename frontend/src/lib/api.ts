const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

const TOKEN_KEY = 'arh_access_token';
const TOKEN_REFRESHED_KEY = 'arh_token_refreshed_at';

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(TOKEN_REFRESHED_KEY, String(Date.now()));
  } else {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(TOKEN_REFRESHED_KEY);
  }
}

export function getLastRefreshTimestamp(): number {
  const raw = localStorage.getItem(TOKEN_REFRESHED_KEY);
  const parsed = raw ? Number(raw) : 0;
  return Number.isFinite(parsed) ? parsed : 0;
}

let inflightRefresh: Promise<{ access_token: string; user: any } | null> | null = null;

export async function refreshAuthSession(): Promise<{ access_token: string; user: any } | null> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = (async () => {
    try {
      const token = getToken();
      const headers: Record<string, string> = {};
      if (token) {
        headers['Authorization'] = `Bearer ${token}`;
      }
      const resp = await fetch(`${API_BASE}/api/auth/refresh`, {
        method: 'POST',
        credentials: 'include',
        headers,
      });
      if (!resp.ok) return null;
      const data = await resp.json();
      if (data?.access_token) {
        setToken(data.access_token);
        return data;
      }
      return null;
    } catch {
      return null;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

export async function apiRequest<T = any>(
  path: string,
  options: RequestInit = {},
  _retriedAfterRefresh = false
): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    ...(options.body && !(options.body instanceof FormData)
      ? { 'Content-Type': 'application/json' }
      : {}),
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: 'include',
    headers,
  });

  if (resp.status === 401) {
    const isAuthEndpoint =
      path.startsWith('/api/auth/login') ||
      path.startsWith('/api/auth/setup') ||
      path.startsWith('/api/auth/refresh');
    if (!isAuthEndpoint && !_retriedAfterRefresh) {
      const refreshed = await refreshAuthSession();
      if (refreshed?.access_token) {
        return apiRequest<T>(path, options, true);
      }
    }
    if (!isAuthEndpoint) {
      setToken(null);
      window.dispatchEvent(new Event('arh:unauthorized'));
    }
  }

  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const rawText = await resp.text();
      if (rawText) {
        try {
          const data = JSON.parse(rawText);
          if (typeof data.detail === 'string') {
            detail = data.detail;
          } else if (Array.isArray(data.detail)) {
            detail = data.detail
              .map((item: any) => {
                const loc = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
                const msg = item.msg || JSON.stringify(item);
                return loc ? `${loc}: ${msg}` : msg;
              })
              .join('; ');
          } else if (data.detail && typeof data.detail === 'object') {
            detail = JSON.stringify(data.detail);
          } else {
            detail = rawText;
          }
        } catch {
          detail = rawText.slice(0, 300);
        }
      }
    } catch {
      // Keep default HTTP status message
    }
    throw new Error(detail);
  }

  if (resp.status === 204) {
    return undefined as T;
  }

  return resp.json() as Promise<T>;
}

export async function apiDownloadBlob(
  path: string,
  filename: string,
  options: RequestInit = {}
): Promise<void> {
  const token = getToken();
  const headers: Record<string, string> = {
    ...(options.body ? { 'Content-Type': 'application/json' } : {}),
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: 'include',
    headers,
  });
  if (!resp.ok) {
    let detail = `Download failed (${resp.status})`;
    try {
      const raw = await resp.text();
      if (raw) {
        try {
          const parsed = JSON.parse(raw);
          if (typeof parsed.detail === 'string') detail = parsed.detail;
        } catch {
          detail = raw.slice(0, 200);
        }
      }
    } catch {
      // keep default
    }
    throw new Error(detail);
  }
  const cd = resp.headers.get('content-disposition') || '';
  const match = cd.match(/filename="?([^"]+)"?/i);
  const resolvedName = match?.[1] || filename;

  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = resolvedName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function triggerBrowserDownload(urlPath: string, filename?: string): void {
  const fullUrl = urlPath.startsWith('http') ? urlPath : `${API_BASE}${urlPath}`;
  const a = document.createElement('a');
  a.href = fullUrl;
  if (filename) {
    a.download = filename;
  }
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

export interface BulkDownloadTicketResponse {
  ticket: string;
  download_url: string;
  filename: string;
  file_count: number;
  total_bytes: number;
  estimated_zip_bytes: number;
}

export async function downloadDocumentsStream(
  payload: Record<string, any>
): Promise<BulkDownloadTicketResponse> {
  const ticketRes = await apiRequest<BulkDownloadTicketResponse>('/api/documents/download-ticket', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  triggerBrowserDownload(ticketRes.download_url, ticketRes.filename);
  return ticketRes;
}

export async function downloadSingleDocumentStream(docId: number): Promise<{
  download_url: string;
  preview_url: string;
  filename: string;
  size_bytes: number;
}> {
  const tok = await apiRequest<{
    download_url: string;
    preview_url: string;
    filename: string;
    size_bytes: number;
  }>(`/api/documents/${docId}/download-token`, { method: 'POST' });
  triggerBrowserDownload(tok.download_url, tok.filename);
  return tok;
}

export async function openSingleDocumentPreview(docId: number): Promise<void> {
  const tok = await apiRequest<{ preview_url: string }>(`/api/documents/${docId}/download-token`, {
    method: 'POST',
  });
  const fullUrl = tok.preview_url.startsWith('http') ? tok.preview_url : `${API_BASE}${tok.preview_url}`;
  window.open(fullUrl, '_blank', 'noopener,noreferrer');
}

export function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i += 1;
  }
  return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

export function formatDuration(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || seconds < 0) return 'Calculating';
  if (seconds === 0) return '0s';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}
