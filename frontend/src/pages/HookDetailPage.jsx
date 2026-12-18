import { ArrowLeft, Inbox, Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import CaptureTable from '../components/captures/CaptureTable'
import DeleteHookDialog from '../components/hooks/DeleteHookDialog'
import HookFormDialog from '../components/hooks/HookFormDialog'
import SigningSecretPanel from '../components/hooks/SigningSecretPanel'
import PageHeader from '../components/PageHeader'
import { StatusBadge } from '../components/ui/Badges'
import Button from '../components/ui/Button'
import CopyButton from '../components/ui/CopyButton'
import Pagination from '../components/ui/Pagination'
import { EmptyState, ErrorState, PageSpinner, RowsSkeleton } from '../components/ui/States'
import Time from '../components/ui/Time'
import { useFetch } from '../hooks/useFetch'
import { useNewIds } from '../hooks/useNewIds'
import { listCaptures } from '../services/captureService'
import { getHook } from '../services/hookService'
import { formatDateTime, hookLabel } from '../utils/format'

const PAGE_SIZE = 20

function Detail({ label, children }) {
  return (
    <div className="grid gap-1 py-2.5 sm:grid-cols-[8rem_1fr] sm:items-center sm:gap-3">
      <dt className="text-sm text-mute">{label}</dt>
      <dd className="min-w-0 text-sm text-ink">{children}</dd>
    </div>
  )
}

/** A command the user can paste to send a test request to this hook. */
function testCommand(url) {
  return `Invoke-RestMethod -Method Post -Uri "${url}" -ContentType "application/json" -Body '{"hello":"world"}'`
}

export default function HookDetailPage() {
  const { hookId } = useParams()
  const navigate = useNavigate()
  const [skip, setSkip] = useState(0)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(null)

  const hookQuery = useFetch((signal) => getHook(hookId, { signal }), [hookId])
  const capturesQuery = useFetch(
    (signal) => listCaptures(hookId, { skip, limit: PAGE_SIZE, signal }),
    [hookId, skip],
  )

  const hook = hookQuery.data
  const captures = capturesQuery.data
  const refreshing = hookQuery.refreshing || capturesQuery.refreshing

  // Rows that arrived since the last refresh glow once (only on the newest page).
  const freshIds = useNewIds(captures?.items.map((c) => c.id) ?? [], captures !== null && skip === 0)

  function reload() {
    hookQuery.reload()
    capturesQuery.reload()
  }

  if (hookQuery.error) {
    return (
      <>
        <PageHeader crumbs={[{ label: 'Hooks', to: '/hooks' }, { label: 'Hook' }]} />
        <section className="rounded-xl border border-line bg-panel">
          <ErrorState
            error={hookQuery.error}
            title={hookQuery.error.status === 404 ? 'Hook not found' : 'Could not load this hook'}
            onRetry={hookQuery.error.status === 404 ? undefined : hookQuery.reload}
          />
          <p className="pb-8 text-center">
            <Link to="/hooks" className="inline-flex items-center gap-1.5 text-sm text-ink-soft hover:text-ink">
              <ArrowLeft className="size-4" aria-hidden="true" />
              Back to hooks
            </Link>
          </p>
        </section>
      </>
    )
  }

  if (!hook) {
    return (
      <>
        <PageHeader crumbs={[{ label: 'Hooks', to: '/hooks' }, { label: 'Hook' }]} />
        <PageSpinner label="Loading hook" />
      </>
    )
  }

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Hooks', to: '/hooks' }, { label: hookLabel(hook) }]}
        onRefresh={reload}
        refreshing={refreshing}
      />

      <section className="rounded-xl border border-line bg-panel px-4 py-2 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div className="flex min-w-0 items-center gap-3">
            <h2 className="truncate text-lg font-medium text-ink">{hookLabel(hook)}</h2>
            <StatusBadge active={hook.is_active} />
          </div>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => setEditing(true)}>
              <Pencil className="size-3.5" aria-hidden="true" />
              Edit
            </Button>
            <Button size="sm" variant="danger" onClick={() => setDeleting(hook)}>
              <Trash2 className="size-3.5" aria-hidden="true" />
              Delete
            </Button>
          </div>
        </div>
        <dl className="divide-y divide-line border-t border-line">
          <Detail label="Webhook URL">
            <span className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <code className="min-w-0 flex-1 rounded border border-line bg-ground px-2.5 py-1.5 font-mono text-[13px] break-all">
                {hook.webhook_url}
              </code>
              <CopyButton text={hook.webhook_url} label="Copy URL" className="self-start" />
            </span>
          </Detail>
          <Detail label="Status">
            <span className="text-ink-soft">
              {hook.is_active ? 'Accepting requests' : 'Refusing requests (403) until reactivated'}
            </span>
          </Detail>
          <Detail label="Created">
            <span title={formatDateTime(hook.created_at)}>{formatDateTime(hook.created_at)}</span>
          </Detail>
          <Detail label="Relay">
            {hook.relay_url ? (
              <span className="block">
                <span className="block font-mono text-[13px] break-all text-ink">{hook.relay_url}</span>
                <span className="mt-0.5 block text-[13px] text-mute">
                  Every request is forwarded here after it is saved.
                </span>
              </span>
            ) : (
              <span className="text-ink-soft">
                Not configured. Requests are captured only. Add a relay URL with Edit to forward them.
              </span>
            )}
          </Detail>
        </dl>
      </section>

      <SigningSecretPanel hook={hook} onChanged={() => hookQuery.reload()} />

      <div className="mt-8 mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium text-ink">Captured requests</h2>
        {captures && captures.total > 0 && (
          <p className="text-sm text-mute tabular-nums">{captures.total} total</p>
        )}
      </div>

      <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-busy={capturesQuery.refreshing}>
        {capturesQuery.loading && <RowsSkeleton />}
        {capturesQuery.error && (
          <ErrorState
            error={capturesQuery.error}
            title="Could not load requests"
            onRetry={capturesQuery.reload}
          />
        )}
        {captures && captures.items.length === 0 && (
          <EmptyState
            icon={Inbox}
            title={skip > 0 ? 'No requests on this page' : 'Nothing captured yet'}
            description={
              skip > 0
                ? 'Go back to the first page.'
                : hook.signature_required
                  ? 'This hook requires a signature, so a plain test request is refused. Send a signed request (see the README), then press Refresh.'
                  : 'Send a request to the URL above, then press Refresh. For example, from PowerShell:'
            }
            action={skip > 0 ? <Button onClick={() => setSkip(0)}>Back to first page</Button> : undefined}
          >
            {skip === 0 && !hook.signature_required && (
              <div className="mt-4 w-full max-w-xl text-left">
                <pre className="overflow-x-auto rounded-md border border-line bg-ground p-3 font-mono text-[12.5px] leading-5 text-ink-soft">
                  {testCommand(hook.webhook_url)}
                </pre>
                <div className="mt-2 flex justify-end">
                  <CopyButton text={testCommand(hook.webhook_url)} label="Copy command" />
                </div>
              </div>
            )}
          </EmptyState>
        )}
        {captures && captures.items.length > 0 && (
          <>
            <div className={`transition-opacity ${capturesQuery.refreshing ? 'opacity-60' : ''}`}>
              <CaptureTable
                captures={captures.items}
                freshIds={freshIds}
                showDelivery={Boolean(hook.relay_url) || captures.items.some((c) => c.delivery_status)}
              />
            </div>
            <Pagination skip={skip} limit={PAGE_SIZE} total={captures.total} onChange={setSkip} disabled={capturesQuery.refreshing} />
          </>
        )}
      </section>

      {editing && (
        <HookFormDialog
          hook={hook}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false)
            hookQuery.reload()
          }}
        />
      )}
      <DeleteHookDialog hook={deleting} onClose={() => setDeleting(null)} onDeleted={() => navigate('/hooks')} />
    </>
  )
}
