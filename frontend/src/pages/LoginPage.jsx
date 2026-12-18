import { useState } from 'react'
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import Button from '../components/ui/Button'
import GoogleButton, { OrDivider } from '../components/auth/GoogleButton'
import { TextField } from '../components/ui/Fields'
import { useAuth } from '../hooks/useAuth'
import { useProviders } from '../hooks/useProviders'
import AuthLayout from '../layouts/AuthLayout'
import * as authService from '../services/authService'
import { SESSION_EXPIRED_MESSAGE, googleErrorMessage } from '../utils/authMessages'
import { safeRedirectPath } from '../utils/redirect'
import { validateEmail } from '../utils/validation'

export default function LoginPage() {
  const { status, expired, login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [errors, setErrors] = useState({})
  const [formError, setFormError] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const [unverified, setUnverified] = useState(false)
  const [resend, setResend] = useState('idle') // idle | sending | sent | failed
  const [searchParams] = useSearchParams()
  const providers = useProviders()
  // Why Google sign-in sent the person back here (see GOOGLE_ERRORS).
  const googleError = googleErrorMessage(searchParams.get('error'))

  const destination = safeRedirectPath(location.state?.from)

  if (status === 'authenticated') return <Navigate to={destination} replace />

  async function handleSubmit(event) {
    event.preventDefault()
    const found = {}
    const emailError = validateEmail(email)
    if (emailError) found.email = emailError
    if (password === '') found.password = 'Enter your password.'
    setErrors(found)
    setFormError(null)
    setUnverified(false)
    setResend('idle')
    if (Object.keys(found).length > 0) return

    setSubmitting(true)
    try {
      await login({ email: email.trim(), password })
      navigate(destination, { replace: true })
    } catch (caught) {
      // 401 is deliberately vague on the server ("Incorrect email or password").
      setFormError(caught?.message ?? 'Could not sign in. Try again.')
      // The password was right but the email address is not confirmed yet.
      setUnverified(caught?.code === 'email_not_verified')
      setPassword('')
    } finally {
      setSubmitting(false)
    }
  }

  async function resendLink() {
    setResend('sending')
    try {
      await authService.resendVerification(email.trim())
      setResend('sent')
    } catch {
      setResend('failed')
    }
  }

  return (
    <AuthLayout
      title="Sign in"
      subtitle="Use your HookLens account to see your hooks and captured requests."
      footer={
        <>
          No account yet?{' '}
          <Link to="/register" className="text-accent hover:text-accent-strong">
            Create one
          </Link>
        </>
      }
    >
      {expired && (
        <p role="status" className="mb-4 rounded-md border border-accent/30 bg-accent/10 px-3 py-2 text-sm text-ink-soft">
          {SESSION_EXPIRED_MESSAGE}
        </p>
      )}
      {googleError && (
        <p role="alert" className="mb-4 rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
          {googleError}
        </p>
      )}
      {providers.google && (
        <>
          <GoogleButton />
          <OrDivider />
        </>
      )}
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <TextField
          label="Email"
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={errors.email}
          autoComplete="username"
          spellCheck={false}
          disabled={submitting}
          data-autofocus
        />
        <TextField
          label="Password"
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={errors.password}
          autoComplete="current-password"
          disabled={submitting}
        />
        {formError && (
          <p role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
            {formError}
          </p>
        )}
        {unverified && (
          <div className="rounded-md border border-line bg-raised px-3 py-2 text-sm text-ink-soft">
            {resend === 'sent' ? (
              <p role="status">A new link is on its way. Check your inbox (and spam folder).</p>
            ) : (
              <>
                <p>Did not get the email?</p>
                <Button size="sm" className="mt-2" loading={resend === 'sending'} onClick={resendLink}>
                  Send a new link
                </Button>
                {resend === 'failed' && <p className="mt-2 text-danger">Could not send it. Try again in a moment.</p>}
              </>
            )}
          </div>
        )}
        <Button type="submit" variant="primary" loading={submitting} className="w-full">
          Sign in
        </Button>
      </form>
    </AuthLayout>
  )
}
