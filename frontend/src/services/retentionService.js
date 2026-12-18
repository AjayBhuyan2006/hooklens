import api from './api'

/** { enabled, effective_days, own_days, server_default_days, max_days, last_run_at, last_run_status } */
export async function getRetention({ signal } = {}) {
  const response = await api.get('/api/retention', { signal })
  return response.data
}

/** `days` = a number of days, or null to follow the server default. */
export async function setRetention(days) {
  const response = await api.put('/api/retention', { days })
  return response.data
}
