import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ProtectedRoute from '../components/auth/ProtectedRoute'
import LoginPage from '../pages/LoginPage'
import RegisterPage from '../pages/RegisterPage'
import VerifyEmailPage from '../pages/VerifyEmailPage'
import { ApiError, setUnauthorizedHandler } from '../services/api'
import AuthProvider from './AuthProvider'

vi.mock('../services/authService', () => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  register: vi.fn(),
  logout: vi.fn(),
  verifyEmail: vi.fn(),
  resendVerification: vi.fn(),
  getProviders: vi.fn(),
}))
import * as authService from '../services/authService'

const USER = { id: 1, email: 'sam@example.com', created_at: '2030-01-01T00:00:00Z' }
const NOT_SIGNED_IN = new ApiError('Not authenticated', { status: 401 })

function Where() {
  const location = useLocation()
  return <p data-testid="where">{location.pathname + location.search}</p>
}

function renderApp(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <Where />
        <Routes>
          <Route path="login" element={<LoginPage />} />
          <Route path="register" element={<RegisterPage />} />
          <Route path="verify-email" element={<VerifyEmailPage />} />
          <Route element={<ProtectedRoute />}>
            <Route index element={<p>Overview page</p>} />
            <Route path="hooks/:id" element={<p>Hook page</p>} />
          </Route>
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  setUnauthorizedHandler(null)
  authService.getProviders.mockResolvedValue({ google: false })
})

describe('protected routes', () => {
  it('sends a visitor without a session to the login page and renders nothing private', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)

    renderApp('/hooks/5')

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByText('Hook page')).not.toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/login')
  })

  it('shows a loading state, not the page, while the session is being checked', () => {
    authService.getCurrentUser.mockReturnValue(new Promise(() => {}))

    renderApp('/')

    expect(screen.getByRole('status')).toHaveTextContent(/checking your session/i)
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
  })

  it('lets a signed-in user through', async () => {
    authService.getCurrentUser.mockResolvedValue(USER)

    renderApp('/')

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
  })

  it('does not call it "signed out" when the API cannot be reached, and offers a retry', async () => {
    authService.getCurrentUser.mockRejectedValueOnce(new ApiError('Cannot reach the HookLens API'))
    authService.getCurrentUser.mockResolvedValueOnce(USER)
    const user = userEvent.setup()

    renderApp('/')

    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot reach/i)
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Overview page')).toBeInTheDocument()
  })

  it('moves a signed-in user to the login page with a notice when a request returns 401', async () => {
    authService.getCurrentUser.mockResolvedValue(USER)
    renderApp('/')
    await screen.findByText('Overview page')

    // What the Axios interceptor does when any data request answers 401.
    const { default: api } = await import('../services/api')
    api.defaults.adapter = (config) =>
      Promise.reject(
        Object.assign(new Error('x'), { config, response: { status: 401, data: { detail: 'Not authenticated' } } }),
      )
    await expect(api.get('/api/hooks')).rejects.toBeTruthy()

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Your session has expired. Please log in again.')
  })
})

