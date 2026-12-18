import { Inbox, Search, X } from 'lucide-react'
import { useState } from 'react'
import CaptureTable from '../components/captures/CaptureTable'
import PageHeader from '../components/PageHeader'
import Button from '../components/ui/Button'
import { SelectField, TextField } from '../components/ui/Fields'
import Pagination from '../components/ui/Pagination'
import { EmptyState, ErrorState, RowsSkeleton } from '../components/ui/States'
import { useFetch } from '../hooks/useFetch'
import { searchCaptures } from '../services/captureService'
import { listHooks } from '../services/hookService'
import { localInputToIso } from '../utils/dateRange'
import { validateFilters } from '../utils/requestFilters'

const PAGE_SIZE = 20
const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

const EMPTY = {
  hookId: '',
  methods: [],
  path: '',
  ip: '',
  contentType: '',
  event: '',
  deliveryStatus: '',
  responseStatus: '',
  from: '', // datetime-local text
  to: '',
  sort: 'received_desc',
}

const DELIVERY_OPTIONS = [
  { value: '', label: 'Any' },
  { value: 'success', label: 'Delivered' },
  { value: 'failed', label: 'Failed permanently' },
  { value: 'pending', label: 'Waiting' },
  { value: 'retrying', label: 'Retry scheduled' },
  { value: 'processing', label: 'Sending' },
  { value: 'none', label: 'Not relayed' },
]

const SORT_OPTIONS = [
  { value: 'received_desc', label: 'Newest first' },
  { value: 'received_asc', label: 'Oldest first' },
]

function toApiFilters(applied) {
  return {
    hookId: applied.hookId,
    methods: applied.methods,
    path: applied.path,
    ip: applied.ip,
    contentType: applied.contentType,
    event: applied.event,
    deliveryStatus: applied.deliveryStatus,
    responseStatus: applied.responseStatus,
    receivedFrom: localInputToIso(applied.from),
    receivedTo: localInputToIso(applied.to),
    sort: applied.sort,
  }
}

function activeCount(applied) {
  return Object.entries(applied).filter(([key, value]) => {
    if (key === 'sort') return false
    return Array.isArray(value) ? value.length > 0 : value !== ''
  }).length
}

export default function RequestsPage() {
  const [draft, setDraft] = useState(EMPTY)
  const [applied, setApplied] = useState(EMPTY)
  const [skip, setSkip] = useState(0)
  const [errors, setErrors] = useState({})

  const hooks = useFetch((signal) => listHooks({ limit: 100, signal }), [])
  const results = useFetch(
    (signal) => searchCaptures(toApiFilters(applied), { skip, limit: PAGE_SIZE, signal }),
    [applied, skip],
  )

  const set = (key) => (event) => setDraft((current) => ({ ...current, [key]: event.target.value }))

  function toggleMethod(method) {
    setDraft((current) => ({
      ...current,
      methods: current.methods.includes(method)
        ? current.methods.filter((m) => m !== method)
        : [...current.methods, method],
    }))
  }

  function apply(event) {
    event.preventDefault()
    const found = validateFilters(draft)
    setErrors(found)
    if (Object.keys(found).length > 0) return
    setSkip(0)
    setApplied(draft)
  }

  function reset() {
    setDraft(EMPTY)
    setApplied(EMPTY)
    setErrors({})
    setSkip(0)
  }

  // Sorting applies at once: there is nothing to type.
  function changeSort(event) {
    const sort = event.target.value
    setDraft((current) => ({ ...current, sort }))
    setApplied((current) => ({ ...current, sort }))
    setSkip(0)
  }

  const filtersOn = activeCount(applied)
  const data = results.data
  const hookOptions = [
    { value: '', label: 'All hooks' },
    ...(hooks.data?.items ?? []).map((hook) => ({ value: String(hook.id), label: hook.name || `Hook #${hook.id}` })),
  ]

  return (
    <>
      <PageHeader crumbs={[{ label: 'Requests' }]} onRefresh={results.reload} refreshing={results.refreshing} />

      <form onSubmit={apply} className="mb-5 rounded-xl border border-line bg-panel p-4" aria-label="Search requests">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SelectField label="Hook" value={draft.hookId} onChange={set('hookId')} options={hookOptions} />
          <TextField label="Path contains" value={draft.path} onChange={set('path')} maxLength={200} />
          <TextField label="Sender IP" value={draft.ip} onChange={set('ip')} placeholder="203.0.113.7" maxLength={45} />
          <TextField label="Content type" value={draft.contentType} onChange={set('contentType')} placeholder="application/json" maxLength={255} />
          <TextField label="Event name" value={draft.event} onChange={set('event')} placeholder="push, invoice.paid" maxLength={100} />
          <SelectField label="Delivery status" value={draft.deliveryStatus} onChange={set('deliveryStatus')} options={DELIVERY_OPTIONS} />
          <TextField
            label="Destination replied with"
            value={draft.responseStatus}
            onChange={set('responseStatus')}
            inputMode="numeric"
            placeholder="500"
            error={errors.responseStatus}
            maxLength={3}
          />
          <div className="hidden lg:block" />
          <TextField label="Received from" type="datetime-local" value={draft.from} onChange={set('from')} error={errors.from} />
          <TextField label="Received to" type="datetime-local" value={draft.to} onChange={set('to')} />
        </div>

        <fieldset className="mt-4">
          <legend className="mb-1.5 text-sm font-medium text-ink-soft">Method</legend>
          <div className="flex flex-wrap gap-2">
            {METHODS.map((method) => {
              const on = draft.methods.includes(method)
              return (
                <button
                  key={method}
                  type="button"
                  aria-pressed={on}
                  onClick={() => toggleMethod(method)}
                  className={`h-8 rounded-md border px-3 font-mono text-[13px] transition-colors ${
                    on ? 'border-accent/60 bg-accent/10 text-ink' : 'border-line text-mute hover:border-line-strong hover:text-ink'
                  }`}
                >
                  {method}
                </button>
              )
            })}
          </div>
        </fieldset>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary">
            <Search className="size-4" aria-hidden="true" />
            Search
          </Button>
          <Button onClick={reset} disabled={filtersOn === 0 && activeCount(draft) === 0}>
            <X className="size-4" aria-hidden="true" />
            Reset filters
          </Button>
          <div className="ml-auto w-40">
            <SelectField label="Sort" value={applied.sort} onChange={changeSort} options={SORT_OPTIONS} />
          </div>
        </div>
      </form>

      <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-busy={results.refreshing}>
        {results.loading && <RowsSkeleton />}
        {results.error && <ErrorState error={results.error} onRetry={results.reload} title="Could not search requests" />}
        {data && data.items.length === 0 && (
          <EmptyState
            icon={Inbox}
            title={filtersOn ? 'No request matches these filters' : 'No requests yet'}
            description={
              filtersOn
                ? 'Loosen a filter or reset them all.'
                : 'Send a request to one of your hook URLs and it appears here.'
            }
            action={filtersOn ? <Button onClick={reset}>Reset filters</Button> : null}
          />
        )}
        {data && data.items.length > 0 && (
          <>
            <div className={`transition-opacity ${results.refreshing ? 'opacity-60' : ''}`}>
              <CaptureTable captures={data.items} showHook showDelivery />
            </div>
            <Pagination skip={skip} limit={PAGE_SIZE} total={data.total} onChange={setSkip} disabled={results.refreshing} />
          </>
        )}
      </section>
    </>
  )
}
