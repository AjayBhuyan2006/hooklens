import { useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import Button from '../components/ui/Button'
import { TextField } from '../components/ui/Fields'
import { useAuth } from '../hooks/useAuth'
import AuthLayout from '../layouts/AuthLayout'
import * as authService from '../services/authService'
import { validateEmail } from '../utils/validation'

/**
 * Step 1 of "forgot password": ask for the account's email address.
 *
 * The page says the same thing whether or not the address has an account (the
 * server answers the same too), so it cannot be used to find out who is
 * registered. The next page asks for the code from the email.
 */
export default function ForgotPasswordPage() {
  const { status } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState(location.state?.email ?? '')
  const [error, setError] = useState(null)
  const [sending, setSending] = useState(false)

  if (status === 'authenticated') return <Navigate to="/" replace />

  async function handleSubmit(event) {
    event.preventDefault()
    const problem = validateEmail(email)
    setError(problem)
    if (problem) return
    setSending(true)
    try {
      await authService.forgotPassword(email.trim())
      navigate('/reset-password', { state: { email: email.trim(), codeSent: true } })
    } catch (caught) {
      setError(
        caught?.status === 429
          ? 'Please wait a little before asking for another code.'
          : (caught?.message ?? 'Could not send the code. Try again.'),
      )
    } finally {
      setSending(false)
    }
  }

  return (
    <AuthLayout
      title="Forgot your password?"
      subtitle="Enter your account email. If it has an account, we will email a 6-digit code to choose a new password."
      footer={
        <>
          Remembered it?{' '}
          <Link to="/login" className="text-accent hover:text-accent-strong">
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <TextField
          label="Email"
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={error}
          autoComplete="username"
          spellCheck={false}
          disabled={sending}
          data-autofocus
        />
        <Button type="submit" variant="primary" loading={sending} className="w-full">
          Send code
        </Button>
      </form>
    </AuthLayout>
  )
}