describe('login', () => {
  it('signs in and returns to the page that was asked for', async () => {
    authService.getCurrentUser.mockRejectedValueOnce(NOT_SIGNED_IN).mockResolvedValue(USER)
    authService.login.mockResolvedValue(USER)
    const user = userEvent.setup()
    renderApp('/hooks/5?tab=x')
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.type(screen.getByLabelText('Email'), '  sam@example.com ')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Hook page')).toBeInTheDocument()
    expect(authService.login).toHaveBeenCalledWith({ email: 'sam@example.com', password: 'correct horse battery' })
    expect(screen.getByTestId('where')).toHaveTextContent('/hooks/5?tab=x')
  })

  it('shows the server message for wrong credentials and clears the password', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.login.mockRejectedValue(new ApiError('Incorrect email or password', { status: 401 }))
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'wrong password')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect email or password')
    expect(screen.getByLabelText('Password')).toHaveValue('')
  })

  it('checks the form before calling the API', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Enter your email address.')).toBeInTheDocument()
    expect(screen.getByText('Enter your password.')).toBeInTheDocument()
    expect(authService.login).not.toHaveBeenCalled()
  })

  it('never follows a redirect to another site', async () => {
    authService.getCurrentUser.mockRejectedValueOnce(NOT_SIGNED_IN).mockResolvedValue(USER)
    authService.login.mockResolvedValue(USER)
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={[{ pathname: '/login', state: { from: 'https://evil.example' } }]}>
        <AuthProvider>
          <Where />
          <Routes>
            <Route path="login" element={<LoginPage />} />
            <Route index element={<p>Overview page</p>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    )
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
  })

  it('stores nothing in the browser storage', async () => {
    authService.getCurrentUser.mockRejectedValueOnce(NOT_SIGNED_IN).mockResolvedValue(USER)
    authService.login.mockResolvedValue(USER)
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await screen.findByText('Overview page')

    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })

  it('explains it when the browser did not keep the cookie (localhost versus 127.0.0.1)', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN) // even right after a successful login
    authService.login.mockResolvedValue(USER)
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/did not keep the session cookie/i)
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
  })

  it('redirects a user who is already signed in away from the login page', async () => {
    authService.getCurrentUser.mockResolvedValue(USER)

    renderApp('/login')

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
  })
})

describe('registration', () => {
  it('rejects a short password and mismatched repeats without calling the API', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    const user = userEvent.setup()
    renderApp('/register')
    await screen.findByRole('heading', { name: 'Create your account' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'short')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('Use at least 10 characters.')).toBeInTheDocument()

    await user.clear(screen.getByLabelText('Password'))
    await user.type(screen.getByLabelText('Password'), 'long enough password')
    await user.type(screen.getByLabelText('Repeat password'), 'something else entirely')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('The passwords do not match.')).toBeInTheDocument()
    expect(authService.register).not.toHaveBeenCalled()
  })

  it('creates the account and asks the person to check their email, without signing in', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.register.mockResolvedValue({ email: 'sam@example.com', verification_required: true })
    const user = userEvent.setup()
    renderApp('/register')
    await screen.findByRole('heading', { name: 'Create your account' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'long enough password')
    await user.type(screen.getByLabelText('Repeat password'), 'long enough password')
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/verify-email') // step 2: type the code
    expect(screen.getByText(/4-digit verification code to sam@example\.com/)).toBeInTheDocument()
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
    expect(authService.register).toHaveBeenCalledWith({
      email: 'sam@example.com',
      password: 'long enough password',
    })
  })

  it('waits a minute before offering a new code, then asks for one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
      authService.register.mockResolvedValue({ email: 'sam@example.com', verification_required: true })
      authService.resendVerification.mockResolvedValue({})
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      renderApp('/register')
      await screen.findByRole('heading', { name: 'Create your account' })
      await user.type(screen.getByLabelText('Email'), 'sam@example.com')
      await user.type(screen.getByLabelText('Password'), 'long enough password')
      await user.type(screen.getByLabelText('Repeat password'), 'long enough password')
      await user.click(screen.getByRole('button', { name: 'Create account' }))

      const waiting = await screen.findByRole('button', { name: /Send a new code in \d+s/ })
      expect(waiting).toBeDisabled()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000)
      })
      await user.click(screen.getByRole('button', { name: 'Send a new code' }))

      expect(authService.resendVerification).toHaveBeenCalledWith('sam@example.com')
      expect(await screen.findByText(/new code is on its way/i)).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the server message when the email is taken', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.register.mockRejectedValue(
      new ApiError('An account with this email already exists', { status: 409 }),
    )
    const user = userEvent.setup()
    renderApp('/register')
    await screen.findByRole('heading', { name: 'Create your account' })

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'long enough password')
    await user.type(screen.getByLabelText('Repeat password'), 'long enough password')
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/already exists/i))
  })
})

