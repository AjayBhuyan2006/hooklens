import { Pencil, Plus, Search, Trash2, Webhook } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import DeleteHookDialog from '../components/hooks/DeleteHookDialog'
import HookFormDialog from '../components/hooks/HookFormDialog'
import PageHeader from '../components/PageHeader'
import Button from '../components/ui/Button'
import CopyButton from '../components/ui/CopyButton'
import { StatusBadge } from '../components/ui/Badges'
import { SelectField, TextField } from '../components/ui/Fields'
import Pagination from '../components/ui/Pagination'
import { EmptyState, ErrorState, RowsSkeleton } from '../components/ui/States'
import Time from '../components/ui/Time'
import { useFetch } from '../hooks/useFetch'
import { listHooks } from '../services/hookService'
import { hookLabel, shortWebhookUrl } from '../utils/format'

const PAGE_SIZE = 20

const STATUS_OPTIONS = [
  { value: '', label: 'Active and inactive' },
  { value: 'true', label: 'Active only' },
  { value: 'false', label: 'Inactive only' },
]
const SORT_OPTIONS = [
  { value: 'created_desc', label: 'Newest first' },
  { value: 'created_asc', label: 'Oldest first' },
]
const RELAY_LABEL = {
  not_configured: { text: 'No relay', style: 'text-mute' },
  active: { text: 'Relaying', style: 'text-ink-soft' },
  paused: { text: 'Relay paused', style: 'text-mute' },
}

