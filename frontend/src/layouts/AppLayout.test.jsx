import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import AuthProvider from '../auth/AuthProvider'

vi.mock('../services/authService', () => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  register: vi.fn(),
  logout: vi.fn(),
  verifyEmail: vi.fn(),
  resendVerification: vi.fn(),
  getProviders: vi.fn(),
}))
// The pages are tested on their own; here only the shell around them matters.
vi.mock('../pages/DashboardPage', () => ({ default: () => <p>Dashboard page</p> }))
vi.mock('../pages/HooksPage', () => ({ default: () => <p>Hooks page</p> }))
import * as authService from '../services/authService'

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  authService.getProviders.mockResolvedValue({ google: false })
  authService.getCurrentUser.mockResolvedValue({ id: 1, email: 'sam@example.com', created_at: '2030-01-01T00:00:00Z' })
})

describe('app shell', () => {
  it('shows the main navigation to a signed-in user', async () => {
    renderAt('/')
    expect(await screen.findByText('Dashboard page')).toBeInTheDocument()
    const nav = screen.getAllByRole('navigation', { name: 'Main' })[0]
    expect(nav).toHaveTextContent(/hooks/i)
    expect(nav).toHaveTextContent(/settings/i)
  })

  it('shows a not-found page for an unknown address', async () => {
    renderAt('/no/such/page')
    expect(await screen.findByText('This page does not exist')).toBeInTheDocument()
  })

  it('has a mobile menu that opens, closes with Escape and closes after navigating', async () => {
    const user = userEvent.setup()
    renderAt('/')
    await screen.findByText('Dashboard page')
    expect(document.getElementById('mobile-menu')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Open menu' }))
    expect(document.getElementById('mobile-menu')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Open menu' })).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(document.getElementById('mobile-menu')).toBeNull())

    await user.click(screen.getByRole('button', { name: 'Open menu' }))
    const mobile = document.getElementById('mobile-menu')
    await user.click(mobile.querySelector('a[href="/hooks"]'))
    expect(await screen.findByText('Hooks page')).toBeInTheDocument()
    await waitFor(() => expect(document.getElementById('mobile-menu')).toBeNull())
  })

  it('offers a skip link to the main content', async () => {
    renderAt('/')
    await screen.findByText('Dashboard page')
    expect(screen.getByText('Skip to content')).toHaveAttribute('href', '#main')
  })
})
