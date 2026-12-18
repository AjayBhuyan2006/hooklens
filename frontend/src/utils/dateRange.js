/** Preset date ranges for the dashboard. `hours` is how far back the range starts. */
export const PRESETS = [
  { id: '24h', label: 'Last 24 hours', hours: 24 },
  { id: '7d', label: 'Last 7 days', hours: 24 * 7 },
  { id: '30d', label: 'Last 30 days', hours: 24 * 30 },
]

/** The value of a <input type="datetime-local"> (local time) as an ISO string, or '' if empty/invalid. */
export function localInputToIso(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toISOString()
}

/** Checks a custom range typed by a person. Returns an error sentence or null. */
export function validateRange(start, end, maxDays = 366) {
  if (!start || !end) return 'Choose both a start and an end.'
  const from = new Date(start).getTime()
  const to = new Date(end).getTime()
  if (Number.isNaN(from) || Number.isNaN(to)) return 'Enter valid dates.'
  if (from >= to) return 'The start must be before the end.'
  if (to - from > maxDays * 86_400_000) return `A range can be at most ${maxDays} days.`
  return null
}

/** Label for a chart bucket such as "2026-06-15T10:00:00" (already in the person's time zone). */
export function bucketLabel(bucket, unit) {
  const [date, time = '00:00:00'] = bucket.split('T')
  const [, month, day] = date.split('-')
  return unit === 'hour' ? `${month}-${day} ${time.slice(0, 5)}` : `${month}-${day}`
}

/** The current time in milliseconds (a function, so components stay pure and tests can mock it). */
export function nowMs() {
  return Date.now()
}
