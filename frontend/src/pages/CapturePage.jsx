import { ArrowLeft } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import CaptureInspector from '../components/captures/CaptureInspector'
import PageHeader from '../components/PageHeader'
import { MethodBadge } from '../components/ui/Badges'
import { ErrorState, PageSpinner } from '../components/ui/States'
import { useFetch } from '../hooks/useFetch'
import { getCapture } from '../services/captureService'
import { getHook } from '../services/hookService'
import { formatDateTime, hookLabel, maskTokenInPath } from '../utils/format'

export default function CapturePage() {
  const { hookId, captureId } = useParams()

  const captureQuery = useFetch((signal) => getCapture(hookId, captureId, { signal }), [hookId, captureId])
  // Only used for the breadcrumb, so a failure here is not shown.
  const hookQuery = useFetch((signal) => getHook(hookId, { signal }), [hookId])

  const capture = captureQuery.data
  const hookCrumb = {
    label: hookQuery.data ? hookLabel(hookQuery.data) : 'Hook',
    to: `/hooks/${hookId}`,
  }
  const crumbs = [{ label: 'Hooks', to: '/hooks' }, hookCrumb, { label: `Request #${captureId}` }]

  if (captureQuery.error) {
    return (
      <>
        <PageHeader crumbs={crumbs} />
        <section className="rounded-xl border border-line bg-panel">
          <ErrorState
            error={captureQuery.error}
            title={captureQuery.error.status === 404 ? 'Request not found' : 'Could not load this request'}
            onRetry={captureQuery.error.status === 404 ? undefined : captureQuery.reload}
          />
          <p className="pb-8 text-center">
            <Link to={`/hooks/${hookId}`} className="inline-flex items-center gap-1.5 text-sm text-ink-soft hover:text-ink">
              <ArrowLeft className="size-4" aria-hidden="true" />
              Back to hook
            </Link>
          </p>
        </section>
      </>
    )
  }

  if (!capture) {
    return (
      <>
        <PageHeader crumbs={crumbs} />
        <PageSpinner label="Loading request" />
      </>
    )
  }

  return (
    <>
      <PageHeader crumbs={crumbs} />

      {/* Reads like the first line of a raw HTTP request. */}
      <section className="mb-5 rounded-xl border border-line bg-panel px-4 py-4 sm:px-5">
        <div className="flex flex-wrap items-center gap-3">
          <MethodBadge method={capture.method} />
          <code className="min-w-0 flex-1 font-mono text-[15px] break-all text-ink">
            {maskTokenInPath(capture.path)}
          </code>
        </div>
        <p className="mt-2.5 text-sm text-mute">
          Received {formatDateTime(capture.received_at)}
          {capture.ip_address && (
            <>
              {' '}from <span className="font-mono text-[13px] text-ink-soft">{capture.ip_address}</span>
            </>
          )}
        </p>
      </section>

      <CaptureInspector capture={capture} />
    </>
  )
}
