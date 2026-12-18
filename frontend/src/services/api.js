import axios from 'axios'

// The backend address comes from the Vite environment (frontend/.env). Without
// it the API is assumed to run on port 8000 of the SAME host name as this page.
//
// "Same host name" matters since Phase 8: the login cookie is SameSite=Lax, and
// the browser treats localhost and 127.0.0.1 as different sites, so a page on
// localhost:5173 could not keep a login cookie from 127.0.0.1:8000.
function defaultApiBaseUrl() {
  const host = typeof window !== 'undefined' ? window.location?.hostname : ''
  return `http://${host || '127.0.0.1'}:8000`
}

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || defaultApiBaseUrl()).replace(
  /\/+$/,
  '',
)

/**
 * Every failed API call is turned into an ApiError, so components never have
 * to know about Axios internals or FastAPI's error formats.
 *
 *   message      text that is safe to show to the user
 *   status       HTTP status, or null when the server could not be reached
 *   code         short machine-readable reason some endpoints add (for example
 *                "session_expired" or "email_not_verified"), or null
 *   fieldErrors  { fieldName: message } for validation errors (HTTP 422)
 */
export class ApiError extends Error {
  constructor(message, { status = null, fieldErrors = {}, code = null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fieldErrors = fieldErrors
    this.code = code
  }
}

function cleanValidationMessage(message) {
  // Pydantic prefixes custom validator messages with "Value error, ".
  return String(message).replace(/^Value error,\s*/i, '')
}

export function toApiError(error) {
  if (error instanceof ApiError) return error

  if (error?.response) {
    const { status, data } = error.response
    const detail = data?.detail

    if (typeof detail === 'string') {
      return new ApiError(detail, { status, code: typeof data?.code === 'string' ? data.code : null })
    }
    if (Array.isArray(detail)) {
      // FastAPI validation errors: [{ loc: ['body', 'relay_url'], msg: '...' }]
      const fieldErrors = {}
      for (const item of detail) {
        const field = Array.isArray(item.loc) ? item.loc[item.loc.length - 1] : null
        if (field && !(field in fieldErrors)) {
          fieldErrors[field] = cleanValidationMessage(item.msg)
        }
      }
      const first = Object.values(fieldErrors)[0]
      return new ApiError(first ?? 'The request was not valid.', { status, fieldErrors })
    }
    return new ApiError(`The server returned an error (HTTP ${status}).`, { status })
  }

  if (error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT') {
    return new ApiError('The server took too long to respond. Try again.')
  }

  return new ApiError(
    `Cannot reach the HookLens API at ${API_BASE_URL}. ` +
      'Check that the backend is running and that CORS_ORIGINS allows this page.',
  )
}

/**
 * How the dashboard proves who it is:
 *
 * - The login is an HttpOnly cookie set by the API. JavaScript cannot read it
 *   (so an XSS bug cannot steal it); the browser attaches it when
 *   `withCredentials` is on. No token is ever stored by this code or put in a URL.
 * - Because a cookie is also sent when ANOTHER site triggers a request, every
 *   request carries a custom header. A foreign page cannot add it without a
 *   CORS check the API refuses, so the API rejects state-changing requests
 *   without it (CSRF defence).
 */
export const CSRF_HEADERS = { 'X-Requested-By': 'hooklens' }

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15000,
  withCredentials: true,
  headers: { Accept: 'application/json', ...CSRF_HEADERS },
})

// Called when a request FAILS with 401 while the user believed they were signed
// in (the login expired, or the account was disabled). AuthProvider sets it.
// The handler receives the ApiError (its `code` is "session_expired" when the
// server says the idle time ran out).
let unauthorizedHandler = null
export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler
}

// A 401 from these is an ordinary answer ("wrong password", "not signed in"),
// not an expired session, so it must not trigger the handler (no redirect loops).
const AUTH_PATH_PREFIX = '/api/auth/'

api.interceptors.response.use(
  (response) => response,
  (error) => {
    // A cancelled request is not a failure; callers detect it with axios.isCancel.
    if (axios.isCancel(error)) return Promise.reject(error)
    const url = String(error?.config?.url ?? '')
    if (error?.response?.status === 401 && !url.startsWith(AUTH_PATH_PREFIX)) {
      const apiError = toApiError(error)
      unauthorizedHandler?.(apiError)
      return Promise.reject(apiError)
    }
    return Promise.reject(toApiError(error))
  },
)

/** Reads the X-Total-Count header that the list endpoints send. */
export function getTotalCount(response, fallback = 0) {
  const total = Number(response.headers?.['x-total-count'])
  return Number.isFinite(total) ? total : fallback
}

export default api
