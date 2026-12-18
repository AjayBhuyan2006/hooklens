import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import Button from '../components/ui/Button'
import { TextField } from '../components/ui/Fields'
import AuthLayout from '../layouts/AuthLayout'
import * as authService from '../services/authService'
import { validateEmail } from '../utils/validation'

/**
 * The page the emailed link opens: /verify-email?token=...
 * The token is sent to the API in a POST body (never a GET), so mail scanners
 * that pre-open links cannot use it up.
 */
export default function VerifyEmailPage() {
  const [searchParams] = useSearchParams()
  const token = searchParams.get('token')
  const [state, setState] = useState(token ? { status: 'checking' } : { status: 'failed', code: 'invalid_token' })
  const [email, setEmail] = useState('')
  const [emailError, setEmailError] = useState(null)
  const [resend, setResend] = useState('idle') // idle | sending | sent | failed

  useEffect(() => {
    if (!token) return undefined
    let cancelled = false
    authService.verifyEmail(token).then(
      () => {
        if (!cancelled) setState({ status: 'done' })
      },
      (error) => {
        if (!cancelled) setState({ status: 'failed', code: error?.code, message: error?.message, network: error?.status == null })
      },
    )
    return () => {
      cancelled = true
    }
  }, [token])

  async function resendLink(event) {
    event.preventDefault()
    const problem = validateEmail(email)
    setEmailError(problem)
    if (problem) return
    setResend('sending')
    try {
      await authService.resendVerification(email.trim())
      setResend('sent')
    } catch {
      setResend('failed')
    }
  }

  if (state.status === 'checking') {
    return (
      <AuthLayout title="Confirming your email">
        <p role="status" className="text-sm text-mute">
          Checking your link…
        </p>
      </AuthLayout>
    )
  }

  if (state.status === 'done') {
    return (
      <AuthLayout title="Email confirmed" subtitle="Your address is verified. You can sign in now.">
        <Link
          to="/login"
          className="inline-flex h-9 w-full items-center justify-center rounded-md bg-accent text-sm font-medium text-accent-ink hover:bg-accent-strong"
        >
          Go to sign in
        </Link>
      </AuthLayout>
    )
  }

  const expired = state.code === 'token_expired'
  const heading = expired ? 'This link has expired' : state.network ? 'Could not confirm your email' : 'This link does not work'
  const explanation = state.network
    ? state.message
    : expired
      ? 'Confirmation links work for a limited time. Enter your email and we will send a new one.'
      : 'It may have been used already, or replaced by a newer link. Enter your email and we will send a new one.'

  return (
    <AuthLayout
      title={heading}
      subtitle={explanation}
      footer={
        <>
          Already confirmed?{' '}
          <Link to="/login" className="text-accent hover:text-accent-strong">
            Sign in
          </Link>
        </>
      }
    >
      {resend === 'sent' ? (
        <p role="status" className="text-sm text-ink-soft">
          If that address has an unconfirmed account, a new link is on its way.
        </p>
      ) : (
        !state.network && (
          <form onSubmit={resendLink} noValidate className="space-y-4">
            <TextField
              label="Email"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              error={emailError}
              autoComplete="username"
              spellCheck={false}
              disabled={resend === 'sending'}
            />
            {resend === 'failed' && <p role="alert" className="text-sm text-danger">Could not send it. Try again in a moment.</p>}
            <Button type="submit" variant="primary" loading={resend === 'sending'} className="w-full">
              Send a new link
            </Button>
          </form>
        )
      )}
    </AuthLayout>
  )
}
