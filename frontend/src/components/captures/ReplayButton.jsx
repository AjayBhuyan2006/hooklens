import { RotateCw, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useFetch } from '../../hooks/useFetch'
import { useToast } from '../../hooks/useToast'
import { getReplayPreview, listJobs, replayCapture } from '../../services/captureService'
import Button from '../ui/Button'
import Dialog from '../ui/Dialog'
import { ErrorState, RowsSkeleton } from '../ui/States'

// How long to watch for the first outcome. After that the Delivery tab keeps
// refreshing by itself, so a slow or retried delivery is not lost.
const MAX_WAIT_MS = 75_000

/**
 * Replay button with its confirmation dialog.
 *
 * Replaying sends the saved request to the destination again, which can make
 * the destination process the same event twice. So nothing is sent until the
 * person confirms, and the dialog says why that matters.
 *
 * A replay is a delivery job that a worker picks up, so after confirming we
 * watch the job:
 *
 *   onStarted(job)   the server queued the replay (the job is "pending")
 *   onFinished(job)  the job completed, failed permanently, or a retry was scheduled
 */
export default function ReplayButton({ hookId, captureId, onStarted, onFinished, pollIntervalMs = 1000 }) {
  const [open, setOpen] = useState(false)
  const toast = useToast()
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  // Watches the new job until something is decided, then reports it.
  async function watch(jobId) {
    const deadline = Date.now() + MAX_WAIT_MS
    while (alive.current && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, pollIntervalMs))
      if (!alive.current) return
      let jobs
      try {
        jobs = await listJobs(hookId, captureId)
      } catch {
        continue // a failed poll is not a failed replay; try again
      }
      const job = jobs.find((item) => item.id === jobId)
      if (!job) continue
      const last = job.attempts[job.attempts.length - 1]
      if (job.status === 'completed') {
        toast.success(`Replay delivered (HTTP ${last?.response_status_code ?? 200}).`)
      } else if (job.status === 'failed') {
        toast.error(`Replay failed permanently. ${last?.error_message ?? ''}`.trim())
      } else if (job.status === 'pending' && job.current_attempt > 0) {
        toast.info('The replay failed this time. HookLens will retry it automatically.')
      } else {
        continue // still waiting for a worker, or being sent
      }
      onFinished?.(job)
      return
    }
    if (alive.current) {
      toast.info('The replay is not finished yet. The Delivery tab shows where it stands.')
    }
  }

  async function handleReplay(headerOverrides) {
    const job = await replayCapture(hookId, captureId, headerOverrides)
    setOpen(false)
    toast.info('Replay queued.')
    onStarted?.(job)
    watch(job.id)
  }

  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        <RotateCw className="size-3.5" aria-hidden="true" />
        Replay
      </Button>
      {open && (
        <ReplayDialog
          hookId={hookId}
          captureId={captureId}
          onClose={() => setOpen(false)}
          onReplay={handleReplay}
        />
      )}
    </>
  )
}

function ReplayDialog({ hookId, captureId, onClose, onReplay }) {
  const { data: preview, error, loading, reload } = useFetch(
    (signal) => getReplayPreview(hookId, captureId, { signal }),
    [hookId, captureId],
  )
  const [values, setValues] = useState({})
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState(null)

  async function submit() {
    setBusy(true)
    setFailure(null)
    // Only headers the person filled in are sent; blank ones stay unavailable.
    const overrides = Object.fromEntries(Object.entries(values).filter(([, value]) => value !== ''))
    try {
      await onReplay(overrides)
    } catch (caught) {
      setFailure(caught?.message ?? 'Could not start the replay. Try again.')
      setBusy(false)
    }
  }

  const ready = Boolean(preview?.can_replay)

  return (
    <Dialog
      open
      onClose={onClose}
      busy={busy}
      size="lg"
      title="Replay this request?"
      description="Send the saved request to the relay URL again. The original sender is not contacted and nothing new is captured."
      footer={
        <>
          <Button onClick={onClose} disabled={busy} data-autofocus>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={busy} disabled={!ready}>
            Replay request
          </Button>
        </>
      }
    >
      {loading && <RowsSkeleton rows={2} />}
      {error && <ErrorState error={error} title="Could not check this request" onRetry={reload} />}
      {preview && !preview.can_replay && (
        <p role="note" className="rounded-md border border-line-strong bg-raised px-3 py-2.5 text-sm text-ink-soft">
          {preview.blocked_reason}
        </p>
      )}
      {ready && (
        <div className="space-y-4">
          <dl className="grid gap-0.5 text-sm sm:grid-cols-[6rem_1fr] sm:gap-x-3 sm:gap-y-1.5">
            <dt className="text-mute">Method</dt>
            <dd className="font-mono text-[13px] text-ink">{preview.method}</dd>
            <dt className="text-mute">Destination</dt>
            <dd className="font-mono text-[13px] break-all text-ink">{preview.destination_url}</dd>
          </dl>

          <div className="flex gap-3 rounded-md border border-accent/40 bg-accent/8 px-3 py-3">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden="true" />
            <div className="text-sm leading-5 text-ink-soft">
              <p className="font-medium text-ink">The destination may process this event twice.</p>
              <p className="mt-1">
                A replay can charge a payment again, send a second email or create a duplicate record.
                Only replay if the destination handles repeated events safely.
              </p>
            </div>
          </div>

          {preview.stored_secret_headers.length > 0 && (
            <p className="text-sm text-mute">
              Sent again from encrypted storage:{' '}
              <span className="font-mono text-[13px] text-ink-soft">
                {preview.stored_secret_headers.join(', ')}
              </span>
            </p>
          )}

          {preview.unavailable_headers.length > 0 && !preview.can_override_headers && (
            <p className="text-[13px] leading-5 text-mute">
              The server has no encryption key (RELAY_SECRET_KEY), so these headers cannot be added to a
              replay: {preview.unavailable_headers.join(', ')}.
            </p>
          )}

          {preview.unavailable_headers.length > 0 && preview.can_override_headers && (
            <fieldset className="space-y-3">
              <legend className="text-sm text-ink-soft">
                Headers whose original value is not available
              </legend>
              <p className="text-[13px] leading-5 text-mute">
                HookLens never kept these credentials, so they will not be sent. If the destination needs
                one, enter a value for this replay. It is kept encrypted only until the replay has finished.
              </p>
              {preview.unavailable_headers.map((name) => (
                <HeaderValueField
                  key={name}
                  name={name}
                  value={values[name] ?? ''}
                  disabled={busy}
                  onChange={(value) => setValues((current) => ({ ...current, [name]: value }))}
                />
              ))}
            </fieldset>
          )}
        </div>
      )}
      {failure && (
        <p role="alert" className="mt-4 rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
          {failure}
        </p>
      )}
    </Dialog>
  )
}

function HeaderValueField({ name, value, onChange, disabled }) {
  const id = `replay-header-${name}`
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block font-mono text-[13px] text-ink-soft">
        {name}
      </label>
      <input
        id={id}
        type="password"
        autoComplete="off"
        spellCheck={false}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        placeholder="Not sent unless you enter a value"
        className="h-9 w-full rounded-md border border-line-strong bg-ground px-3 font-mono text-[13px] text-ink placeholder:font-sans placeholder:text-mute/70 hover:border-mute/60 disabled:opacity-60"
      />
    </div>
  )
}
