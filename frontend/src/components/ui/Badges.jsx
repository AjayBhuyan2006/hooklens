import { jobState } from '../../utils/jobs'

// Full class names are written out so Tailwind can find them at build time.
const METHOD_STYLES = {
  GET: 'bg-m-get/12 text-m-get',
  POST: 'bg-m-post/12 text-m-post',
  PUT: 'bg-m-put/12 text-m-put',
  PATCH: 'bg-m-patch/12 text-m-patch',
  DELETE: 'bg-m-delete/12 text-m-delete',
}
const METHOD_OTHER = 'bg-m-other/12 text-m-other'

export function MethodBadge({ method }) {
  return (
    <span
      className={`inline-flex min-w-[3.75rem] justify-center rounded px-1.5 py-0.5 font-mono text-xs font-medium ${METHOD_STYLES[method] ?? METHOD_OTHER}`}
    >
      {method}
    </span>
  )
}

export function StatusBadge({ active }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 text-sm ${active ? 'text-ink-soft' : 'text-mute'}`}
    >
      <span
        aria-hidden="true"
        className={`size-1.5 rounded-full ${active ? 'bg-success' : 'bg-mute/60'}`}
      />
      {active ? 'Active' : 'Inactive'}
    </span>
  )
}

// Words the person sees for each delivery status the API can report.
const DELIVERY = {
  pending: { label: 'Waiting', dot: 'bg-mute/60', text: 'text-mute' },
  processing: { label: 'Sending', dot: 'bg-accent animate-pulse', text: 'text-accent' },
  retrying: { label: 'Retry scheduled', dot: 'bg-accent', text: 'text-accent' },
  success: { label: 'Delivered', dot: 'bg-success', text: 'text-ink-soft' },
  failed: { label: 'Failed', dot: 'bg-danger', text: 'text-danger' },
}

/** Relay status of a request. Renders nothing useful ("—") when it was not relayed. */
export function DeliveryBadge({ status }) {
  const style = DELIVERY[status]
  if (!style) return <span className="text-mute">—</span>
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm ${style.text}`}>
      <span aria-hidden="true" className={`size-1.5 rounded-full ${style.dot}`} />
      {style.label}
    </span>
  )
}

const JOB_STATE = {
  waiting: { label: 'Waiting', dot: 'bg-mute/60', text: 'text-mute' },
  retrying: { label: 'Retry scheduled', dot: 'bg-accent', text: 'text-accent' },
  processing: { label: 'Sending', dot: 'bg-accent animate-pulse', text: 'text-accent' },
  completed: { label: 'Delivered', dot: 'bg-success', text: 'text-ink-soft' },
  failed: { label: 'Failed permanently', dot: 'bg-danger', text: 'text-danger' },
}

export function JobStatusBadge({ job }) {
  const style = JOB_STATE[jobState(job)]
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm ${style.text}`}>
      <span aria-hidden="true" className={`size-1.5 rounded-full ${style.dot}`} />
      {style.label}
    </span>
  )
}
