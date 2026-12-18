import { useState } from 'react'
import PageHeader from '../components/PageHeader'
import Button from '../components/ui/Button'
import { TextField } from '../components/ui/Fields'
import { ErrorState } from '../components/ui/States'
import Time from '../components/ui/Time'
import { useFetch } from '../hooks/useFetch'
import { useToast } from '../hooks/useToast'
import { getRetention, setRetention } from '../services/retentionService'
import { describePolicy, parseDays } from '../utils/retention'

function RetentionForm({ retention, onSaved }) {
  const toast = useToast()
  const [text, setText] = useState(retention.own_days === null ? '' : String(retention.own_days))
  const [saving, setSaving] = useState(false)
  const [serverError, setServerError] = useState(null)
  const { value, error } = parseDays(text, retention.max_days)

  async function save(event) {
    event.preventDefault()
    if (error) return
    setSaving(true)
    setServerError(null)
    try {
      const updated = await setRetention(value)
      onSaved(updated)
      toast.success(updated.enabled ? 'Retention saved.' : 'Retention turned off.')
    } catch (caught) {
      setServerError(caught?.message ?? 'Could not save. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form onSubmit={save} className="space-y-4" aria-label="Retention">
      <TextField
        label="Delete requests older than (days)"
        value={text}
        onChange={(event) => setText(event.target.value)}
        inputMode="numeric"
        placeholder={retention.server_default_days ? `Server default: ${retention.server_default_days}` : 'Keep forever'}
        error={error || serverError}
        hint={`Leave empty to follow the server default. Up to ${retention.max_days} days.`}
        className="max-w-xs"
      />
      <Button type="submit" variant="primary" loading={saving} disabled={Boolean(error)}>
        Save retention
      </Button>
    </form>
  )
}

export default function SettingsPage() {
  const { data, error, loading, reload, refreshing } = useFetch((signal) => getRetention({ signal }), [])
  const [override, setOverride] = useState(null)
  const retention = override ?? data

  return (
    <>
      <PageHeader crumbs={[{ label: 'Settings' }]} onRefresh={reload} refreshing={refreshing} />
      <section className="max-w-2xl rounded-xl border border-line bg-panel p-5" aria-labelledby="retention-title">
        <h2 id="retention-title" className="text-base font-medium text-ink">Data retention</h2>
        {loading && <p className="mt-3 text-sm text-mute">Loading…</p>}
        {error && !retention && <ErrorState error={error} onRetry={reload} title="Could not load settings" />}
        {retention && (
          <div className="mt-3 space-y-5">
            <p className="text-sm text-ink-soft">{describePolicy(retention)}</p>
            <ul className="list-disc space-y-1 pl-5 text-[13px] text-mute">
              <li>A background worker does the cleanup, in small batches.</li>
              <li>A request is kept while any of its deliveries is waiting, being retried or was active inside the period.</li>
              <li>Deleting a request also deletes its delivery history. Hooks are never deleted.</li>
              {retention.last_run_at && (
                <li>
                  Last cleanup on the server: <Time value={retention.last_run_at} />
                  {retention.last_run_status === 'error' ? ' (it failed; it will try again)' : ''}.
                </li>
              )}
            </ul>
            <RetentionForm key={retention.own_days ?? 'default'} retention={retention} onSaved={setOverride} />
          </div>
        )}
      </section>
    </>
  )
}
