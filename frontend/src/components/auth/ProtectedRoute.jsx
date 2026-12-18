import { Navigate, Outlet, useLocation } from 'react-router-dom'
import { useAuth } from '../../hooks/useAuth'
import Button from '../ui/Button'
import { PageSpinner } from '../ui/States'

/**
 * Wraps every page that needs an account. Nothing inside is rendered (so no
 * data request is made) until the API has confirmed who the user is.
 *
 * This is for user experience only. The real access control is on the server:
 * every API route checks the login cookie and ownership by itself.
 */
export default function ProtectedRoute() {
  const { status, error, retry } = useAuth()
  const location = useLocation()

  if (status === 'loading') return <PageSpinner label="Checking your session" />

  if (status === 'error') {
    return (
      <div role="alert" className="mx-auto max-w-md px-6 py-24 text-center">
        <h1 className="text-base font-medium text-ink">Cannot reach HookLens</h1>
        <p className="mt-2 text-sm text-mute">{error?.message}</p>
        <Button className="mt-5" onClick={retry}>
          Try again
        </Button>
      </div>
    )
  }

  if (status === 'anonymous') {
    const from = `${location.pathname}${location.search}`
    return <Navigate to="/login" replace state={{ from }} />
  }

  return <Outlet />
}
