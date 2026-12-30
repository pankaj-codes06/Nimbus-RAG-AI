/**
 * Centralized API service for the Nimbus FastAPI RAG backend.
 *
 * Uses Vite's `/api` proxy by default -> http://127.0.0.1:8000 (no CORS changes needed).
 * Set VITE_USE_PROXY=false in production builds behind a CORS-enabled deployment.
 */

const useProxy = import.meta.env.VITE_USE_PROXY !== 'false';
const configuredBase = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(
  /\/+$/,
  ''
);

export const API_BASE_URL = useProxy ? '/api' : configuredBase;
export const DISPLAY_API_URL = configuredBase;

let unauthorizedHandler = null;

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

export class ApiError extends Error {
  constructor(
    message,
    { status = 0, isNetworkError = false, isTimeout = false, detail = null } = {}
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.isNetworkError = isNetworkError;
    this.isTimeout = isTimeout;
    this.detail = detail;
  }
}

async function request(path, options = {}) {
  const { method = 'GET', body, signal, timeoutMs = 20000, skipAuthHook = false } = options;
  const headers = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  const controller = new AbortController();
  let timedOut = false;

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const onExternalAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timer);
      throw new DOMException('Request aborted', 'AbortError');
    }
    signal.addEventListener('abort', onExternalAbort, { once: true });
  }

  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      credentials: 'include',
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    if (err.name === 'AbortError' && !timedOut) {
      throw err;
    }
    if (timedOut) {
      throw new ApiError(`Request to ${path} timed out after ${Math.round(timeoutMs / 1000)}s.`, {
        isTimeout: true,
      });
    }
    throw new ApiError(
      `Unable to reach the Nimbus backend at ${DISPLAY_API_URL}. Verify FastAPI is running.`,
      { isNetworkError: true }
    );
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onExternalAbort);
  }

  let data = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  } else {
    const text = await response.text();
    data = text ? { detail: text } : null;
  }

  if (!response.ok) {
    const detail = data?.detail || data?.message || response.statusText || 'Request failed';
    if (
      response.status === 401 &&
      !skipAuthHook &&
      !path.startsWith('/auth/login') &&
      !path.startsWith('/auth/register') &&
      !path.startsWith('/drive/folders') &&
      typeof unauthorizedHandler === 'function'
    ) {
      unauthorizedHandler(String(detail));
    }
    throw new ApiError(String(detail), {
      status: response.status,
      detail: data,
    });
  }

  return data;
}

/** GET /auth/me */
export function getCurrentUser(signal) {
  return request('/auth/me', { signal, timeoutMs: 10000, skipAuthHook: true });
}

/** POST /auth/login */
export function loginUser({ email, password }) {
  return request('/auth/login', {
    method: 'POST',
    body: { email, password },
    timeoutMs: 15000,
    skipAuthHook: true,
  });
}

/** POST /auth/register */
export function registerUser({ email, password, display_name = '' }) {
  return request('/auth/register', {
    method: 'POST',
    body: { email, password, display_name },
    timeoutMs: 15000,
    skipAuthHook: true,
  });
}

/** POST /auth/logout */
export function logoutUser() {
  return request('/auth/logout', {
    method: 'POST',
    timeoutMs: 10000,
    skipAuthHook: true,
  });
}

/** GET /health */
export function getHealth(signal) {
  return request('/health', { signal, timeoutMs: 10000 });
}

/** GET /sync-status */
export function getSyncStatus(signal) {
  return request('/sync-status', { signal, timeoutMs: 10000 });
}

/** GET /auth/google/url — returns Google OAuth 2.0 consent URL */
export function getGoogleAuthUrl(signal) {
  return request('/auth/google/url', { signal, timeoutMs: 15000 });
}

/** GET /drive/status — returns safe Drive connection status (no secrets/tokens) */
export function getDriveStatus({ verify = true, signal } = {}) {
  const qs = verify ? '?verify=true' : '?verify=false';
  return request(`/drive/status${qs}`, { signal, timeoutMs: 15000 });
}

/** POST /drive/disconnect — deletes saved OAuth token without removing indexed documents */
export function disconnectDrive() {
  return request('/drive/disconnect', {
    method: 'POST',
    timeoutMs: 15000,
  });
}

/** GET /drive/folders — lists accessible Google Drive folders */
export function getDriveFolders({ parentId = null, signal } = {}) {
  const qs = parentId ? `?parent_id=${encodeURIComponent(parentId)}` : '';
  return request(`/drive/folders${qs}`, { signal, timeoutMs: 20000 });
}

/** POST /sync-drive — SyncRequest: { force_full?, run_in_background?, folder_ids?, file_ids?, source? } */
export function syncDrive({
  force_full = false,
  run_in_background = false,
  folder_ids = null,
  file_ids = null,
  source = 'auto',
} = {}) {
  const body = { force_full, run_in_background, source };
  if (Array.isArray(folder_ids) && folder_ids.length > 0) body.folder_ids = folder_ids;
  if (Array.isArray(file_ids) && file_ids.length > 0) body.file_ids = file_ids;

  return request('/sync-drive', {
    method: 'POST',
    body,
    timeoutMs: run_in_background ? 20000 : 120000,
  });
}

/** GET /documents?include_trashed=... */
export function getDocuments({ includeTrashed = false, signal } = {}) {
  const qs = includeTrashed ? '?include_trashed=true' : '';
  return request(`/documents${qs}`, { signal, timeoutMs: 15000 });
}

/** DELETE /documents/{doc_id} */
export function deleteDocument(docId) {
  return request(`/documents/${encodeURIComponent(docId)}`, {
    method: 'DELETE',
    timeoutMs: 60000,
  });
}

/** POST /cache/clear */
export function clearCache() {
  return request('/cache/clear', {
    method: 'POST',
    timeoutMs: 15000,
  });
}

/**
 * POST /ask
 * AskRequest: { query, top_k?, filters?, include_archived?, user_role?, use_cache? }
 * AskResponse: { answer, sources, citations, provider, cached, sync_version, latency_ms, warnings }
 */
export function askQuestion({
  query,
  top_k,
  filters,
  include_archived = false,
  user_role = null,
  use_cache = true,
  signal,
}) {
  const payload = { query, include_archived, use_cache };
  if (top_k !== undefined && top_k !== null) payload.top_k = top_k;
  if (filters && Object.keys(filters).length > 0) payload.filters = filters;
  if (user_role && user_role.trim()) payload.user_role = user_role.trim();

  return request('/ask', {
    method: 'POST',
    body: payload,
    signal,
    timeoutMs: 45000,
  });
}
