import axios from 'axios'
import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Loads data when a component appears and again whenever `deps` change.
 *
 *   const { data, error, loading, refreshing, reload } = useFetch(
 *     (signal) => getHook(hookId, { signal }),
 *     [hookId],
 *   )
 *
 * loading     first load: there is no data yet
 * refreshing  loading again (new page, reload) while the old data stays visible
 * error       an ApiError, or null
 * reload      fetch again with the same dependencies
 *
 * A request that is no longer wanted (the user moved on, or the component
 * closed) is cancelled, and its result is never shown.
 */
export function useFetch(fetcher, deps = []) {
  const [reloadCount, setReloadCount] = useState(0)
  const [result, setResult] = useState({ key: null, data: null, error: null })
  const fetcherRef = useRef(fetcher)

  useEffect(() => {
    fetcherRef.current = fetcher
  })

  // Identifies "this exact request". Changing deps or calling reload() changes it.
  const requestKey = `${JSON.stringify(deps)}#${reloadCount}`

  useEffect(() => {
    const controller = new AbortController()
    fetcherRef.current(controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return
        setResult({ key: requestKey, data, error: null })
      },
      (error) => {
        if (controller.signal.aborted || axios.isCancel(error)) return
        setResult((previous) => ({ ...previous, key: requestKey, error }))
      },
    )
    return () => controller.abort()
  }, [requestKey])

  const reload = useCallback(() => setReloadCount((count) => count + 1), [])

  const settled = result.key === requestKey
  const error = settled ? result.error : null
  const inFlight = !settled
  return {
    data: result.data,
    error,
    loading: inFlight && result.data === null,
    refreshing: inFlight && result.data !== null,
    reload,
  }
}
