/** Describes a policy in words. */
export function describePolicy(retention) {
  if (!retention.enabled) return 'Requests are kept until you delete them.'
  const source = retention.own_days !== null ? 'your setting' : 'the server default'
  return `Requests older than ${retention.effective_days} ${retention.effective_days === 1 ? 'day' : 'days'} are deleted (${source}).`
}

/** Checks the days field. Returns { value, error }; value is null for "follow the server default". */
export function parseDays(text, maxDays) {
  const trimmed = text.trim()
  if (trimmed === '') return { value: null, error: null }
  if (!/^\d+$/.test(trimmed)) return { value: null, error: 'Enter a whole number of days.' }
  const value = Number(trimmed)
  if (value < 1) return { value: null, error: 'Use at least 1 day.' }
  if (value > maxDays) return { value: null, error: `At most ${maxDays} days.` }
  return { value, error: null }
}
