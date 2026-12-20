const PRODUCTION_BUILD = process.env.NODE_ENV === 'production';
export const API_BASE_URL = (
  process.env.REACT_APP_API_BASE_URL || (PRODUCTION_BUILD ? '' : 'http://127.0.0.1:8000')
).replace(/\/$/, '');

/**
 * Structured error representing a failed API or network request.
 */
export class ApiError extends Error {
  constructor(message, { status = 0, detail = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.isAuthError = status === 401;
    this.isPermissionError = status === 403;
  }
}

/**
 * Extract a human-readable error message from a non-OK Fetch Response.
 */
export async function parseApiError(response) {
  const status = response?.status ?? 0;
  let detail = null;

  if (response && typeof response.json === 'function') {
    try {
      const data = await response.json();
      detail = data?.detail || data?.message || null;
    } catch {
      detail = null;
    }
  }

  if (detail) {
    return { message: String(detail), detail: String(detail) };
  }

  if (status === 401) {
    return {
      message: 'Authentication required or session expired. Please sign in again.',
      detail: null,
    };
  }

  if (status === 403) {
    return {
      message: 'Permission denied. Administrator privileges are required for this action.',
      detail: null,
    };
  }

  return {
    message: status ? `Request failed (${status})` : 'Request failed',
    detail: null,
  };
}

function buildUrl(path) {
  if (typeof path !== 'string' || !path.trim()) {
    throw new ApiError('A backend-relative request path is required.');
  }
  // Never attach the bearer token to caller-controlled absolute URLs.
  if (/^[a-z][a-z\d+.-]*:/i.test(path) || path.startsWith('//')) {
    throw new ApiError('External request URLs are not permitted.');
  }
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${API_BASE_URL}${normalizedPath}`;
}

/**
 * Execute an HTTP request against the ScrapeScout backend with Bearer auth
 * and consistent 401/403/network error handling.
 */
export async function apiRequest(path, options = {}) {
  const {
    method = 'GET',
    token = '',
    headers = {},
    body,
    responseType = 'json',
    signal,
    timeoutMs,
    skipAuthErrorHandler = false,
    onUnauthorized,
  } = options;

  const requestHeaders = { ...headers };
  if (token && !requestHeaders.Authorization && !requestHeaders.authorization) {
    requestHeaders.Authorization = `Bearer ${token}`;
  }

  let requestBody = body;
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData;
  if (body !== undefined && body !== null && typeof body === 'object' && !isFormData && typeof body !== 'string') {
    if (!requestHeaders['Content-Type']) {
      requestHeaders['Content-Type'] = 'application/json';
    }
    requestBody = JSON.stringify(body);
  }

  const fetchOptions = {
    method,
    headers: requestHeaders,
    credentials: 'omit',
  };
  if (signal) {
    fetchOptions.signal = signal;
  }
  if (requestBody !== undefined) {
    fetchOptions.body = requestBody;
  }

  let response;
  const chatTimeoutMs = timeoutMs ?? (/^\/?chat(?:\/|$)/.test(path) ? 60000 : 0);
  let timedOut = false;
  let timeoutId = null;
  let timeoutController = null;
  let detachExternalAbort = null;
  if (chatTimeoutMs > 0 && typeof AbortController !== 'undefined') {
    timeoutController = new AbortController();
    if (signal) {
      if (signal.aborted) timeoutController.abort();
      else {
        const abortFromCaller = () => timeoutController.abort();
        signal.addEventListener('abort', abortFromCaller, { once: true });
        detachExternalAbort = () => signal.removeEventListener('abort', abortFromCaller);
      }
    }
    fetchOptions.signal = timeoutController.signal;
    timeoutId = setTimeout(() => {
      timedOut = true;
      timeoutController.abort();
    }, chatTimeoutMs);
  }
  try {
    response = await fetch(buildUrl(path), fetchOptions);
  } catch (err) {
    if (timedOut) {
      throw new ApiError(
        'The assistant request timed out. The message may have been saved; retrying the same prompt is safe.',
        { status: 504 }
      );
    }
    throw new ApiError(
      'Unable to reach the backend server. Please verify the API is running.',
      { status: 0, detail: err?.message || null }
    );
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId);
    detachExternalAbort?.();
  }

  if (!response.ok) {
    const { message, detail } = await parseApiError(response);
    const status = response.status ?? 0;

    if (status === 401 && !skipAuthErrorHandler && typeof onUnauthorized === 'function') {
      onUnauthorized(message);
    }

    throw new ApiError(message, { status, detail });
  }

  if (response.status === 204) {
    return null;
  }

  if (responseType === 'blob') {
    return response.blob();
  }

  if (typeof response.json === 'function') {
    return response.json();
  }

  return null;
}

/**
 * Create a bound API client that reads the latest token and handles 401 callbacks.
 */
export function createApiClient({ getToken, onUnauthorized } = {}) {
  const request = (path, options = {}) => {
    const resolvedToken =
      options.token !== undefined
        ? options.token
        : typeof getToken === 'function'
          ? getToken()
          : '';

    return apiRequest(path, {
      ...options,
      token: resolvedToken,
      onUnauthorized: options.onUnauthorized ?? onUnauthorized,
    });
  };

  return {
    request,
    get: (path, options = {}) => request(path, { ...options, method: 'GET' }),
    post: (path, body, options = {}) => request(path, { ...options, method: 'POST', body }),
    put: (path, body, options = {}) => request(path, { ...options, method: 'PUT', body }),
    patch: (path, body, options = {}) => request(path, { ...options, method: 'PATCH', body }),
    del: (path, options = {}) => request(path, { ...options, method: 'DELETE' }),
    getBlob: (path, options = {}) =>
      request(path, { ...options, method: 'GET', responseType: 'blob' }),
  };
}
