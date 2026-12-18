import { ChevronLeft, ChevronRight } from 'lucide-react'
import Button from './Button'

/**
 * "21–40 of 87" with previous/next buttons. `skip` is the offset of the first
 * row on the page, exactly as the API's skip parameter.
 */
export default function Pagination({ skip, limit, total, onChange, disabled = false }) {
  if (total === 0) return null

  const first = skip + 1
  const last = Math.min(skip + limit, total)
  const hasPrevious = skip > 0
  const hasNext = skip + limit < total

  return (
    <nav
      aria-label="Pagination"
      className="flex items-center justify-between gap-3 border-t border-line px-4 py-3"
    >
      <p className="text-sm text-mute tabular-nums">
        {first}–{last} of {total}
      </p>
      {(hasPrevious || hasNext) && (
        <div className="flex gap-2">
          <Button
            size="sm"
            disabled={disabled || !hasPrevious}
            onClick={() => onChange(Math.max(0, skip - limit))}
          >
            <ChevronLeft className="size-4" aria-hidden="true" />
            Previous
          </Button>
          <Button size="sm" disabled={disabled || !hasNext} onClick={() => onChange(skip + limit)}>
            Next
            <ChevronRight className="size-4" aria-hidden="true" />
          </Button>
        </div>
      )}
    </nav>
  )
}
