import { RefreshCw, Send } from 'lucide-react'
import { useEffect } from 'react'
import { useFetch } from '../../hooks/useFetch'
import { listJobs } from '../../services/captureService'
import { formatDateTime, formatDuration } from '../../utils/format'
import { jobState } from '../../utils/jobs'
import { DeliveryBadge, JobStatusBadge } from '../ui/Badges'
import Button from '../ui/Button'
import CopyButton from '../ui/CopyButton'
import { EmptyState, ErrorState, RowsSkeleton } from '../ui/States'
import Time from '../ui/Time'

// While a delivery is waiting or being sent, the panel looks again by itself.
const ACTIVE_REFRESH_MS = 3000

function Row({ label, children }) {
  return (
    <div className="grid gap-0.5 py-2 sm:grid-cols-[9rem_1fr] sm:gap-3">
      <dt className="text-sm text-mute">{label}</dt>
      <dd className="min-w-0 text-sm break-words text-ink">{children}</dd>
    </div>
  )
}

function StatusCode({ code }) {
  if (code === null || code === undefined) {
    return <span className="text-mute">No response</span>
  }
  const ok = code >= 200 && code < 300
  return (
    <span className={`font-mono text-[13px] ${ok ? 'text-success' : 'text-danger'}`}>HTTP {code}</span>
  )
}

const TYPE_LABEL = { initial_delivery: 'Original delivery', replay: 'Manual replay', manual_retry: 'Manual retry' }

/** Tells an automatic delivery from a replay someone pressed. */
function TypeTag({ type }) {
  const replay = type !== 'initial_delivery'
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-xs ${
        replay ? 'bg-accent/12 text-accent' : 'bg-raised text-mute'
      }`}
    >
      {TYPE_LABEL[type] ?? type}
    </span>
  )
}

function isJobActive(job) {
  return job.status === 'pending' || job.status === 'processing'
}

/** One sentence about what happens next (or what happened in the end). */
function JobSummary({ job }) {
  const state = jobState(job)
  const left = job.max_attempts - job.current_attempt
  if (state === 'waiting') {
    return (
      <p className="text-sm text-mute">
        Waiting for a delivery worker. If nothing happens, check that the worker is running
        (<span className="font-mono text-[13px]">python -m app.worker</span>).
      </p>
    )
  }
  if (state === 'retrying') {
    return (
      <p className="text-sm text-ink-soft">
        The last try failed. Next try <Time value={job.next_attempt_at} className="text-ink" />, {left}{' '}
        {left === 1 ? 'try' : 'tries'} left after this one.
      </p>
    )
  }
  if (state === 'processing') return <p className="text-sm text-mute">A worker is sending it now.</p>
  if (state === 'failed') {
    return (
      <p className="text-sm text-danger">
        Gave up after {job.current_attempt} {job.current_attempt === 1 ? 'try' : 'tries'}. It will not be
        retried automatically. You can replay the request.
      </p>
    )
  }
  return null
}

function Attempt({ attempt }) {
  const inFlight = attempt.status === 'pending' || attempt.status === 'processing'
  return (
    <article
      aria-label={`Attempt ${attempt.attempt_number}`}
      className="rounded-lg border border-line bg-ground/40 px-4 py-3"
    >
      <header className="flex items-center justify-between gap-3">
        <h4 className="text-sm font-medium text-ink">
          Try {attempt.job_attempt}
          <span className="ml-2 font-normal text-mute">attempt #{attempt.attempt_number}</span>
        </h4>
        <DeliveryBadge status={attempt.status} />
      </header>
      <dl className="mt-1 divide-y divide-line">
        <Row label="Response">
          {inFlight ? (
            <span className="text-mute">Waiting for the destination</span>
          ) : (
            <StatusCode code={attempt.response_status_code} />
          )}
        </Row>
        <Row label="Started">
          {attempt.started_at ? formatDateTime(attempt.started_at) : <span className="text-mute">Not started</span>}
        </Row>
        <Row label="Finished">
          {attempt.completed_at ? formatDateTime(attempt.completed_at) : <span className="text-mute">—</span>}
        </Row>
        <Row label="Duration">{formatDuration(attempt.duration_ms)}</Row>
        {attempt.error_message && (
          <Row label="Error">
            <span role="note" className="text-danger">{attempt.error_message}</span>
          </Row>
        )}
      </dl>
      {attempt.response_preview && (
        <div className="mt-3">
          <div className="mb-1.5 flex items-center justify-between gap-3">
            <p className="text-sm text-mute">Destination reply (first part only)</p>
            <CopyButton text={attempt.response_preview} label="Copy reply" />
          </div>
          <pre className="max-h-64 overflow-auto rounded-md border border-line bg-ground p-3 font-mono text-[13px] leading-6 break-words whitespace-pre-wrap text-ink-soft">
            {attempt.response_preview}
          </pre>
        </div>
      )}
    </article>
  )
}

function Job({ job }) {
  return (
    <section
      aria-label={`${TYPE_LABEL[job.job_type] ?? 'Delivery'} job ${job.id}`}
      className="space-y-3 rounded-xl border border-line p-3 sm:p-4"
    >
      <header className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <TypeTag type={job.job_type} />
            <JobStatusBadge job={job} />
          </div>
          <p className="text-sm text-mute tabular-nums">
            Try {job.current_attempt} of {job.max_attempts}
          </p>
        </div>
        <p className="font-mono text-[13px] break-all text-ink-soft">{job.destination_url}</p>
        <JobSummary job={job} />
      </header>
      {job.attempts.length > 0 && (
        <div className="space-y-3">
          {job.attempts.map((attempt) => (
            <Attempt key={attempt.id} attempt={attempt} />
          ))}
        </div>
      )}
    </section>
  )
}

/**
 * The delivery jobs of one captured request: each automatic delivery or replay
 * with its state, retry schedule and every try. Mounted only while its tab is
 * open. It refreshes itself while something is still waiting or being sent.
 */
export default function DeliveryPanel({
  hookId,
  captureId,
  refreshKey = 0,
  autoRefreshMs = ACTIVE_REFRESH_MS,
}) {
  const { data, error, loading, refreshing, reload } = useFetch(
    (signal) => listJobs(hookId, captureId, { signal }),
    [hookId, captureId, refreshKey],
  )

  const active = Boolean(data?.some(isJobActive))
  useEffect(() => {
    if (!active || !autoRefreshMs) return undefined
    const timer = setInterval(reload, autoRefreshMs)
    return () => clearInterval(timer)
  }, [active, autoRefreshMs, reload])

  if (loading) return <RowsSkeleton rows={3} />
  if (error && !data) return <ErrorState error={error} title="Could not load delivery details" onRetry={reload} />

  if (data.length === 0) {
    return (
      <EmptyState
        icon={Send}
        title="Not relayed"
        description="This hook had no relay URL when the request arrived, so it was only captured. Once the hook has one, you can replay the request."
      />
    )
  }

  return (
    <div className="space-y-3" aria-busy={refreshing}>
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-mute">
          {active
            ? 'Not finished yet. This updates by itself.'
            : `${data.length} ${data.length === 1 ? 'delivery' : 'deliveries'}, oldest first.`}
        </p>
        <Button size="sm" onClick={reload} disabled={refreshing}>
          <RefreshCw className={`size-3.5 ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
          Refresh
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-danger">
          Could not refresh. Showing the last result.
        </p>
      )}
      {data.map((job) => (
        <Job key={job.id} job={job} />
      ))}
    </div>
  )
}
