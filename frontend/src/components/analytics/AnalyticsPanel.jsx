import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { getOverview } from '../../services/analyticsService'
import { useFetch } from '../../hooks/useFetch'
import { PRESETS, bucketLabel, localInputToIso, nowMs, validateRange } from '../../utils/dateRange'
import { formatRate } from '../../utils/analytics'
import { methodColor } from '../../utils/methods'
import Button from '../ui/Button'
import { TextField } from '../ui/Fields'
import { EmptyState, ErrorState } from '../ui/States'
import Time from '../ui/Time'

const AXIS = { stroke: '#8c9097', fontSize: 12 }
const GRID = '#2c2f35'
const ACCENT = '#e3aa43'
const TOOLTIP = {
  contentStyle: { background: '#24272c', border: '1px solid #3b3f47', borderRadius: 6, color: '#ebe8e1', fontSize: 13 },
  labelStyle: { color: '#bdbab2' },
}

function Stat({ label, value, hint }) {
  return (
    <div className="rounded-xl border border-line bg-panel px-4 py-3">
      <p className="text-sm text-mute">{label}</p>
      <p className="mt-1 text-2xl font-medium text-ink tabular-nums">{value}</p>
      {hint && <p className="mt-0.5 text-[13px] text-mute">{hint}</p>}
    </div>
  )
}

function Card({ title, children, className = '' }) {
  return (
    <section className={`rounded-xl border border-line bg-panel p-4 ${className}`}>
      <h3 className="mb-3 text-base font-medium text-ink">{title}</h3>
      {children}
    </section>
  )
}

/**
 * Statistics for a date range. Every number comes from one request to the
 * server, which computes it with SQL; nothing is added up in the browser.
 */
