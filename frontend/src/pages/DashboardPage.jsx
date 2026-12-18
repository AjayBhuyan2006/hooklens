import { Inbox, Plus, Webhook } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import CaptureTable from '../components/captures/CaptureTable'
import HookFormDialog from '../components/hooks/HookFormDialog'
import PageHeader from '../components/PageHeader'
import { StatusBadge } from '../components/ui/Badges'
import Button from '../components/ui/Button'
import { EmptyState, ErrorState, RowsSkeleton } from '../components/ui/States'
import Time from '../components/ui/Time'
import { useFetch } from '../hooks/useFetch'
import { useNewIds } from '../hooks/useNewIds'
import { listRecentCaptures } from '../services/captureService'
import { listHooks } from '../services/hookService'
import { hookLabel } from '../utils/format'

// The charting library is large, so it is only downloaded when the overview opens.
const AnalyticsPanel = lazy(() => import('../components/analytics/AnalyticsPanel'))

export default function DashboardPage() {
  const navigate = useNavigate()
  const [creating, setCreating] = useState(false)

  const hooksQuery = useFetch((signal) => listHooks({ limit: 5, signal }), [])
  const capturesQuery = useFetch((signal) => listRecentCaptures({ limit: 8, signal }), [])

  const hooks = hooksQuery.data
  const captures = capturesQuery.data
  const refreshing = hooksQuery.refreshing || capturesQuery.refreshing
  const freshIds = useNewIds(captures?.items.map((c) => c.id) ?? [], captures !== null)

  function reload() {
    hooksQuery.reload()
    capturesQuery.reload()
  }

  return (
    <>
      <PageHeader crumbs={[{ label: 'Overview' }]} onRefresh={reload} refreshing={refreshing} />

      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <p className="max-w-lg text-sm text-mute">
          What your hooks received and how deliveries went. Numbers come straight from the database.
        </p>
        <Button variant="primary" onClick={() => setCreating(true)}>
          <Plus className="size-4" aria-hidden="true" />
          New hook
        </Button>
      </div>

      <Suspense fallback={<p className="mb-8 text-sm text-mute">Loading statistics…</p>}>
        <AnalyticsPanel />
      </Suspense>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <section aria-labelledby="latest-requests">
          <div className="mb-3 flex items-baseline justify-between">
            <h2 id="latest-requests" className="text-base font-medium text-ink">
              Latest requests
            </h2>
            <Link to="/requests" className="text-sm text-mute hover:text-ink">
              Search all requests
            </Link>
          </div>
          <div className="overflow-hidden rounded-xl border border-line bg-panel">
            {capturesQuery.loading && <RowsSkeleton rows={4} />}
            {capturesQuery.error && (
              <ErrorState error={capturesQuery.error} title="Could not load requests" onRetry={capturesQuery.reload} />
            )}
            {captures && captures.items.length === 0 && (
              <EmptyState
                icon={Inbox}
                title="No requests yet"
                description={
                  hooks && hooks.total === 0
                    ? 'Create a hook, then send a request to its URL.'
                    : 'Send a request to one of your hook URLs, then press Refresh.'
                }
              />
            )}
            {captures && captures.items.length > 0 && (
              <div className={`transition-opacity ${capturesQuery.refreshing ? 'opacity-60' : ''}`}>
                <CaptureTable captures={captures.items} freshIds={freshIds} showHook />
              </div>
            )}
          </div>
        </section>

        <section aria-labelledby="recent-hooks">
          <div className="mb-3 flex items-baseline justify-between">
            <h2 id="recent-hooks" className="text-base font-medium text-ink">
              Recent hooks
            </h2>
            {hooks && hooks.total > 0 && (
              <Link to="/hooks" className="text-sm text-mute hover:text-ink">
                View all
              </Link>
            )}
          </div>
          <div className="overflow-hidden rounded-xl border border-line bg-panel">
            {hooksQuery.loading && <RowsSkeleton rows={3} />}
            {hooksQuery.error && (
              <ErrorState error={hooksQuery.error} title="Could not load hooks" onRetry={hooksQuery.reload} />
            )}
            {hooks && hooks.items.length === 0 && (
              <EmptyState
                icon={Webhook}
                title="No hooks yet"
                description="A hook is a URL that records everything sent to it."
                action={
                  <Button variant="primary" onClick={() => setCreating(true)}>
                    Create your first hook
                  </Button>
                }
              />
            )}
            {hooks && hooks.items.length > 0 && (
              <ul className={`divide-y divide-line transition-opacity ${hooksQuery.refreshing ? 'opacity-60' : ''}`}>
                {hooks.items.map((hook) => (
                  <li key={hook.id}>
                    <Link
                      to={`/hooks/${hook.id}`}
                      className="flex items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-raised/50"
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-sm text-ink">{hookLabel(hook)}</span>
                        <span className="block text-[13px] text-mute">
                          Created <Time value={hook.created_at} />
                        </span>
                      </span>
                      <StatusBadge active={hook.is_active} />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {creating && (
        <HookFormDialog
          onClose={() => setCreating(false)}
          onSaved={(hook) => {
            setCreating(false)
            navigate(`/hooks/${hook.id}`)
          }}
        />
      )}
    </>
  )
}
