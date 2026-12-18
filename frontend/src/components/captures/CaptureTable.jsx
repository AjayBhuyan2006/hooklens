import { Link, useNavigate } from 'react-router-dom'
import { maskTokenInPath, mimeType } from '../../utils/format'
import { methodColor } from '../../utils/methods'
import { DeliveryBadge, MethodBadge } from '../ui/Badges'
import Time from '../ui/Time'

/**
 * Captured requests as a table. A row is clickable (and keyboard reachable
 * through its link) and opens the inspector. `freshIds` rows glow once.
 *
 * `showHook` adds a column naming the hook; used on the overview, where the
 * rows come from every hook. `showDelivery` adds the relay status column.
 */
export default function CaptureTable({ captures, freshIds, showHook = false, showDelivery = false }) {
  const navigate = useNavigate()
  // The overview already spends width on the hook column, so Type needs a wider screen there.
  const typeColumn = showHook ? 'xl:table-cell' : 'lg:table-cell'

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-line text-[13px] text-mute">
            <th scope="col" className="py-2.5 pr-3 pl-4 font-normal">Method</th>
            <th scope="col" className="px-3 py-2.5 font-normal">Path</th>
            {showHook && <th scope="col" className="hidden px-3 py-2.5 font-normal md:table-cell">Hook</th>}
            <th scope="col" className={`hidden px-3 py-2.5 font-normal ${typeColumn}`}>Type</th>
            <th scope="col" className="hidden px-3 py-2.5 font-normal sm:table-cell">From</th>
            {showDelivery && <th scope="col" className="px-3 py-2.5 font-normal">Relay</th>}
            <th scope="col" className="py-2.5 pr-4 pl-3 text-right font-normal">Received</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {captures.map((capture) => {
            const href = `/hooks/${capture.hook_id}/captures/${capture.id}`
            return (
              <tr
                key={capture.id}
                onClick={() => navigate(href)}
                className={`group cursor-pointer transition-colors hover:bg-raised/50 ${
                  freshIds?.has(capture.id) ? 'animate-row-new' : ''
                }`}
                style={{ boxShadow: `inset 3px 0 0 ${methodColor(capture.method)}` }}
              >
                <td className="py-3 pr-3 pl-4">
                  <MethodBadge method={capture.method} />
                </td>
                <td className="w-full max-w-0 min-w-[8rem] px-3 py-3">
                  <Link
                    to={href}
                    onClick={(event) => event.stopPropagation()}
                    className="block truncate font-mono text-[13px] text-ink hover:text-accent-strong"
                  >
                    {maskTokenInPath(capture.path)}
                  </Link>
                  {capture.event_name && (
                    <span className="mt-0.5 block truncate text-[12px] text-mute" title="Event name">
                      {capture.event_name}
                    </span>
                  )}
                </td>
                {showHook && (
                  <td className="hidden max-w-40 truncate px-3 py-3 text-ink-soft md:table-cell">
                    {capture.hook_name || 'Untitled hook'}
                  </td>
                )}
                <td className={`hidden px-3 py-3 text-mute ${typeColumn}`}>
                  {mimeType(capture.content_type) || '—'}
                </td>
                <td className="hidden px-3 py-3 font-mono text-[13px] text-mute sm:table-cell">
                  {capture.ip_address || '—'}
                </td>
                {showDelivery && (
                  <td className="px-3 py-3 whitespace-nowrap">
                    <DeliveryBadge status={capture.delivery_status} />
                  </td>
                )}
                <td className="py-3 pr-4 pl-3 text-right whitespace-nowrap text-mute">
                  <Time value={capture.received_at} />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