export default function AnalyticsPanel() {
  const [preset, setPreset] = useState('7d')
  const [custom, setCustom] = useState({ from: '', to: '' })
  const [applied, setApplied] = useState(null) // { start, end } for a custom range
  const [error, setError] = useState(null)
  // "Now" is fixed when a range is chosen, so re-rendering never changes the query.
  const [anchor, setAnchor] = useState(nowMs)

  const range = (() => {
    if (preset === 'custom' && applied) return applied
    const hours = PRESETS.find((p) => p.id === preset)?.hours ?? 168
    return { start: new Date(anchor - hours * 3_600_000).toISOString(), end: new Date(anchor).toISOString() }
  })()

  const query = useFetch((signal) => getOverview({ ...range, signal }), [range.start, range.end])
  const data = query.data

  function choosePreset(id) {
    setPreset(id)
    setAnchor(nowMs())
    setError(null)
  }

  function applyCustom(event) {
    event.preventDefault()
    const start = localInputToIso(custom.from)
    const end = localInputToIso(custom.to)
    const problem = validateRange(start, end)
    setError(problem)
    if (problem) return
    setApplied({ start, end })
    setPreset('custom')
  }

  const volume = data?.volume.map((p) => ({ ...p, label: bucketLabel(p.bucket, data.range.bucket) })) ?? []
  const noRequests = data && data.total_captures === 0

  return (
    <div className="mb-8 space-y-4" aria-label="Analytics">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div role="group" aria-label="Date range" className="flex flex-wrap gap-2">
          {PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              aria-pressed={preset === p.id}
              onClick={() => choosePreset(p.id)}
              className={`h-8 rounded-md border px-3 text-sm transition-colors ${
                preset === p.id ? 'border-accent/60 bg-accent/10 text-ink' : 'border-line text-mute hover:border-line-strong hover:text-ink'
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>
        <form onSubmit={applyCustom} className="flex flex-wrap items-end gap-2" aria-label="Custom date range">
          <TextField label="From" type="datetime-local" value={custom.from} onChange={(e) => setCustom({ ...custom, from: e.target.value })} />
          <TextField label="To" type="datetime-local" value={custom.to} onChange={(e) => setCustom({ ...custom, to: e.target.value })} />
          <Button type="submit" size="md">Apply range</Button>
        </form>
      </div>
      {error && <p role="alert" className="text-[13px] text-danger">{error}</p>}

      {query.error && !data && <ErrorState error={query.error} onRetry={query.reload} title="Could not load statistics" />}
      {query.loading && <p className="text-sm text-mute">Loading statistics…</p>}

      {data && (
        <div className={`space-y-4 transition-opacity ${query.refreshing ? 'opacity-60' : ''}`}>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Hooks" value={data.total_hooks} hint={`${data.active_hooks} active`} />
            <Stat label="Requests in range" value={data.total_captures} />
            <Stat
              label="Delivery success rate"
              value={formatRate(data.deliveries.success_rate)}
              hint={data.deliveries.success_rate === null ? 'No finished deliveries yet' : 'delivered ÷ (delivered + failed)'}
            />
            <Stat
              label="Deliveries"
              value={data.deliveries.completed + data.deliveries.failed + data.deliveries.pending}
              hint={`${data.deliveries.completed} delivered · ${data.deliveries.failed} failed · ${data.deliveries.pending} pending`}
            />
          </div>

          {noRequests ? (
            <section className="rounded-xl border border-line bg-panel">
              <EmptyState title="No requests in this range" description="Pick a longer range, or send a request to one of your hook URLs." />
            </section>
          ) : (
            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Requests over time" className="lg:col-span-2">
                <div className="h-56" role="img" aria-label="Line chart of requests over time">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={volume} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
                      <CartesianGrid stroke={GRID} vertical={false} />
                      <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={24} />
                      <YAxis tick={AXIS} tickLine={false} axisLine={false} allowDecimals={false} />
                      <Tooltip {...TOOLTIP} />
                      <Line type="monotone" dataKey="count" name="Requests" stroke={ACCENT} strokeWidth={2} dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </Card>

              <Card title="HTTP methods">
                <div className="h-56" role="img" aria-label="Bar chart of requests per HTTP method">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.methods} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
                      <CartesianGrid stroke={GRID} vertical={false} />
                      <XAxis dataKey="method" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} />
                      <YAxis tick={AXIS} tickLine={false} axisLine={false} allowDecimals={false} />
                      <Tooltip {...TOOLTIP} cursor={{ fill: 'rgba(255,255,255,0.04)' }} />
                      <Bar dataKey="count" name="Requests" radius={[3, 3, 0, 0]}>
                        {data.methods.map((m) => (
                          <Cell key={m.method} fill={methodColor(m.method)} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            </div>
          )}

          {/* The same numbers as text: readable by screen readers and easy to scan. */}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Most active hooks">
              {data.top_hooks.length === 0 ? (
                <p className="text-sm text-mute">No hook received a request in this range.</p>
              ) : (
                <ol className="divide-y divide-line">
                  {data.top_hooks.map((hook) => (
                    <li key={hook.hook_id} className="flex items-center justify-between gap-3 py-2 text-sm">
                      <Link to={`/hooks/${hook.hook_id}`} className="truncate text-ink hover:text-accent-strong">
                        {hook.name || `Hook #${hook.hook_id}`}
                      </Link>
                      <span className="text-mute tabular-nums">{hook.count} {hook.count === 1 ? 'request' : 'requests'}</span>
                    </li>
                  ))}
                </ol>
              )}
            </Card>

            <Card title="Recent failed deliveries">
              {data.recent_failures.length === 0 ? (
                <p className="text-sm text-mute">No failed deliveries in this range.</p>
              ) : (
                <ul className="divide-y divide-line">
                  {data.recent_failures.map((f) => (
                    <li key={f.job_id} className="py-2 text-sm">
                      <div className="flex items-center justify-between gap-3">
                        <Link to={`/hooks/${f.hook_id}/captures/${f.capture_id}`} className="truncate text-ink hover:text-accent-strong">
                          {f.method} · {f.hook_name || `Hook #${f.hook_id}`}
                        </Link>
                        <span className="shrink-0 text-[13px] text-mute"><Time value={f.failed_at} /></span>
                      </div>
                      <p className="truncate text-[13px] text-danger">
                        {f.last_response_status_code ? `Destination replied ${f.last_response_status_code}` : f.last_error || 'Failed'}
                        {` · ${f.attempts} ${f.attempts === 1 ? 'try' : 'tries'}`}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
              {data.recent_failures.length > 0 && (
                <Link to="/deliveries" className="mt-2 inline-block text-sm text-mute hover:text-ink">
                  Manage deliveries
                </Link>
              )}
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}
