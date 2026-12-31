/**
 * Centralized API client for the PowerWise FastAPI backend.
 * Base URL and timeout are read from VITE_API_BASE_URL and VITE_API_TIMEOUT_MS.
 *
 * Security notes:
 * - Bearer tokens are held strictly in memory via setAuthTokenProvider (never localStorage/sessionStorage).
 * - Unauthorized (401) responses notify the registered auth listener so stale sessions are cleared cleanly.
 * - Wildcard credentials or fabricated fallback responses are never used.
 */

export const API_CONFIG = {
  baseUrl: (import.meta.env.VITE_API_BASE_URL || '').trim(),
  timeoutMs: Number(import.meta.env.VITE_API_TIMEOUT_MS || 15000),
};

let _authTokenProvider = null;
let _organizationIdProvider = null;
let _unauthorizedHandler = null;

export function setAuthTokenProvider(providerFn) {
  _authTokenProvider = typeof providerFn === 'function' ? providerFn : null;
}

export function setActiveOrganizationProvider(providerFn) {
  _organizationIdProvider = typeof providerFn === 'function' ? providerFn : null;
}

export function setUnauthorizedHandler(handlerFn) {
  _unauthorizedHandler = typeof handlerFn === 'function' ? handlerFn : null;
}

export function getAuthToken() {
  try {
    const token = _authTokenProvider ? _authTokenProvider() : null;
    return typeof token === 'string' && token.trim() !== '' ? token.trim() : null;
  } catch {
    return null;
  }
}

export function getActiveOrganizationId() {
  try {
    const orgId = _organizationIdProvider ? _organizationIdProvider() : null;
    return typeof orgId === 'string' && orgId.trim() !== '' ? orgId.trim() : null;
  } catch {
    return null;
  }
}

export class ServiceUnavailableError extends Error {
  constructor(message, code = 'SERVICE_UNAVAILABLE', endpoint = null, status = null, details = null) {
    super(message);
    this.name = 'ServiceUnavailableError';
    this.code = code;
    this.endpoint = endpoint;
    this.status = status;
    this.details = details;
  }
}

export function isBackendConfigured() {
  return Boolean(API_CONFIG.baseUrl && API_CONFIG.baseUrl.trim() !== '');
}

export function isAuthenticatedApiReady() {
  return isBackendConfigured() && Boolean(getAuthToken()) && Boolean(getActiveOrganizationId());
}

/**
 * Build an organization-scoped FastAPI v1 path using the explicit org ID or active context.
 */
export function buildOrgPath(suffix, explicitOrgId = null) {
  const normalizedSuffix = suffix.startsWith('/') ? suffix : `/${suffix}`;
  if (!isBackendConfigured()) {
    throw new ServiceUnavailableError(
      'This service requires the PowerWise FastAPI backend (VITE_API_BASE_URL is not configured).',
      'BACKEND_NOT_CONFIGURED',
      normalizedSuffix
    );
  }
  const token = getAuthToken();
  if (!token) {
    throw new ServiceUnavailableError(
      'Sign in with an active organization account to access this service.',
      'AUTH_REQUIRED',
      normalizedSuffix,
      401
    );
  }
  const orgId = explicitOrgId || getActiveOrganizationId();
  if (!orgId) {
    throw new ServiceUnavailableError(
      'Select an active organization to access this service.',
      'ORGANIZATION_REQUIRED',
      normalizedSuffix,
      400
    );
  }
  return `/organizations/${encodeURIComponent(orgId)}${normalizedSuffix}`;
}

export function buildQueryString(params = {}) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  });
  const qs = search.toString();
  return qs ? `?${qs}` : '';
}

function parseErrorPayload(body, status) {
  let errCode = status === 401 ? 'UNAUTHORIZED' : status === 403 ? 'FORBIDDEN' : 'REQUEST_FAILED';
  let errMessage =
    status === 401
      ? 'Your session has expired or is invalid. Please sign in again.'
      : status === 403
        ? 'You do not have permission to perform this action in the selected organization.'
        : `Unable to complete the request (status ${status}).`;
  let errDetails = null;

  if (body && typeof body.error === 'object' && body.error !== null) {
    if (typeof body.error.code === 'string' && body.error.code) errCode = body.error.code;
    if (typeof body.error.message === 'string' && body.error.message) errMessage = body.error.message;
    errDetails = body.error.details ?? null;
  } else if (body && typeof body.detail === 'string' && body.detail.trim()) {
    errMessage = body.detail.trim();
  }

  return { errCode, errMessage, errDetails };
}

