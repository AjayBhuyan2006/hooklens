import { render, screen, waitFor } from '@testing-library/react'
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
    expect(screen.getByText(/sam@example\.com/)).toBeInTheDocument()
    expect(screen.queryByText('Overview page')).not.toBeInTheDocument()
    expect(authService.register).toHaveBeenCalledWith({
      email: 'sam@example.com',
      password: 'long enough password',
    })
  })

  it('can ask for a new confirmation link from the check-your-email screen', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.register.mockResolvedValue({ email: 'sam@example.com', verification_required: true })
    authService.resendVerification.mockResolvedValue({})
    const user = userEvent.setup()
    renderApp('/register')
    await screen.findByRole('heading', { name: 'Create your account' })
    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.type(screen.getByLabelText('Password'), 'long enough password')
    await user.type(screen.getByLabelText('Repeat password'), 'long enough password')
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    await user.click(await screen.findByRole('button', { name: 'Send a new link' }))

    expect(authService.resendVerification).toHaveBeenCalledWith('sam@example.com')
    expect(await screen.findByText(/new link is on its way/i)).toBeInTheDocument()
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

  it('explains an unconfirmed account and offers a new link', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.login.mockRejectedValue(
      new ApiError('Confirm your email address first. Check your inbox for the link.', {
        status: 403,
        code: 'email_not_verified',
      }),
    )
    authService.resendVerification.mockResolvedValue({})
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await submitLogin(user)

    expect(await screen.findByRole('alert')).toHaveTextContent(/confirm your email address first/i)
    await user.click(screen.getByRole('button', { name: 'Send a new link' }))
    expect(authService.resendVerification).toHaveBeenCalledWith('sam@example.com')
    expect(await screen.findByText(/new link is on its way/i)).toBeInTheDocument()
  })

  it('does not offer a new link for an ordinary wrong password', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.login.mockRejectedValue(new ApiError('Incorrect email or password', { status: 401 }))
    const user = userEvent.setup()
    renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })

    await submitLogin(user)

    await screen.findByRole('alert')
    expect(screen.queryByRole('button', { name: 'Send a new link' })).not.toBeInTheDocument()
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

describe('verify email page', () => {
  it('confirms the address with the token from the link and offers to sign in', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.verifyEmail.mockResolvedValue({ email_verified: true })

    renderApp('/verify-email?token=abc123')

    expect(await screen.findByRole('heading', { name: 'Email confirmed' })).toBeInTheDocument()
    expect(authService.verifyEmail).toHaveBeenCalledWith('abc123')
    expect(screen.getByRole('link', { name: 'Go to sign in' })).toHaveAttribute('href', '/login')
  })

  it('says so when the link has expired and lets the person ask for a new one', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.verifyEmail.mockRejectedValue(
      new ApiError('This link has expired. Request a new one.', { status: 400, code: 'token_expired' }),
    )
    authService.resendVerification.mockResolvedValue({})
    const user = userEvent.setup()
    renderApp('/verify-email?token=old')

    expect(await screen.findByRole('heading', { name: 'This link has expired' })).toBeInTheDocument()
    await user.type(screen.getByLabelText('Email'), 'sam@example.com')
    await user.click(screen.getByRole('button', { name: 'Send a new link' }))

    expect(authService.resendVerification).toHaveBeenCalledWith('sam@example.com')
    expect(await screen.findByRole('status')).toHaveTextContent(/new link is on its way/i)
  })

  it('treats an invalid or used link as not working', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.verifyEmail.mockRejectedValue(
      new ApiError('This link is not valid or was already used.', { status: 400, code: 'invalid_token' }),
    )

    renderApp('/verify-email?token=junk')

    expect(await screen.findByRole('heading', { name: 'This link does not work' })).toBeInTheDocument()
  })

  it('does not call the API when the link has no token', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)

    renderApp('/verify-email')

    expect(await screen.findByRole('heading', { name: 'This link does not work' })).toBeInTheDocument()
    expect(authService.verifyEmail).not.toHaveBeenCalled()
  })

  it('validates the email before asking for a new link', async () => {
    authService.getCurrentUser.mockRejectedValue(NOT_SIGNED_IN)
    authService.verifyEmail.mockRejectedValue(new ApiError('x', { status: 400, code: 'invalid_token' }))
    const user = userEvent.setup()
    renderApp('/verify-email?token=junk')
    await screen.findByRole('heading', { name: 'This link does not work' })

    await user.click(screen.getByRole('button', { name: 'Send a new link' }))

    expect(await screen.findByText('Enter your email address.')).toBeInTheDocument()
    expect(authService.resendVerification).not.toHaveBeenCalled()
  })
})
