import { ChevronRight, RefreshCw } from 'lucide-react'
import { useContext, useEffect } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { HeaderSlotContext } from '../layouts/HeaderSlot'
import Button from './ui/Button'

/**
 * Each page describes its own header:
 *
 *   <PageHeader crumbs={[{ label: 'Hooks', to: '/hooks' }, { label: hook.name }]}
 *               onRefresh={reload} refreshing={refreshing} />
 *
 * It is drawn inside the layout's top bar through a portal, so the bar stays
 * in place while pages change. The last crumb is the page title (the <h1>).
 */
export default function PageHeader({ crumbs, onRefresh, refreshing = false }) {
  const slot = useContext(HeaderSlotContext)
  const title = crumbs[crumbs.length - 1].label

  useEffect(() => {
    document.title = `${title} · HookLens`
  }, [title])

  if (!slot) return null

  const parents = crumbs.slice(0, -1)

  return createPortal(
    <div className="flex min-w-0 flex-1 items-center justify-between gap-3">
      <nav aria-label="Breadcrumb" className="min-w-0">
        <ol className="flex min-w-0 items-center gap-1.5 text-sm">
          {parents.map((crumb) => (
            <li key={crumb.label} className="flex shrink-0 items-center gap-1.5">
              {crumb.to ? (
                <Link to={crumb.to} className="text-mute transition-colors hover:text-ink">
                  {crumb.label}
                </Link>
              ) : (
                <span className="text-mute">{crumb.label}</span>
              )}
              <ChevronRight className="size-3.5 text-line-strong" aria-hidden="true" />
            </li>
          ))}
          <li className="min-w-0">
            <h1 className="truncate text-sm font-medium text-ink">{title}</h1>
          </li>
        </ol>
      </nav>
      {onRefresh && (
        <Button
          size="sm"
          onClick={onRefresh}
          disabled={refreshing}
          aria-label="Refresh"
          title="Refresh"
        >
          <RefreshCw className={`size-3.5 ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
          <span className="hidden sm:inline">Refresh</span>
        </Button>
      )}
    </div>,
    slot,
  )
}
