import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import CodeInput from '../components/auth/CodeInput'
import Button from '../components/ui/Button'
import { TextField } from '../components/ui/Fields'
import { useAuth } from '../hooks/useAuth'
import AuthLayout from '../layouts/AuthLayout'
import * as authService from '../services/authService'
import { validateEmail } from '../utils/validation'

/** Seconds before another code may be requested (the server enforces it too). */
export const RESEND_PAUSE_SECONDS = 60

/**
 * Step 2 of registration: type the 4-digit code that was emailed. The right code
 * confirms the address and signs the person in (they land on the dashboard).
 *
 * The address comes from the page that sent the person here (router state: the
 * registration form or the login form). Without it (for example after a page
 * reload) the person is asked for it first.
 */
export default function VerifyEmailPage() {
  const location = useLocation()
  const navigate = useNavigate()
  const { verifyEmail } = useAuth()
  const [searchParams] = useSearchParams()
  const startEmail = location.state?.email ?? searchParams.get('email') ?? ''
  // A code was emailed a moment ago when we come from the registration form.
  const justSent = Boolean(location.state?.codeSent)

  const [email, setEmail] = useState(startEmail)
  const [askingForEmail, setAskingForEmail] = useState(!startEmail)
  const [emailError, setEmailError] = useState(null)
  const [code, setCode] = useState('')
  const [codeError, setCodeError] = useState(null)
  const [verifying, setVerifying] = useState(false)
  const [resend, setResend] = useState('idle') // idle | sending | sent | failed | wait
  const [pause, setPause] = useState(justSent ? RESEND_PAUSE_SECONDS : 0)

  const counting = pause > 0
  useEffect(() => {
    if (!counting) return undefined
    const timer = setInterval(() => setPause((seconds) => Math.max(0, seconds - 1)), 1000)
    return () => clearInterval(timer)
  }, [counting])

  function continueWithEmail(event) {
    event.preventDefault()
    const problem = validateEmail(email)
    setEmailError(problem)
    if (!problem) {
      setEmail(email.trim())
      setAskingForEmail(false)
    }
  }

  async function submitCode(event) {
    event.preventDefault()
    if (!/^\d{4}$/.test(code)) {
      setCodeError('Enter the 4 digits from the email.')
      return
    }
    setCodeError(null)
    setVerifying(true)
    try {
      await verifyEmail({ email, code })
      navigate('/', { replace: true }) // confirmed and signed in: straight to the dashboard
    } catch (caught) {
      setCodeError(caught?.message ?? 'Could not check the code. Try again.')
      setCode('')
    } finally {
      setVerifying(false)
    }
  }

  async function sendNewCode() {
    setResend('sending')
    setCodeError(null)
    try {
      await authService.resendVerification(email)
      setResend('sent')
      setCode('')
      setPause(RESEND_PAUSE_SECONDS)
    } catch (caught) {
      setResend(caught?.status === 429 ? 'wait' : 'failed')
    }
  }

  const footer = (
    <>
      Already confirmed?{' '}
      <Link to="/login" className="text-accent hover:text-accent-strong">
        Sign in
      </Link>
    </>
  )

  if (askingForEmail) {
    return (
      <AuthLayout
        title="Confirm your email"
        subtitle="Enter the address you registered with and we will ask for the code we sent to it."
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
        </form>
      </AuthLayout>
    )
  }

  return (
    <AuthLayout
      title="Check your email"
      subtitle={`We sent a 4-digit verification code to ${email}. Enter it below to finish creating your account.`}
      footer={footer}
    >
      <form onSubmit={submitCode} noValidate className="space-y-4">
        <CodeInput value={code} onChange={setCode} error={codeError} disabled={verifying} />
        <Button type="submit" variant="primary" loading={verifying} className="w-full">
          Verify email
        </Button>
      </form>

      <p className="mt-4 text-sm leading-5 text-mute">
        The code expires after 10 minutes. If nothing arrives, check your spam folder.
      </p>
      <Button className="mt-3 w-full" loading={resend === 'sending'} disabled={pause > 0} onClick={sendNewCode}>
        {pause > 0 ? `Send a new code in ${pause}s` : 'Send a new code'}
      </Button>
      <p role="status" className="mt-3 text-sm text-ink-soft">
        {resend === 'sent' && 'A new code is on its way. The older code no longer works.'}
        {resend === 'wait' && 'Please wait a little before asking for another code.'}
        {resend === 'failed' && 'Could not send it. Try again in a moment.'}
      </p>
      <button
        type="button"
        onClick={() => {
          setAskingForEmail(true)
          setCode('')
          setCodeError(null)
        }}
        className="mt-1 text-sm text-mute underline-offset-2 hover:text-ink hover:underline"
      >
        Wrong address?
      </button>
    </AuthLayout>
  )
}
