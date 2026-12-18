import { RotateCw, Send } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import ConfirmDialog from '../components/ui/ConfirmDialog'
import PageHeader from '../components/PageHeader'
import Button from '../components/ui/Button'
import { JobStatusBadge, MethodBadge } from '../components/ui/Badges'
import Pagination from '../components/ui/Pagination'
import { EmptyState, ErrorState, RowsSkeleton } from '../components/ui/States'
import Time from '../components/ui/Time'
import { useFetch } from '../hooks/useFetch'
import { useToast } from '../hooks/useToast'
import { getJobCounts, listDeliveryJobs, retryJob } from '../services/captureService'
import { hookLabel } from '../utils/format'

const PAGE_SIZE = 20
const AUTO_REFRESH_MS = 5000

// The state filter: what the API calls it, and the words the person sees.
const FILTERS = [
  { value: undefined, label: 'All' },
  { value: 'pending', label: 'Waiting' },
  { value: 'retrying', label: 'Retry scheduled' },
  { value: 'processing', label: 'Sending' },
  { value: 'completed', label: 'Delivered' },
  { value: 'failed', label: 'Failed permanently' },
]

const TYPE_LABEL = { initial_delivery: 'Original', replay: 'Replay', manual_retry: 'Retry' }

export default function DeliveriesPage({ autoRefreshMs = AUTO_REFRESH_MS }) {
  const navigate = useNavigate()
  const [state, setState] = useState(undefined)
  const [skip, setSkip] = useState(0)
  const [retrying, setRetrying] = useState(null) // the failed job a person wants to retry
  const toast = useToast()

  const jobs = useFetch((signal) => listDeliveryJobs({ state, skip, limit: PAGE_SIZE, signal }), [state, skip])
  const counts = useFetch((signal) => getJobCounts({ signal }), [])

  const { reload: reloadJobs } = jobs
  const { reload: reloadCounts } = counts
  const reload = () => {
    reloadJobs()
    reloadCounts()
  }

  // Keep the page live: delivery states change without anyone touching the page.
  useEffect(() => {
    if (!autoRefreshMs) return undefined
    const timer = setInterval(() => {
      reloadJobs()
      reloadCounts()
    }, autoRefreshMs)
    return () => clearInterval(timer)
  }, [autoRefreshMs, reloadJobs, reloadCounts])

  async function confirmRetry() {
    await retryJob(retrying.id) // throws an ApiError; the dialog shows it and stays open
    setRetrying(null)
    toast.success('Retry queued. The worker will send it shortly.')
    reload()
  }

  function choose(value) {
    setState(value)
    setSkip(0)
  }

  const refreshing = jobs.refreshing || counts.refreshing
  const total = counts.data ? Object.values(counts.data).reduce((sum, n) => sum + n, 0) : null
  const countFor = (value) => (value === undefined ? total : counts.data?.[value])

  return (
    <>
      <PageHeader crumbs={[{ label: 'Deliveries' }]} onRefresh={reload} refreshing={refreshing} />

      <p className="mb-4 max-w-2xl text-sm text-mute">
        Every request sent on to a relay URL is a delivery. A worker sends it and tries again when the
        destination is temporarily unavailable.
      </p>

      <div role="group" aria-label="Filter by state" className="mb-4 flex flex-wrap gap-2">
        {FILTERS.map((filter) => {
          const active = filter.value === state
          const count = countFor(filter.value)
          return (
            <button
              key={filter.label}
              type="button"
              aria-pressed={active}
              onClick={() => choose(filter.value)}
              className={`inline-flex h-8 items-center gap-2 rounded-md border px-3 text-sm transition-colors ${
                active
                  ? 'border-accent/60 bg-accent/10 text-ink'
                  : 'border-line text-mute hover:border-line-strong hover:text-ink'
              }`}
            >
              {filter.label}
              {count !== undefined && count !== null && (
                <span className="text-[13px] text-mute tabular-nums">{count}</span>
              )}
            </button>
          )
        })}
      </div>

      <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-busy={refreshing}>
        {jobs.loading && <RowsSkeleton />}
        {jobs.error && !jobs.data && (
          <ErrorState error={jobs.error} onRetry={reloadJobs} title="Could not load deliveries" />
        )}
        {jobs.data && jobs.data.items.length === 0 && (
          <EmptyState
            icon={Send}
            title={state ? 'Nothing in this state' : 'No deliveries yet'}
            description={
              state
                ? 'Pick another state to see other deliveries.'
                : 'Give a hook a relay URL. Requests it captures are then sent on and show up here.'
            }
          />
        )}
        {jobs.data && jobs.data.items.length > 0 && (
          <>
            <div className="overflow-x-auto">
              <table className={`w-full min-w-[40rem] text-left text-sm transition-opacity ${refreshing ? 'opacity-60' : ''}`}>
                <caption className="sr-only">Deliveries</caption>
                <thead>
                  <tr className="border-b border-line text-[13px] text-mute">
                    <th scope="col" className="py-2.5 pr-3 pl-4 font-normal">State</th>
                    <th scope="col" className="px-3 py-2.5 font-normal">Request</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal md:table-cell">Hook</th>
                    <th scope="col" className="px-3 py-2.5 font-normal">Tries</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal sm:table-cell">Next try</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal lg:table-cell">Destination replied</th>
                    <th scope="col" className="py-2.5 pr-4 pl-3 text-right font-normal">Updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {jobs.data.items.map((job) => {
                    const href = `/hooks/${job.hook_id}/captures/${job.capture_id}`
                    return (
                      <tr
                        key={job.id}
                        onClick={() => navigate(href)}
                        className="cursor-pointer transition-colors hover:bg-raised/50"
                      >
                        <td className="py-3 pr-3 pl-4 whitespace-nowrap">
                          <JobStatusBadge job={job} />
                        </td>
                        <td className="px-3 py-3">
                          <span className="flex items-center gap-2.5">
                            <MethodBadge method={job.method} />
                            <Link
                              to={href}
                              onClick={(event) => event.stopPropagation()}
                              className="text-ink hover:text-accent-strong"
                            >
                              Request #{job.capture_id}
                            </Link>
                            <span className="text-[13px] text-mute">{TYPE_LABEL[job.job_type]}</span>
                          </span>
                        </td>
                        <td className="hidden max-w-40 truncate px-3 py-3 text-ink-soft md:table-cell">
                          {hookLabel({ name: job.hook_name })}
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap text-ink-soft tabular-nums">
                          {job.current_attempt} of {job.max_attempts}
                        </td>
                        <td className="hidden px-3 py-3 whitespace-nowrap text-mute sm:table-cell">
                          {job.status === 'pending' ? (
                            <Time value={job.next_attempt_at} />
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="hidden max-w-56 px-3 py-3 lg:table-cell">
                          {job.last_response_status_code || job.last_error ? (
                            <span className="block truncate text-[13px] text-mute" title={job.last_response_preview || job.last_error || ''}>
                              {job.last_response_status_code && (
                                <span className="font-mono text-ink-soft">{job.last_response_status_code}</span>
                              )}{' '}
                              {job.last_response_preview || job.last_error}
                            </span>
                          ) : (
                            <span className="text-mute">—</span>
                          )}
                        </td>
                        <td className="py-3 pr-4 pl-3 text-right whitespace-nowrap text-mute">
                          {job.can_retry ? (
                            <Button
                              size="sm"
                              onClick={(event) => {
                                event.stopPropagation()
                                setRetrying(job)
                              }}
                            >
                              <RotateCw className="size-3.5" aria-hidden="true" />
                              Retry
                            </Button>
                          ) : (
                            <Time value={job.updated_at} />
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <Pagination skip={skip} limit={PAGE_SIZE} total={jobs.data.total} onChange={setSkip} disabled={refreshing} />
          </>
        )}
      </section>
      <ConfirmDialog
        open={retrying !== null}
        onClose={() => setRetrying(null)}
        onConfirm={confirmRetry}
        title="Retry this delivery?"
        description={`Request #${retrying?.capture_id ?? ''} will be sent again to the hook's current relay URL as a new delivery. The failed attempts stay in the history. The destination may receive the event twice if an earlier try partly worked.`}
        confirmLabel="Retry delivery"
      />
    </>
  )
}