describe('session expiry', () => {
  it('shows the expiry message when the server says the session ran out while the tab was closed', async () => {
    authService.getCurrentUser.mockRejectedValue(
      new ApiError('Your session has expired. Please log in again.', { status: 401, code: 'session_expired' }),
    )

    renderApp('/hooks/5')

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Your session has expired. Please log in again.')
  })

  it('does not show the expiry message to a visitor who was simply never signed in', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)

    renderApp('/login')

    await screen.findByRole('heading', { name: 'Sign in' })
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('stores nothing about the session in the browser storage', async () => {
    authService.getCurrentUser.mockResolvedValue(USER)
    renderApp('/')
    await screen.findByText('Overview page')
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })
})

describe('email confirmation on login', () => {
  async function submitLogin(user) {
    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'correct horse battery')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
  }

  it('explains an unconfirmed account and takes the person to the code screen', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.login.mockRejectedValue(
      new ApiError('Confirm your email address first. Enter the 4-digit code we emailed you.', {
        status: 403,
        code: 'email_not_verified',
      }),
    )
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await submitLogin(user)

    expect(await screen.findByRole('alert')).toHaveTextContent(/confirm your email address first/i)
    await user.click(screen.getByRole('button', { name: 'Enter the code' }))

    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/verify-email')
    expect(screen.getByText(/sam@example\.com/)).toBeInTheDocument()
    expect(authService.resendVerification).not.toHaveBeenCalled() // nothing is sent until asked
  })

  it('does not offer the code screen for an ordinary wrong password', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.login.mockRejectedValue(new ApiError('Incorrect email or password', { status: 401 }))
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await submitLogin(user)

    await screen.findByRole('alert')
    expect(screen.queryByRole('button', { name: 'Enter the code' })).not.toBeInTheDocument()
  })
})

describe('Google sign-in', () => {
  it('shows "Continue with Google" on both pages when the server has it configured', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.getProviders.mockResolvedValue({ google: true })

    const { unmount } = renderApp('/login')
    const login = await screen.findByRole('link', { name: /continue with google/i })
    expect(login.getAttribute('href')).toMatch(/\/api\/auth\/google\/login$/)
    unmount()

    renderApp('/register')
    expect(await screen.findByRole('link', { name: /continue with google/i })).toBeInTheDocument()
  })

  it('hides the button when Google is not configured or the check fails', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.getProviders.mockRejectedValue(new ApiError('down'))

    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    expect(screen.queryByRole('link', { name: /continue with google/i })).not.toBeInTheDocument()
  })

  it.each([
    ['google_denied', /cancelled/i],
    ['google_failed', /did not work/i],
    ['google_unverified_email', /not verified/i],
    ['account_disabled', /disabled/i],
    ['account_conflict', /different google account/i],
  ])('explains the failure "%s" that the API sends back in the address', async (code, message) => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)

    renderApp(`/login?error=${code}`)

    expect(await screen.findByRole('alert')).toHaveTextContent(message)
  })

  it('ignores an unknown error code instead of showing it', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)

    renderApp('/login?error=%3Cb%3Ehacked%3C%2Fb%3E')

    await screen.findByRole('heading', { name: 'Sign in' })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('main')).not.toHaveTextContent(/hacked/)
  })

  it('opens the dashboard when Google has just signed the person in (session cookie already set)', async () => {
    authService.getCurrentUser.mockResolvedValue(USER)

    renderApp('/login')

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
  })
})

