import { useEffect, useState } from 'react'
import * as authService from '../services/authService'

/**
 * Which optional sign-in methods the server offers. Until the answer arrives
 * (or if the request fails) nothing optional is shown, so the page never
 * offers a button that would lead to an error.
 */
export function useProviders() {
  const [providers, setProviders] = useState({ google: false })
  useEffect(() => {
    let cancelled = false
    authService.getProviders().then(
      (result) => {
        if (!cancelled) setProviders({ google: Boolean(result?.google) })
      },
      () => {},
    )
    return () => {
      cancelled = true
    }
  }, [])
  return providers
}
