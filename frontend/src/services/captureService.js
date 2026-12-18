import api, { getTotalCount } from './api'

/** One hook's captured requests, newest first: { items, total }. */
export async function listCaptures(hookId, { skip = 0, limit = 20, signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures`, {
    params: { skip, limit },
    signal,
  })
  return { items: response.data, total: getTotalCount(response, response.data.length) }
}

/** One captured request in full (headers, query parameters, body). */
export async function getCapture(hookId, captureId, { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures/${captureId}`, { signal })
  return response.data
}

/** The newest requests across all hooks, for the overview: { items, total }. */
export async function listRecentCaptures({ skip = 0, limit = 8, signal } = {}) {
  const response = await api.get('/api/captures', { params: { skip, limit }, signal })
  return { items: response.data, total: getTotalCount(response, response.data.length) }
}

/**
 * Searches the signed-in user's captured requests. Filtering, sorting and paging are
 * done by the database: { items, total } where total counts ALL matches.
 *
 * `filters` uses friendly names; empty values are not sent:
 *   hookId, methods (array), path, ip, contentType, event, deliveryStatus,
 *   responseStatus, receivedFrom, receivedTo (ISO strings), sort.
 */
export function buildSearchParams(filters = {}) {
  const params = new URLSearchParams()
  const add = (key, value) => {
    if (value !== undefined && value !== null && String(value).trim() !== '') {
      params.append(key, String(value).trim())
    }
  }
  add('hook_id', filters.hookId)
  for (const method of filters.methods ?? []) add('method', method)
  add('path', filters.path)
  add('ip', filters.ip)
  add('content_type', filters.contentType)
  add('event', filters.event)
  add('delivery_status', filters.deliveryStatus)
  add('response_status', filters.responseStatus)
  add('received_from', filters.receivedFrom)
  add('received_to', filters.receivedTo)
  add('sort', filters.sort)
  return params
}

export async function searchCaptures(filters = {}, { skip = 0, limit = 20, signal } = {}) {
  const params = buildSearchParams(filters)
  params.set('skip', String(skip))
  params.set('limit', String(limit))
  const response = await api.get('/api/captures', { params, signal })
  return { items: response.data, total: getTotalCount(response, response.data.length) }
}

/**
 * A cURL command that repeats a captured request. `style` is "bash" or "powershell".
 * Returns { command, style, notes, redacted_headers, body_included }.
 */
export async function getCurlExport(hookId, captureId, style = 'bash', { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures/${captureId}/curl`, {
    params: { style },
    signal,
  })
  return response.data
}

/** Queues a NEW delivery for a permanently failed job (the old job stays as history). */
export async function retryJob(jobId) {
  const response = await api.post(`/api/jobs/${jobId}/retry`, { confirm: true })
  return response.data
}

/** The relay history of one captured request, oldest attempt first. [] if it was not relayed. */
export async function listDeliveries(hookId, captureId, { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures/${captureId}/deliveries`, {
    signal,
  })
  return response.data
}

/**
 * What replaying a request would do: { can_replay, blocked_reason, destination_url,
 * method, can_override_headers, stored_secret_headers, unavailable_headers }. Sends nothing.
 */
export async function getReplayPreview(hookId, captureId, { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures/${captureId}/replay`, { signal })
  return response.data
}

/**
 * Queues a replay of a captured request. Returns the new delivery JOB
 * (status "pending"); the delivery worker sends it, so poll listJobs for the
 * result.
 *
 * `headerOverrides` is { headerName: value } for this one replay. The server
 * keeps the values encrypted only until the job has finished.
 */
export async function replayCapture(hookId, captureId, headerOverrides = {}) {
  const response = await api.post(`/api/hooks/${hookId}/captures/${captureId}/replay`, {
    header_overrides: headerOverrides,
  })
  return response.data
}

/**
 * The delivery jobs of one captured request, oldest first. Each job has its
 * state (pending, processing, completed, failed), "attempt n of max", the time
 * of the next retry and its attempts. [] if the request was not relayed.
 */
export async function listJobs(hookId, captureId, { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}/captures/${captureId}/jobs`, { signal })
  return response.data
}

/**
 * Delivery jobs across all hooks, newest first: { items, total }.
 * `state` is one of pending, retrying, processing, completed, failed.
 */
export async function listDeliveryJobs({ state, skip = 0, limit = 20, signal } = {}) {
  const params = { skip, limit }
  if (state) params.state = state
  const response = await api.get('/api/jobs', { params, signal })
  return { items: response.data, total: getTotalCount(response, response.data.length) }
}

/** How many delivery jobs are in each state: { pending, retrying, processing, completed, failed }. */
export async function getJobCounts({ signal } = {}) {
  const response = await api.get('/api/jobs/summary', { signal })
  return response.data
}
