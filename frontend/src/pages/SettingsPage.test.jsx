import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../components/ui/ToastProvider'
import SettingsPage from './SettingsPage'

vi.mock('../services/retentionService', () => ({ getRetention: vi.fn(), setRetention: vi.fn() }))
import { getRetention, setRetention } from '../services/retentionService'

const state = (overrides = {}) => ({
  enabled: false, effective_days: null, own_days: null, server_default_days: null,
  max_days: 365, last_run_at: null, last_run_status: null, ...overrides,
})

function renderPage() {
  render(
    <MemoryRouter>
      <ToastProvider>
        <SettingsPage />
      </ToastProvider>
    </MemoryRouter>,
  )
  return userEvent.setup()
}

beforeEach(() => vi.resetAllMocks())

describe('SettingsPage retention', () => {
  it('says requests are kept forever by default', async () => {
    getRetention.mockResolvedValue(state())
    renderPage()
    expect(await screen.findByText(/kept until you delete them/)).toBeInTheDocument()
  })

  it('saves a number of days and shows the new policy', async () => {
    getRetention.mockResolvedValue(state())
    setRetention.mockResolvedValue(state({ enabled: true, effective_days: 14, own_days: 14 }))
    const user = renderPage()
    await user.type(await screen.findByLabelText('Delete requests older than (days)'), '14')
    await user.click(screen.getByRole('button', { name: 'Save retention' }))
    await waitFor(() => expect(setRetention).toHaveBeenCalledWith(14))
    expect(await screen.findByText(/older than 14 days are deleted \(your setting\)/)).toBeInTheDocument()
  })

  it('blocks invalid values on the client and never calls the server', async () => {
    getRetention.mockResolvedValue(state())
    const user = renderPage()
    const field = await screen.findByLabelText('Delete requests older than (days)')
    await user.type(field, '999')
    expect(await screen.findByText('At most 365 days.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save retention' })).toBeDisabled()
    expect(setRetention).not.toHaveBeenCalled()
  })

  it('an empty field goes back to the server default (null)', async () => {
    getRetention.mockResolvedValue(state({ enabled: true, effective_days: 7, own_days: 7, server_default_days: 90 }))
    setRetention.mockResolvedValue(state({ enabled: true, effective_days: 90, server_default_days: 90 }))
    const user = renderPage()
    const field = await screen.findByLabelText('Delete requests older than (days)')
    await user.clear(field)
    await user.click(screen.getByRole('button', { name: 'Save retention' }))
    await waitFor(() => expect(setRetention).toHaveBeenCalledWith(null))
    expect(await screen.findByText(/90 days are deleted \(the server default\)/)).toBeInTheDocument()
  })

  it('shows the server error and keeps the typed value', async () => {
    getRetention.mockResolvedValue(state())
    setRetention.mockRejectedValue(new Error('Retention can be at most 30 days.'))
    const user = renderPage()
    const field = await screen.findByLabelText('Delete requests older than (days)')
    await user.type(field, '40')
    await user.click(screen.getByRole('button', { name: 'Save retention' }))
    expect(await screen.findByText('Retention can be at most 30 days.')).toBeInTheDocument()
    expect(field).toHaveValue('40')
  })
})
