import { useCallback, useEffect, useMemo, useState } from 'react'
import * as authService from '../services/authService'
import { ApiError, setUnauthorizedHandler } from '../services/api'
import { AuthContext } from './authContext'

export const COOKIE_BLOCKED =
  'You were signed in, but this browser did not keep the session cookie. ' +
  'Open the dashboard and the API with the same host name (both localhost, or both 127.0.0.1), ' +
  'and check that cookies are not blocked for this site.'

/**
 * Keeps track of who is signed in. Staying signed in across refreshes and
 * browser restarts is the server's job (a persistent session cookie with a
 * sliding expiry); this code only asks "who am I?" when the page starts.
 *
 * The browser holds the login in an HttpOnly cookie, which this code cannot
 * read. So on start the app asks the API ("GET /api/auth/me"): a 200 means
 * signed in, a 401 means not. Only the user's id and email live in memory here;
 * nothing is written to localStorage or sessionStorage.
 */
export default function AuthProvider({ children }) {
  const [state, setState] = useState({ status: 'loading', user: null, expired: false, error: null })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    authService.getCurrentUser().then(
      (user) => {
        if (!cancelled) setState({ status: 'authenticated', user, expired: false, error: null })
      },
      (error) => {
        if (cancelled) return
        if (error?.status === 401) {
          // "session_expired": the server saw a session that ran out of idle time.
          setState({
            status: 'anonymous',
            user: null,
            expired: error.code === 'session_expired',
            error: null,
          })
        } else {
          setState({ status: 'error', user: null, expired: false, error })
        }
      },
    )
    return () => {
      cancelled = true
    }
  }, [attempt])

  // Any other API call that comes back 401 means the login ended while the
  // page was open: drop the user, and ProtectedRoute sends them to the login page.
  useEffect(() => {
    setUnauthorizedHandler(() =>
      setState((previous) =>
        previous.status === 'authenticated'
          ? { status: 'anonymous', user: null, expired: true, error: null }
          : previous,
      ),
    )
    return () => setUnauthorizedHandler(null)
  }, [])

  // After signing in, ask once more who we are. If the browser refused to keep
  // the cookie (see COOKIE_BLOCKED), every later request would fail with a
  // confusing 401, so the cause is explained here instead.
  const completeSignIn = useCallback(async (user) => {
    try {
      await authService.getCurrentUser()
    } catch (error) {
      if (error?.status === 401) throw new ApiError(COOKIE_BLOCKED, { status: 401 })
      throw error
    }
    setState({ status: 'authenticated', user, expired: false, error: null })
    return user
  }, [])

  const login = useCallback(
    async (credentials) => completeSignIn(await authService.login(credentials)),
    [completeSignIn],
  )

  // The right 4-digit code confirms the address AND starts the session (the API
  // sets the cookie), so the person goes straight to the dashboard.
  const verifyEmail = useCallback(
    async (details) => completeSignIn(await authService.verifyEmail(details)),
    [completeSignIn],
  )

  // Same idea for "forgot password": the right code sets the new password AND
  // starts the session, so the person lands on the dashboard.
  const resetPassword = useCallback(
    async (details) => completeSignIn(await authService.resetPassword(details)),
    [completeSignIn],
  )

  // Registering does NOT sign anybody in: the email address has to be confirmed
  // first (see VerifyEmailPage), so this only reports that the email was sent.
  const register = useCallback(async (credentials) => authService.register(credentials), [])

  const logout = useCallback(async () => {
    try {
      await authService.logout()
    } catch {
      // Even if the call failed, forget the user on this screen. (If the cookie
      // is still valid the next page load simply signs them in again.)
    }
    setState({ status: 'anonymous', user: null, expired: false, error: null })
  }, [])

  const retry = useCallback(() => {
    setState({ status: 'loading', user: null, expired: false, error: null })
    setAttempt((count) => count + 1)
  }, [])

  const value = useMemo(
    () => ({ ...state, login, register, verifyEmail, resetPassword, logout, retry }),
    [state, login, register, verifyEmail, resetPassword, logout, retry],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
