import { useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import Button from '../components/ui/Button'
import GoogleButton, { OrDivider } from '../components/auth/GoogleButton'
import { TextField } from '../components/ui/Fields'
import { useAuth } from '../hooks/useAuth'
import { useProviders } from '../hooks/useProviders'
import AuthLayout from '../layouts/AuthLayout'
import { ApiError } from '../services/api'
import * as authService from '../services/authService'
import { PASSWORD_MIN_LENGTH, validateEmail, validateNewPassword } from '../utils/validation'

export default function RegisterPage() {
  const { status, register } = useAuth()
  const providers = useProviders()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState({})
  const [formError, setFormError] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const [sentTo, setSentTo] = useState(null) // set once the confirmation email is on its way
  const [resend, setResend] = useState('idle') // idle | sending | sent | failed

  if (status === 'authenticated') return <Navigate to="/" replace />

  async function handleSubmit(event) {
    event.preventDefault()
    const found = {}
    const emailError = validateEmail(email)
    const passwordError = validateNewPassword(password, email)
    if (emailError) found.email = emailError
    if (passwordError) found.password = passwordError
    else if (confirm !== password) found.confirm = 'The passwords do not match.'
    setErrors(found)
    setFormError(null)
    if (Object.keys(found).length > 0) return

    setSubmitting(true)
    try {
      const result = await register({ email: email.trim(), password })
      setSentTo(result?.email ?? email.trim())
    } catch (caught) {
      if (caught instanceof ApiError && Object.keys(caught.fieldErrors).length > 0) {
        setErrors(caught.fieldErrors)
      } else {
        setFormError(caught?.message ?? 'Could not create the account. Try again.')
      }
    } finally {
      setSubmitting(false)
    }
  }

  async function resendLink() {
    setResend('sending')
    try {
      await authService.resendVerification(sentTo)
      setResend('sent')
    } catch {
      setResend('failed')
    }
  }

  if (sentTo) {
    return (
      <AuthLayout
        title="Check your email"
        subtitle={`We sent a confirmation link to ${sentTo}. Open it to finish creating your account.`}
        footer={
          <>
            Confirmed it?{' '}
            <Link to="/login" className="text-accent hover:text-accent-strong">
              Sign in
            </Link>
          </>
        }
      >
        <p className="text-sm leading-5 text-mute">
          The link works once and expires after a day. If nothing arrives in a few minutes, check your spam folder.
        </p>
        <Button className="mt-4 w-full" loading={resend === 'sending'} onClick={resendLink}>
          Send a new link
        </Button>
        <p role="status" className="mt-3 text-sm text-ink-soft">
          {resend === 'sent' && 'A new link is on its way. The older link no longer works.'}
          {resend === 'failed' && 'Could not send it. Try again in a moment.'}
        </p>
      </AuthLayout>
    )
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Your hooks and captured requests are private to your account."
      footer={
        <>
          Already registered?{' '}
          <Link to="/login" className="text-accent hover:text-accent-strong">
            Sign in
          </Link>
        </>
      }
    >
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
          autoComplete="new-password"
          hint={`At least ${PASSWORD_MIN_LENGTH} characters. A few random words work well.`}
          disabled={submitting}
        />
        <TextField
          label="Repeat password"
          type="password"
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          error={errors.confirm}
          autoComplete="new-password"
          disabled={submitting}
        />
        {formError && (
          <p role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
            {formError}
          </p>
        )}
        <Button type="submit" variant="primary" loading={submitting} className="w-full">
          Create account
        </Button>
      </form>
    </AuthLayout>
  )
}
