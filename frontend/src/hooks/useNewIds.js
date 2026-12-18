import { useState } from 'react'

const NONE = new Set()

/**
 * Tells a table which rows arrived since the last time it showed data, so
 * they can glow once. Pass `enabled = false` while the table is not showing
 * the newest page, and nothing is ever reported as new.
 *
 * The first batch of data is the baseline and is never reported.
 */
export function useNewIds(ids, enabled) {
  const key = ids.join(',')
  const [snapshot, setSnapshot] = useState({ key: null, seen: null, fresh: NONE })

  // Updating state while rendering is the supported way to react to changed
  // props without an extra render pass or an effect.
  if (enabled && snapshot.key !== key) {
    setSnapshot({
      key,
      seen: new Set(ids),
      fresh:
        snapshot.seen === null ? NONE : new Set(ids.filter((id) => !snapshot.seen.has(id))),
    })
  }
  return snapshot.fresh
}
