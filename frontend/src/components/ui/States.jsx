import { TriangleAlert } from 'lucide-react'
import Button from './Button'
import Spinner from './Spinner'

/** What to show when there is nothing yet. Say what to do next. */
export function EmptyState({ icon: Icon, title, description, action, children }) {
  return (
    <div className="flex flex-col items-center px-6 py-12 text-center">
      {Icon && (
        <div className="mb-4 flex size-11 items-center justify-center rounded-full border border-line-strong bg-raised text-mute">
          <Icon className="size-5" aria-hidden="true" />
        </div>
      )}
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {description && <p className="mt-1.5 max-w-sm text-sm leading-5 text-mute">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
      {children}
    </div>
  )
}

/** What to show when a request failed: what happened, and a way to retry. */
export function ErrorState({ error, onRetry, title = 'Could not load this' }) {
  const message = error?.message ?? 'Something went wrong.'
  return (
    <div role="alert" className="flex flex-col items-center px-6 py-12 text-center">
      <div className="mb-4 flex size-11 items-center justify-center rounded-full border border-danger/30 bg-danger/10 text-danger">
        <TriangleAlert className="size-5" aria-hidden="true" />
      </div>
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {message.toLowerCase() !== title.toLowerCase() && (
        <p className="mt-1.5 max-w-md text-sm leading-5 text-mute">{message}</p>
      )}
      {onRetry && (
        <Button className="mt-4" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  )
}

/** Grey placeholder rows shown while the first load is running. */
export function RowsSkeleton({ rows = 5 }) {
  return (
    <div role="status" aria-label="Loading" className="divide-y divide-line">
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="flex animate-pulse items-center gap-4 px-4 py-3.5">
          <div className="h-5 w-14 rounded bg-raised" />
          <div className="h-4 flex-1 rounded bg-raised" />
          <div className="hidden h-4 w-24 rounded bg-raised sm:block" />
        </div>
      ))}
    </div>
  )
}

export function PageSpinner({ label = 'Loading' }) {
  return (
    <div role="status" className="flex items-center justify-center gap-2 py-16 text-sm text-mute">
      <Spinner />
      {label}
    </div>
  )
}