function resolveApiUrl(endpoint) {
  const base = API_CONFIG.baseUrl.replace(/\/$/, '');
  const path = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  return `${base}${path}`;
}

export async function apiRequest(endpoint, options = {}) {
  if (!isBackendConfigured()) {
    throw new ServiceUnavailableError(
      'This analytical service is currently unavailable. Configure VITE_API_BASE_URL to connect to the PowerWise backend.',
      'SERVICE_UNAVAILABLE',
      endpoint
    );
  }

  const controller = new AbortController();
  const timeoutMs = Number(options.timeoutMs || API_CONFIG.timeoutMs);
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  const url = resolveApiUrl(endpoint);
  const token = options.authToken !== undefined ? options.authToken : getAuthToken();
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;

  const headers = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  // Never send a manually blank Content-Type for multipart FormData uploads
  if (isFormData && 'Content-Type' in headers && !headers['Content-Type']) {
    delete headers['Content-Type'];
  }

  const {
    timeoutMs: _ignoredTimeout,
    authToken: _ignoredToken,
    skipAuthRedirect: _skipAuthRedirect,
    ...fetchOptions
  } = options;

  try {
    const response = await fetch(url, {
      ...fetchOptions,
      signal: controller.signal,
      headers,
    });

    clearTimeout(timeoutId);

    if (!response.ok) {
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      const { errCode, errMessage, errDetails } = parseErrorPayload(body, response.status);
      if (response.status === 401 && !options.skipAuthRedirect && _unauthorizedHandler) {
        try {
          _unauthorizedHandler({ endpoint, code: errCode, message: errMessage });
        } catch {
          // Never mask the underlying API error if listener fails
        }
      }
      throw new ServiceUnavailableError(errMessage, errCode, endpoint, response.status, errDetails);
    }

    if (response.status === 204) {
      return null;
    }

    return await response.json();
  } catch (err) {
    clearTimeout(timeoutId);
    if (err instanceof ServiceUnavailableError) throw err;
    if (err.name === 'AbortError') {
      throw new ServiceUnavailableError(
        'The request timed out before a response was received.',
        'REQUEST_TIMEOUT',
        endpoint
      );
    }
    throw new ServiceUnavailableError(
      'Unable to reach the PowerWise backend service at this time.',
      'SERVICE_UNREACHABLE',
      endpoint
    );
  }
}

/**
 * Fetch a binary/text download (such as CSV or JSON report exports) with Bearer auth.
 */
export async function apiDownload(endpoint, options = {}) {
  if (!isBackendConfigured()) {
    throw new ServiceUnavailableError(
      'Export download requires the PowerWise FastAPI backend.',
      'BACKEND_NOT_CONFIGURED',
      endpoint
    );
  }

  const controller = new AbortController();
  const timeoutMs = Number(options.timeoutMs || API_CONFIG.timeoutMs);
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  const token = options.authToken !== undefined ? options.authToken : getAuthToken();

  try {
    const response = await fetch(resolveApiUrl(endpoint), {
      method: 'GET',
      signal: controller.signal,
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options.headers || {}),
      },
    });
    clearTimeout(timeoutId);

    if (!response.ok) {
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      const { errCode, errMessage, errDetails } = parseErrorPayload(body, response.status);
      if (response.status === 401 && _unauthorizedHandler) {
        try {
          _unauthorizedHandler({ endpoint, code: errCode, message: errMessage });
        } catch {
          // ignore
        }
      }
      throw new ServiceUnavailableError(errMessage, errCode, endpoint, response.status, errDetails);
    }

    const blob = await response.blob();
    const contentDisposition = response.headers.get('content-disposition') || '';
    const match = contentDisposition.match(/filename="?([^"]+)"?/i);
    const filename = match ? match[1] : null;
    const contentType = response.headers.get('content-type') || 'application/octet-stream';
    return { blob, filename, contentType };
  } catch (err) {
    clearTimeout(timeoutId);
    if (err instanceof ServiceUnavailableError) throw err;
    if (err.name === 'AbortError') {
      throw new ServiceUnavailableError(
        'The export request timed out before completing.',
        'REQUEST_TIMEOUT',
        endpoint
      );
    }
    throw new ServiceUnavailableError(
      'Unable to download the requested export from the backend.',
      'SERVICE_UNREACHABLE',
      endpoint
    );
  }
}
