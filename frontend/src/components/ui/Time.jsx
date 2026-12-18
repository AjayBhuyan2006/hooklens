import { formatDateTime, formatRelative } from '../../utils/format'

/** "5 minutes ago" with the exact local time on hover. */
export default function Time({ value, className = '' }) {
  if (!value) return <span className={className}>-</span>
  return (
    <time dateTime={value} title={formatDateTime(value)} className={className}>
      {formatRelative(value)}
    </time>
  )
}