export default function HooksPage() {
  const navigate = useNavigate()
  const [skip, setSkip] = useState(0)
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState('created_desc')
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState(null)
  const [deleting, setDeleting] = useState(null)

  const { data, error, loading, refreshing, reload } = useFetch(
    (signal) =>
      listHooks({
        skip,
        limit: PAGE_SIZE,
        q: query,
        active: status === '' ? undefined : status === 'true',
        sort,
        signal,
      }),
    [skip, query, status, sort],
  )
  const filtering = query !== '' || status !== ''

  function submitSearch(event) {
    event.preventDefault()
    setSkip(0)
    setQuery(search.trim())
  }

  function resetFilters() {
    setSearch('')
    setQuery('')
    setStatus('')
    setSort('created_desc')
    setSkip(0)
  }

  function handleDeleted() {
    const onlyRowOnPage = data.items.length === 1 && skip > 0
    setDeleting(null)
    if (onlyRowOnPage) setSkip(Math.max(0, skip - PAGE_SIZE)) // the page is gone; go back one
    else reload()
  }

  return (
    <>
      <PageHeader crumbs={[{ label: 'Hooks' }]} onRefresh={reload} refreshing={refreshing} />

      <div className="mb-5 flex items-center justify-between gap-4">
        <p className="max-w-lg text-sm text-mute">
          Each hook has its own URL. Send requests to it and they show up here.
        </p>
        <Button variant="primary" onClick={() => setCreating(true)}>
          <Plus className="size-4" aria-hidden="true" />
          New hook
        </Button>
      </div>

      <form onSubmit={submitSearch} aria-label="Search hooks" className="mb-4 flex flex-wrap items-end gap-3">
        <TextField
          label="Search by name"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          maxLength={100}
          className="w-56"
        />
        <SelectField
          label="Status"
          value={status}
          onChange={(event) => {
            setStatus(event.target.value)
            setSkip(0)
          }}
          options={STATUS_OPTIONS}
          className="w-44"
        />
        <SelectField
          label="Sort"
          value={sort}
          onChange={(event) => {
            setSort(event.target.value)
            setSkip(0)
          }}
          options={SORT_OPTIONS}
          className="w-36"
        />
        <Button type="submit">
          <Search className="size-4" aria-hidden="true" />
          Search
        </Button>
        {(filtering || search) && <Button onClick={resetFilters}>Reset</Button>}
      </form>

      <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-busy={refreshing}>
        {loading && <RowsSkeleton />}
        {error && <ErrorState error={error} onRetry={reload} title="Could not load hooks" />}
        {data && data.items.length === 0 && filtering && (
          <EmptyState
            icon={Webhook}
            title="No hook matches"
            description="Change the search or reset the filters."
            action={<Button onClick={resetFilters}>Reset</Button>}
          />
        )}
        {data && data.items.length === 0 && !filtering && (
          <EmptyState
            icon={Webhook}
            title="No hooks yet"
            description="Create a hook to get a URL that captures every request sent to it."
            action={
              <Button variant="primary" onClick={() => setCreating(true)}>
                <Plus className="size-4" aria-hidden="true" />
                Create your first hook
              </Button>
            }
          />
        )}
        {data && data.items.length > 0 && (
          <>
            <div className="overflow-x-auto">
              <table className={`w-full min-w-[30rem] text-left text-sm transition-opacity ${refreshing ? 'opacity-60' : ''}`}>
                <thead>
                  <tr className="border-b border-line text-[13px] text-mute">
                    <th scope="col" className="py-2.5 pr-3 pl-4 font-normal">Name</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal md:table-cell">Webhook URL</th>
                    <th scope="col" className="px-3 py-2.5 font-normal">Status</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal lg:table-cell">Relay</th>
                    <th scope="col" className="hidden px-3 py-2.5 text-right font-normal sm:table-cell">Requests</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal lg:table-cell">Last request</th>
                    <th scope="col" className="hidden px-3 py-2.5 font-normal sm:table-cell">Created</th>
                    <th scope="col" className="py-2.5 pr-4 pl-3 text-right font-normal">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {data.items.map((hook) => (
                    <tr
                      key={hook.id}
                      onClick={() => navigate(`/hooks/${hook.id}`)}
                      className="cursor-pointer transition-colors hover:bg-raised/50"
                    >
                      <td className="max-w-0 py-3 pr-3 pl-4">
                        <Link
                          to={`/hooks/${hook.id}`}
                          onClick={(event) => event.stopPropagation()}
                          className="block truncate font-medium text-ink hover:text-accent-strong"
                        >
                          {hookLabel(hook)}
                        </Link>
                      </td>
                      <td className="hidden px-3 py-3 md:table-cell">
                        <span className="flex items-center gap-1">
                          <span className="font-mono text-[13px] text-mute">
                            {shortWebhookUrl(hook.webhook_url)}
                          </span>
                          <CopyButton
                            iconOnly
                            variant="ghost"
                            text={hook.webhook_url}
                            label={`Copy webhook URL for ${hookLabel(hook)}`}
                          />
                        </span>
                      </td>
                      <td className="px-3 py-3">
                        <StatusBadge active={hook.is_active} />
                      </td>
                      <td className={`hidden px-3 py-3 text-sm whitespace-nowrap lg:table-cell ${RELAY_LABEL[hook.relay_status]?.style ?? 'text-mute'}`}>
                        {RELAY_LABEL[hook.relay_status]?.text ?? '—'}
                      </td>
                      <td className="hidden px-3 py-3 text-right text-ink-soft tabular-nums sm:table-cell">
                        {hook.capture_count ?? 0}
                      </td>
                      <td className="hidden px-3 py-3 whitespace-nowrap text-mute lg:table-cell">
                        {hook.last_capture_at ? <Time value={hook.last_capture_at} /> : 'Never'}
                      </td>
                      <td className="hidden px-3 py-3 whitespace-nowrap text-mute sm:table-cell">
                        <Time value={hook.created_at} />
                      </td>
                      <td className="py-2 pr-3 pl-3">
                        <span className="flex justify-end gap-0.5">
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Edit ${hookLabel(hook)}`}
                            title="Edit"
                            onClick={(event) => {
                              event.stopPropagation()
                              setEditing(hook)
                            }}
                          >
                            <Pencil className="size-4" aria-hidden="true" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Delete ${hookLabel(hook)}`}
                            title="Delete"
                            className="hover:!text-danger"
                            onClick={(event) => {
                              event.stopPropagation()
                              setDeleting(hook)
                            }}
                          >
                            <Trash2 className="size-4" aria-hidden="true" />
                          </Button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination skip={skip} limit={PAGE_SIZE} total={data.total} onChange={setSkip} disabled={refreshing} />
          </>
        )}
      </section>

      {creating && (
        <HookFormDialog
          onClose={() => setCreating(false)}
          onSaved={(hook) => {
            setCreating(false)
            navigate(`/hooks/${hook.id}`)
          }}
        />
      )}
      {editing && (
        <HookFormDialog
          hook={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            reload()
          }}
        />
      )}
      <DeleteHookDialog hook={deleting} onClose={() => setDeleting(null)} onDeleted={handleDeleted} />
    </>
  )
}
