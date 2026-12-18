const MINUTE = 60
const HOUR = 3600
const DAY = 86400

/** "Dec 10, 2026, 4:26:12 PM" in the browser's locale and time zone. */
export function formatDateTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium' })
}

/** "3 minutes ago", "yesterday", or a date for anything older than a week. */
export function formatRelative(value, now = Date.now()) {
  if (!value) return ''
  const time = new Date(value).getTime()
  if (Number.isNaN(time)) return ''

  const seconds = Math.round((time - now) / 1000)
  const absolute = Math.abs(seconds)
  if (absolute < 5) return 'just now'

  const formatter = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
  if (absolute < MINUTE) return formatter.format(seconds, 'second')
  if (absolute < HOUR) return formatter.format(Math.round(seconds / MINUTE), 'minute')
  if (absolute < DAY) return formatter.format(Math.round(seconds / HOUR), 'hour')
  if (absolute < 7 * DAY) return formatter.format(Math.round(seconds / DAY), 'day')
  return new Date(time).toLocaleDateString(undefined, { dateStyle: 'medium' })
}

/** 0 -> "0 B", 1536 -> "1.5 KB", 1048576 -> "1 MB". */
export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  const value = bytes / 1024 ** index
  const text = index === 0 ? String(value) : value.toFixed(value >= 10 ? 0 : 1)
  return `${text.replace(/\.0$/, '')} ${units[index]}`
}

/**
 * Shortens the secret token in "/hook/<token>" for tables:
 * "/hook/AbCdEfGh...WxYz" becomes "/hook/AbCd…WxYz". Other paths are unchanged.
 */
export function maskTokenInPath(path) {
  if (!path) return ''
  return path.replace(/^(\/hook\/)([^/?#]+)/, (match, prefix, token) =>
    token.length > 12 ? `${prefix}${token.slice(0, 4)}…${token.slice(-4)}` : match,
  )
}

/** "http://localhost:8000/hook/AbCdEf...xyz" -> "localhost:8000/hook/AbCd…wxyz" (for tables). */
export function shortWebhookUrl(url) {
  try {
    const parsed = new URL(url)
    return `${parsed.host}${maskTokenInPath(parsed.pathname)}`
  } catch {
    return url ?? ''
  }
}

/** "application/json; charset=utf-8" -> "application/json". */
export function mimeType(contentType) {
  if (!contentType) return ''
  return contentType.split(';')[0].trim().toLowerCase()
}

/** Plural helper: pluralize(1, 'hook') -> "1 hook", pluralize(2, 'hook') -> "2 hooks". */
export function pluralize(count, noun) {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

/** Hooks may have no name; show something readable instead of a blank. */
export function hookLabel(hook) {
  return hook?.name?.trim() || 'Untitled hook'
}

/** 842 -> "842 ms", 2400 -> "2.4 s", null -> "—". */
export function formatDuration(ms) {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms} ms`
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`
}
