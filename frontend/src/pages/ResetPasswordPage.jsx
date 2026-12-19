import { useEffect, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import CodeInput from '../components/auth/CodeInput'
import Button from '../components/ui/Button'
import { TextField } from '../components/ui/Fields'
import { useAuth } from '../hooks/useAuth'
import AuthLayout from '../layouts/AuthLayout'
import * as authService from '../services/authService'
import { PASSWORD_MIN_LENGTH, validateEmail, validateNewPassword } from '../utils/validation'
import { RESEND_PAUSE_SECONDS } from './VerifyEmailPage'

const CODE_LENGTH = 6

/**
 * Step 2 of "forgot password": the 6-digit code from the email plus a new
 * password. The right code sets the password, ends every other login of the
 * account and signs the person in, so they land on the dashboard.
 */
export default function ResetPasswordPage() {
  const { status, resetPassword } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const startEmail = location.state?.email ?? searchParams.get('email') ?? ''
  const justSent = Boolean(location.state?.codeSent)

  const [email, setEmail] = useState(startEmail)
  const [askingForEmail, setAskingForEmail] = useState(!startEmail)
  const [emailError, setEmailError] = useState(null)
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState({})
  const [saving, setSaving] = useState(false)
  const [resend, setResend] = useState('idle') // idle | sending | sent | failed | wait
  const [pause, setPause] = useState(justSent ? RESEND_PAUSE_SECONDS : 0)

  const counting = pause > 0
  useEffect(() => {
    if (!counting) return undefined
    const timer = setInterval(() => setPause((seconds) => Math.max(0, seconds - 1)), 1000)
    return () => clearInterval(timer)
  }, [counting])

  if (status === 'authenticated') return <Navigate to="/" replace />

  function continueWithEmail(event) {
    event.preventDefault()
    const problem = validateEmail(email)
    setEmailError(problem)
    if (!problem) {
      setEmail(email.trim())
      setAskingForEmail(false)
    }
  }

  async function handleSubmit(event) {
    event.preventDefault()
    const found = {}
    if (code.length !== CODE_LENGTH) found.code = `Enter the ${CODE_LENGTH} digits from the email.`
    const passwordError = validateNewPassword(password, email)
    if (passwordError) found.password = passwordError
    else if (confirm !== password) found.confirm = 'The passwords do not match.'
    setErrors(found)
    if (Object.keys(found).length > 0) return

    setSaving(true)
    try {
      await resetPassword({ email, code, newPassword: password })
      navigate('/', { replace: true }) // new password set and signed in
    } catch (caught) {
      if (caught?.code === 'invalid_code') {
        setErrors({ code: caught.message })
        setCode('')
      } else if (caught?.fieldErrors && Object.keys(caught.fieldErrors).length > 0) {
        setErrors({ password: caught.fieldErrors.new_password ?? caught.fieldErrors.password ?? caught.message })
      } else {
        setErrors({ form: caught?.message ?? 'Could not reset the password. Try again.' })
      }
    } finally {
      setSaving(false)
    }
  }

  async function sendNewCode() {
    setResend('sending')
    setErrors({})
    try {
      await authService.forgotPassword(email)
      setResend('sent')
      setCode('')
      setPause(RESEND_PAUSE_SECONDS)
    } catch (caught) {
      setResend(caught?.status === 429 ? 'wait' : 'failed')
    }
  }

  const footer = (
    <Link to="/login" className="text-accent hover:text-accent-strong">
      Back to sign in
    </Link>
  )

  if (askingForEmail) {
    return (
      <AuthLayout
        title="Reset your password"
        subtitle="Enter the account email you asked the code for."
        footer={footer}
      >
        <form onSubmit={continueWithEmail} noValidate className="space-y-4">
          <TextField
            label="Email"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            error={emailError}
            autoComplete="username"
            spellCheck={false}
            data-autofocus
          />
          <Button type="submit" variant="primary" className="w-full">
            Continue
          </Button>
          <p className="text-sm text-mute">
            No code yet?{' '}
            <Link to="/forgot-password" state={{ email }} className="text-accent hover:text-accent-strong">
              Ask for one
            </Link>
          </p>
        </form>
      </AuthLayout>
    )
  }

  return (
    <AuthLayout
      title="Check your email"
      subtitle={`If ${email} has an account, we sent it a 6-digit code. Enter it and choose a new password.`}
      footer={footer}
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <CodeInput value={code} onChange={setCode} error={errors.code} disabled={saving} length={CODE_LENGTH} />
        <TextField
          label="New password"
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={errors.password}
          autoComplete="new-password"
          hint={`At least ${PASSWORD_MIN_LENGTH} characters. A few random words work well.`}
          disabled={saving}
        />
        <TextField
          label="Repeat new password"
          type="password"
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          error={errors.confirm}
          autoComplete="new-password"
          disabled={saving}
        />
        {errors.form && (
          <p role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
            {errors.form}
          </p>
        )}
        <Button type="submit" variant="primary" loading={saving} className="w-full">
          Reset password
        </Button>
      </form>

      <p className="mt-4 text-sm leading-5 text-mute">
        The code expires after 10 minutes. If nothing arrives, check your spam folder.
      </p>
      <Button className="mt-3 w-full" loading={resend === 'sending'} disabled={pause > 0} onClick={sendNewCode}>
        {pause > 0 ? `Send a new code in ${pause}s` : 'Send a new code'}
      </Button>
      <p role="status" className="mt-3 text-sm text-ink-soft">
        {resend === 'sent' && 'If this address has an account, a new code is on its way. The older code no longer works.'}
        {resend === 'wait' && 'Please wait a little before asking for another code.'}
        {resend === 'failed' && 'Could not send it. Try again in a moment.'}
      </p>
      <button
        type="button"
        onClick={() => {
          setAskingForEmail(true)
          setCode('')
          setErrors({})
        }}
        className="mt-1 text-sm text-mute underline-offset-2 hover:text-ink hover:underline"
      >
        Wrong address?
      </button>
    </AuthLayout>
  )
}
