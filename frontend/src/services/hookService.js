import api, { getTotalCount } from './api'

/**
 * Returns { items, total } for one page of hooks. Optional: `q` (name contains),
 * `active` (true / false / undefined = both), `sort` ("created_desc" | "created_asc").
 */
export async function listHooks({ skip = 0, limit = 20, q, active, sort, signal } = {}) {
  const params = { skip, limit }
  if (q && q.trim()) params.q = q.trim()
  if (active !== undefined && active !== null) params.active = active
  if (sort) params.sort = sort
  const response = await api.get('/api/hooks', { params, signal })
  return { items: response.data, total: getTotalCount(response, response.data.length) }
}

export async function getHook(hookId, { signal } = {}) {
  const response = await api.get(`/api/hooks/${hookId}`, { signal })
  return response.data
}

/** Only fields with a value are sent, so the backend applies its defaults. */
export async function createHook({ name, relayUrl } = {}) {
  const payload = {}
  if (name) payload.name = name
  if (relayUrl) payload.relay_url = relayUrl
  const response = await api.post('/api/hooks', payload)
  return response.data
}

/** `changes` uses the API's field names: name, relay_url, is_active. */
export async function updateHook(hookId, changes) {
  const response = await api.patch(`/api/hooks/${hookId}`, changes)
  return response.data
}

export async function deleteHook(hookId) {
  await api.delete(`/api/hooks/${hookId}`)
}

/**
 * Creates or ROTATES the signing secret. The returned `signing_secret` is shown
 * ONCE (the server only keeps it encrypted); `hook` is the updated hook.
 */
export async function createSigningSecret(hookId) {
  const response = await api.put(`/api/hooks/${hookId}/signing-secret`)
  return response.data
}

/** Removes the secret; the server also switches signature verification off. */
export async function removeSigningSecret(hookId) {
  const response = await api.delete(`/api/hooks/${hookId}/signing-secret`)
  return response.data
}
