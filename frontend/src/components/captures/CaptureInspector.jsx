import { Lock } from 'lucide-react'
import { useState } from 'react'
import { formatBytes, formatDateTime, maskTokenInPath } from '../../utils/format'
import { headersToText, queryParamsToText } from '../../utils/body'
import { MethodBadge } from '../ui/Badges'
import CopyButton from '../ui/CopyButton'
import { EmptyState } from '../ui/States'
import Tabs from '../ui/Tabs'
import CurlButton from '../requests/CurlButton'
import BodyView from './BodyView'
import DeliveryPanel from './DeliveryPanel'
import ReplayButton from './ReplayButton'

const REDACTED = '[REDACTED]'
const ID_PREFIX = 'inspector'

function Row({ label, children }) {
  return (
    <div className="grid gap-0.5 py-2.5 sm:grid-cols-[9rem_1fr] sm:gap-3">
      <dt className="text-sm text-mute">{label}</dt>
      <dd className="min-w-0 text-sm break-words text-ink">{children}</dd>
    </div>
  )
}

function Overview({ capture }) {
  const headerCount = Object.keys(capture.headers).length
  const queryCount = Object.values(capture.query_params).reduce((sum, v) => sum + v.length, 0)
  return (
    <dl className="divide-y divide-line">
      <Row label="Method">
        <MethodBadge method={capture.method} />
      </Row>
      <Row label="Path">
        <span className="font-mono text-[13px]">{maskTokenInPath(capture.path)}</span>
      </Row>
      <Row label="Received">{formatDateTime(capture.received_at)}</Row>
      <Row label="Sender IP">
        <span className="font-mono text-[13px]">{capture.ip_address || '—'}</span>
      </Row>
      <Row label="Content type">
        {capture.content_type ? (
          <span className="font-mono text-[13px]">{capture.content_type}</span>
        ) : (
          <span className="text-mute">Not sent</span>
        )}
      </Row>
      {capture.event_name && <Row label="Event">{capture.event_name}</Row>}
      <Row label="Body size">{formatBytes(capture.body_size)}</Row>
      <Row label="Headers">{headerCount}</Row>
      <Row label="Query parameters">{queryCount}</Row>
    </dl>
  )
}

function Headers({ headers }) {
  const entries = Object.entries(headers).sort(([a], [b]) => a.localeCompare(b))
  if (entries.length === 0) {
    return <EmptyState title="No headers" description="This request carried no headers." />
  }
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-mute">
          Values of sensitive headers (such as Authorization) are never stored.
        </p>
        <CopyButton text={() => headersToText(headers)} label="Copy headers" />
      </div>
      <div className="overflow-hidden rounded-md border border-line">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Request headers</caption>
          <tbody className="divide-y divide-line">
            {entries.map(([name, value]) => (
              <tr key={name} className="align-top">
                <th
                  scope="row"
                  className="w-2/5 max-w-[14rem] px-3 py-2 font-mono text-[13px] font-normal break-all text-ink-soft sm:w-1/3"
                >
                  {name}
                </th>
                <td className="px-3 py-2 font-mono text-[13px] break-all">
                  {value === REDACTED ? (
                    <span className="inline-flex items-center gap-1.5 text-mute">
                      <Lock className="size-3" aria-hidden="true" />
                      redacted
                    </span>
                  ) : (
                    value
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function QueryParams({ queryParams }) {
  const entries = Object.entries(queryParams)
  if (entries.length === 0) {
    return (
      <EmptyState
        title="No query parameters"
        description="The URL had nothing after the “?”."
      />
    )
  }
  return (
    <div className="space-y-3">
      <div className="flex justify-end">
        <CopyButton text={() => queryParamsToText(queryParams)} label="Copy parameters" />
      </div>
      <div className="overflow-hidden rounded-md border border-line">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Query parameters</caption>
          <tbody className="divide-y divide-line">
            {entries.map(([name, values]) => (
              <tr key={name} className="align-top">
                <th
                  scope="row"
                  className="w-2/5 px-3 py-2 font-mono text-[13px] font-normal break-all text-ink-soft sm:w-1/3"
                >
                  {name}
                </th>
                <td className="px-3 py-2 font-mono text-[13px] break-all">
                  {values.map((value, index) => (
                    <div key={index}>{value === '' ? <span className="text-mute">(empty)</span> : value}</div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/** The tabs and the Replay button for one captured request. Receives the full CaptureDetail. */
export default function CaptureInspector({ capture }) {
  const [tab, setTab] = useState('overview')
  // Bumped when a replay starts or finishes, so the Delivery tab reloads.
  const [deliveryVersion, setDeliveryVersion] = useState(0)
  const refreshDeliveries = () => setDeliveryVersion((version) => version + 1)

  const queryCount = Object.keys(capture.query_params).length
  const tabs = [
    { id: 'overview', label: 'Overview' },
    { id: 'headers', label: 'Headers', count: Object.keys(capture.headers).length },
    { id: 'query', label: 'Query params', count: queryCount },
    { id: 'body', label: 'Body' },
    { id: 'curl', label: 'cURL' },
    { id: 'delivery', label: 'Delivery' },
  ]

  return (
    <section className="rounded-xl border border-line bg-panel">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-4 py-3 sm:px-5">
        <p className="text-sm text-mute">Send this request to the relay URL again.</p>
        <ReplayButton
          hookId={capture.hook_id}
          captureId={capture.id}
          onStarted={() => {
            setTab('delivery')
            refreshDeliveries()
          }}
          onFinished={refreshDeliveries}
        />
      </div>
      <div className="px-4 pt-2 sm:px-5">
        <Tabs tabs={tabs} value={tab} onChange={setTab} idPrefix={ID_PREFIX} label="Request details" />
      </div>
      <div
        role="tabpanel"
        id={`${ID_PREFIX}-panel-${tab}`}
        aria-labelledby={`${ID_PREFIX}-tab-${tab}`}
        tabIndex={0}
        className="p-4 outline-offset-[-2px] sm:p-5"
      >
        {tab === 'overview' && <Overview capture={capture} />}
        {tab === 'headers' && <Headers headers={capture.headers} />}
        {tab === 'query' && <QueryParams queryParams={capture.query_params} />}
        {tab === 'body' && <BodyView capture={capture} />}
        {tab === 'curl' && <CurlButton hookId={capture.hook_id} captureId={capture.id} />}
        {tab === 'delivery' && (
          <DeliveryPanel hookId={capture.hook_id} captureId={capture.id} refreshKey={deliveryVersion} />
        )}
      </div>
    </section>
  )
}
