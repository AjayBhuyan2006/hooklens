import { useRef } from 'react'

/**
 * Accessible tabs: arrow keys move between tabs, Home/End jump to the ends.
 * The page renders the matching panel with
 *   role="tabpanel" id={`${idPrefix}-panel-${id}`} aria-labelledby={`${idPrefix}-tab-${id}`}
 */
export default function Tabs({ tabs, value, onChange, idPrefix, label }) {
  const refs = useRef({})

  function onKeyDown(event, index) {
    const keys = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1 }
    if (!(event.key in keys)) return
    event.preventDefault()
    const target = tabs[(keys[event.key] + tabs.length) % tabs.length]
    onChange(target.id)
    refs.current[target.id]?.focus()
  }

  return (
    <div
      role="tablist"
      aria-label={label}
      className="flex gap-1 overflow-x-auto border-b border-line"
    >
      {tabs.map((tab, index) => {
        const selected = tab.id === value
        return (
          <button
            key={tab.id}
            ref={(element) => {
              refs.current[tab.id] = element
            }}
            id={`${idPrefix}-tab-${tab.id}`}
            role="tab"
            type="button"
            aria-selected={selected}
            aria-controls={`${idPrefix}-panel-${tab.id}`}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(tab.id)}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={`relative -mb-px flex items-center gap-2 border-b-2 px-3 py-2.5 text-sm whitespace-nowrap transition-colors ${
              selected
                ? 'border-accent text-ink'
                : 'border-transparent text-mute hover:text-ink-soft'
            }`}
          >
            {tab.label}
            {tab.count !== undefined && (
              <span className="rounded bg-raised px-1.5 text-xs text-mute tabular-nums">
                {tab.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
