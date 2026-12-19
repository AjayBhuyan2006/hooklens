import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ForgotPasswordPage from '../pages/ForgotPasswordPage'
import LoginPage from '../pages/LoginPage'
import ResetPasswordPage from '../pages/ResetPasswordPage'
import { ApiError, setUnauthorizedHandler } from '../services/api'
import AuthProvider from './AuthProvider'

vi.mock('../services/authService', () => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  register: vi.fn(),
  logout: vi.fn(),
  verifyEmail: vi.fn(),
  resendVerification: vi.fn(),
  forgotPassword: vi.fn(),
  resetPassword: vi.fn(),
  getProviders: vi.fn(),
}))
import * as authService from '../services/authService'

const USER = { id: 1, email: 'sam@example.com', created_at: '2030-01-01T00:00:00Z' }
const NOT_SIGNED_IN = new ApiError('Not authenticated', { status: 401 })
const NEW_PASSWORD = 'a brand new passphrase'

function Where() {
  const location = useLocation()
  return <p data-testid="where">{location.pathname}</p>
}

function renderApp(entry) {
  authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <AuthProvider>
        <Where />
        <Routes>
          <Route path="login" element={<LoginPage />} />
          <Route path="forgot-password" element={<ForgotPasswordPage />} />
          <Route path="reset-password" element={<ResetPasswordPage />} />
          <Route index element={<p>Overview page</p>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  setUnauthorizedHandler(null)
  authService.getProviders.mockResolvedValue({ google: false })
})

describe('forgot password: asking for a code', () => {
  it('is reachable from the login page and carries the typed email along', async () => {
    const user = userEvent.setup()
    renderApp('/login')

    await user.type(await screen.findByLabelText('Email'), 'sam@example.com')
    await user.click(screen.getByRole('link', { name: 'Forgot password?' }))

    expect(await screen.findByRole('heading', { name: 'Forgot your password?' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveValue('sam@example.com')
  })

  it('asks the server for a code and moves on to the code page', async () => {
    authService.forgotPassword.mockResolvedValue({})
    const user = userEvent.setup()
    renderApp('/forgot-password')

    await user.type(await screen.findByLabelText('Email'), ' sam@example.com ')
    await user.click(screen.getByRole('button', { name: 'Send code' }))

    expect(authService.forgotPassword).toHaveBeenCalledWith('sam@example.com')
    expect(await screen.findByLabelText('6-digit code')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/reset-password')
  })

  it('does not call the server for an address that is clearly not an email', async () => {
    const user = userEvent.setup()
    renderApp('/forgot-password')

    await user.type(await screen.findByLabelText('Email'), 'nonsense')
    await user.click(screen.getByRole('button', { name: 'Send code' }))

    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument()
    expect(authService.forgotPassword).not.toHaveBeenCalled()
  })

  it('asks the person to wait when the server says too many requests', async () => {
    authService.forgotPassword.mockRejectedValue(new ApiError('Too many requests', { status: 429 }))
    const user = userEvent.setup()
    renderApp('/forgot-password')

    await user.type(await screen.findByLabelText('Email'), 'sam@example.com')
    await user.click(screen.getByRole('button', { name: 'Send code' }))

    expect(await screen.findByText(/wait a little/i)).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/forgot-password')
  })
})

describe('forgot password: choosing a new password', () => {
  const state = { email: 'sam@example.com', codeSent: true }
  const entry = { pathname: '/reset-password', state }

  async function fill(user, { code = '123456', password = NEW_PASSWORD, confirm = password } = {}) {
    if (code) await user.type(await screen.findByLabelText('6-digit code'), code)
    await user.type(screen.getByLabelText('New password'), password)
    await user.type(screen.getByLabelText('Repeat new password'), confirm)
  }

  it('sets the password with the code and opens the dashboard signed in', async () => {
    authService.resetPassword.mockResolvedValue(USER)
    const user = userEvent.setup()
    renderApp(entry)
    await screen.findByLabelText('6-digit code')
    authService.getCurrentUser.mockResolvedValue(USER) // the server signed the person in

    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
    expect(authService.resetPassword).toHaveBeenCalledWith({
      email: 'sam@example.com',
      code: '123456',
      newPassword: NEW_PASSWORD,
    })
  })

  it('accepts only digits, at most six, and cleans up a pasted code', async () => {
    const user = userEvent.setup()
    renderApp(entry)
    const box = await screen.findByLabelText('6-digit code')

    await user.type(box, 'ab12-34 5678')
    expect(box).toHaveValue('123456')
    expect(box).toHaveAttribute('inputmode', 'numeric')
  })

  it.each([
    ['too few digits', { code: '123' }, 'Enter the 6 digits from the email.'],
    ['a short password', { password: 'short' }, 'Use at least 10 characters.'],
    ['passwords that differ', { confirm: 'something else entirely' }, 'The passwords do not match.'],
  ])('does not call the server for %s', async (_name, input, message) => {
    const user = userEvent.setup()
    renderApp(entry)
    await fill(user, input)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))

    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(authService.resetPassword).not.toHaveBeenCalled()
  })

  it('shows the server message for a wrong or expired code and clears the box', async () => {
    authService.resetPassword.mockRejectedValue(
      new ApiError('That code is not correct, or it has expired. Check the email or ask for a new code.', {
        status: 400,
        code: 'invalid_code',
      }),
    )
    const user = userEvent.setup()
    renderApp(entry)
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/not correct, or it has expired/i)
    expect(screen.getByLabelText('6-digit code')).toHaveValue('')
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
  })

  it('says so when the server cannot be reached', async () => {
    authService.resetPassword.mockRejectedValue(new ApiError('Cannot reach the HookLens API.', { status: null }))
    const user = userEvent.setup()
    renderApp(entry)
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Reset password' }))

    expect(await screen.findByText(/cannot reach/i)).toBeInTheDocument()
  })

  it('asks for the email first when the page is opened without one', async () => {
    const user = userEvent.setup()
    renderApp('/reset-password')

    await user.type(await screen.findByLabelText('Email'), 'sam@example.com')
    await user.click(screen.getByRole('button', { name: 'Continue' }))

    expect(await screen.findByLabelText('6-digit code')).toBeInTheDocument()
    expect(screen.getByText(/sam@example.com/)).toBeInTheDocument()
  })

  it('waits a minute before offering a new code, then asks for one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      authService.forgotPassword.mockResolvedValue({})
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      renderApp(entry)

      const waiting = await screen.findByRole('button', { name: /Send a new code in \d+s/ })
      expect(waiting).toBeDisabled()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })
      await user.click(screen.getByRole('button', { name: 'Send a new code' }))

      expect(authService.forgotPassword).toHaveBeenCalledWith('sam@example.com')
      expect(await screen.findByText(/new code is on its way/i)).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })
})
