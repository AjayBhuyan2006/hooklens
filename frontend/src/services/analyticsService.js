import api from './api'

/** The browser's IANA time zone, so "a day" on the charts is the person's own day. */
export function browserTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

/**
 * Dashboard statistics for a date range, computed by the database.
 * `start` / `end` are Date objects or ISO strings; omit both for "last 7 days".
 */
export async function getOverview({ start, end, hookId, signal } = {}) {
  const params = { timezone: browserTimeZone() }
  if (start) params.start = new Date(start).toISOString()
  if (end) params.end = new Date(end).toISOString()
  if (hookId) params.hook_id = hookId
  const response = await api.get('/api/analytics/overview', { params, signal })
  return response.data
}