describe('verify email page (4-digit code)', () => {
  function renderVerify(state = { email: 'sam@example.com' }) {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    return render(
      <MemoryRouter initialEntries={[{ pathname: '/verify-email', state }]}>
        <AuthProvider>
          <Routes>
            <Route path="verify-email" element={<VerifyEmailPage />} />
            <Route path="login" element={<p>Login page</p>} />
            <Route index element={<p>Overview page</p>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    )
  }

  it('sends the address and the 4 digits, then opens the dashboard signed in', async () => {
    authService.verifyEmail.mockResolvedValue({ ...USER, email_verified: true })
    const user = userEvent.setup()
    renderVerify()
    // Nobody is signed in when the page opens; the server signs the person in
    // when the code is accepted, so the next "who am I?" check succeeds.
    await screen.findByLabelText('4-digit code')
    authService.getCurrentUser.mockResolvedValue(USER)

    await user.type(screen.getByLabelText('4-digit code'), '0427')
    await user.click(screen.getByRole('button', { name: 'Verify email' }))

    expect(await screen.findByText('Overview page')).toBeInTheDocument()
    expect(authService.verifyEmail).toHaveBeenCalledWith({ email: 'sam@example.com', code: '0427' })
    expect(screen.queryByText('Login page')).not.toBeInTheDocument()
  })

  it('accepts only digits, at most four, and cleans up a pasted code', async () => {
    const user = userEvent.setup()
    renderVerify()
    const box = await screen.findByLabelText('4-digit code')

    await user.type(box, 'ab12-34 567')
    expect(box).toHaveValue('1234')

    await user.clear(box)
    await user.click(box)
    await user.paste('9 8 7 6 5')
    expect(box).toHaveValue('9876')
    expect(box).toHaveAttribute('inputmode', 'numeric')
    expect(box).toHaveAttribute('autocomplete', 'one-time-code')
  })

  it('does not call the API until there are four digits', async () => {
    const user = userEvent.setup()
    renderVerify()

    await user.type(await screen.findByLabelText('4-digit code'), '12')
    await user.click(screen.getByRole('button', { name: 'Verify email' }))

    expect(await screen.findByText('Enter the 4 digits from the email.')).toBeInTheDocument()
    expect(authService.verifyEmail).not.toHaveBeenCalled()
  })

  it('shows the server message for a wrong or expired code and clears the box', async () => {
    authService.verifyEmail.mockRejectedValue(
      new ApiError('That code is not correct, or it has expired. Check the email or ask for a new code.', {
        status: 400,
        code: 'invalid_code',
      }),
    )
    const user = userEvent.setup()
    renderVerify()
    const box = await screen.findByLabelText('4-digit code')

    await user.type(box, '1111')
    await user.click(screen.getByRole('button', { name: 'Verify email' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/not correct, or it has expired/i)
    expect(box).toHaveValue('')
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
  })

  it('says so when the server cannot be reached', async () => {
    authService.verifyEmail.mockRejectedValue(new ApiError('Cannot reach the HookLens API.', { status: null }))
    const user = userEvent.setup()
    renderVerify()

    await user.type(await screen.findByLabelText('4-digit code'), '1234')
    await user.click(screen.getByRole('button', { name: 'Verify email' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot reach/i)
  })

  it('lets a person who arrives from the login form ask for a new code straight away', async () => {
    authService.resendVerification.mockResolvedValue({})
    const user = userEvent.setup()
    renderVerify({ email: 'sam@example.com' }) // no "code was just sent": no waiting time

    await user.click(await screen.findByRole('button', { name: 'Send a new code' }))

    expect(authService.resendVerification).toHaveBeenCalledWith('sam@example.com')
    expect(await screen.findByText(/new code is on its way/i)).toBeInTheDocument()
  })

  it('asks the person to wait when the server says too many codes were requested', async () => {
    authService.resendVerification.mockRejectedValue(new ApiError('Too many requests', { status: 429 }))
    const user = userEvent.setup()
    renderVerify({ email: 'sam@example.com' })

    await user.click(await screen.findByRole('button', { name: 'Send a new code' }))

    expect(await screen.findByText(/please wait a little/i)).toBeInTheDocument()
  })

  it('asks for the email address first when the page was opened without one', async () => {
    const user = userEvent.setup()
    renderVerify({})
    expect(await screen.findByRole('heading', { name: 'Confirm your email' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByText('Enter your email address.')).toBeInTheDocument()

    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.click(screen.getByRole('button', { name: 'Continue' }))

    expect(await screen.findByLabelText('4-digit code')).toBeInTheDocument()
    expect(screen.getByText(/sam@example\.com/)).toBeInTheDocument()
    expect(authService.resendVerification).not.toHaveBeenCalled()
  })

  it('lets the person correct the address', async () => {
    const user = userEvent.setup()
    renderVerify()

    await user.click(await screen.findByRole('button', { name: 'Wrong address?' }))

    expect(await screen.findByRole('heading', { name: 'Confirm your email' })).toBeInTheDocument()
  })
})
