import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../components/ui/ToastProvider'
import DeliveriesPage from './DeliveriesPage'

vi.mock('../services/captureService', () => ({ listDeliveryJobs: vi.fn(), getJobCounts: vi.fn(), retryJob: vi.fn() }))
import { getJobCounts, listDeliveryJobs, retryJob } from '../services/captureService'

const row = (overrides = {}) => ({
  id: 1,
  capture_id: 40,
  hook_id: 2,
  hook_name: 'Stripe',
  method: 'POST',
  job_type: 'initial_delivery',
  status: 'completed',
  current_attempt: 1,
  max_attempts: 5,
  next_attempt_at: '2026-12-12T10:00:00Z',
  created_at: '2026-12-12T10:00:00Z',
  updated_at: '2026-12-12T10:00:02Z',
  completed_at: '2026-12-12T10:00:02Z',
  ...overrides,
})

const COUNTS = { pending: 1, retrying: 2, processing: 0, completed: 7, failed: 3 }

function renderPage() {
  render(
    <MemoryRouter>
      <ToastProvider>
        <DeliveriesPage autoRefreshMs={0} />
      </ToastProvider>
    </MemoryRouter>,
  )
  return userEvent.setup()
}

beforeEach(() => {
  vi.resetAllMocks()
  getJobCounts.mockResolvedValue(COUNTS)
})

describe('DeliveriesPage', () => {
  it('lists deliveries with distinct states and the real counts', async () => {
    listDeliveryJobs.mockResolvedValue({
      total: 3,
      items: [
        row({ id: 3, status: 'pending', current_attempt: 2, completed_at: null, next_attempt_at: new Date(Date.now() + 30_000).toISOString() }),
        row({ id: 2, status: 'failed', hook_name: null }),
        row({ id: 1 }),
      ],
    })
    renderPage()

    const table = await screen.findByRole('table', { name: 'Deliveries' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(within(rows[0]).getByText('Retry scheduled')).toBeInTheDocument()
    expect(within(rows[0]).getByText('2 of 5')).toBeInTheDocument()
    expect(within(rows[0]).getByText(/in \d+ seconds?/)).toBeInTheDocument()
    expect(within(rows[1]).getByText('Failed permanently')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Untitled hook')).toBeInTheDocument()
    expect(within(rows[2]).getByText('Delivered')).toBeInTheDocument()

    const group = screen.getByRole('group', { name: 'Filter by state' })
    expect(await within(group).findByRole('button', { name: /Failed permanently\s*3/ })).toBeInTheDocument()
    expect(within(group).getByRole('button', { name: /All\s*13/ })).toBeInTheDocument()
  })

  it('filters by state through the API and goes back to the first page', async () => {
    listDeliveryJobs.mockResolvedValue({ total: 0, items: [] })
    const user = renderPage()
    await screen.findByText('No deliveries yet')

    await user.click(screen.getByRole('button', { name: /Retry scheduled/ }))

    await waitFor(() =>
      expect(listDeliveryJobs).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'retrying', skip: 0 })),
    )
    expect(screen.getByRole('button', { name: /Retry scheduled/ })).toHaveAttribute('aria-pressed', 'true')
    expect(await screen.findByText('Nothing in this state')).toBeInTheDocument()
  })

  it('shows an error with a retry button', async () => {
    listDeliveryJobs.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    listDeliveryJobs.mockResolvedValueOnce({ total: 1, items: [row()] })
    const user = renderPage()

    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the HookLens API')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('table', { name: 'Deliveries' })).toBeInTheDocument()
  })

  describe('manual retry', () => {
    const failedRow = (overrides = {}) =>
      row({
        id: 9,
        status: 'failed',
        can_retry: true,
        last_response_status_code: 503,
        last_response_preview: 'upstream down',
        ...overrides,
      })

    it('shows what the destination answered and a Retry button only for retryable failures', async () => {
      listDeliveryJobs.mockResolvedValue({
        total: 2,
        items: [failedRow(), failedRow({ id: 8, can_retry: false, capture_id: 41 })],
      })
      renderPage()
      const table = await screen.findByRole('table', { name: 'Deliveries' })
      expect(within(table).getAllByText(/upstream down/).length).toBe(2)
      expect(within(table).getAllByRole('button', { name: /Retry/ })).toHaveLength(1)
    })

    it('asks for confirmation before anything is sent, and sends nothing when cancelled', async () => {
      listDeliveryJobs.mockResolvedValue({ total: 1, items: [failedRow()] })
      const user = renderPage()
      await user.click(await screen.findByRole('button', { name: 'Retry' }))
      expect(await screen.findByText('Retry this delivery?')).toBeInTheDocument()
      expect(retryJob).not.toHaveBeenCalled()
      await user.click(screen.getByRole('button', { name: 'Cancel' }))
      expect(retryJob).not.toHaveBeenCalled()
    })

    it('retries the job after confirmation and reloads the list', async () => {
      listDeliveryJobs.mockResolvedValue({ total: 1, items: [failedRow()] })
      retryJob.mockResolvedValue({ id: 10, status: 'pending' })
      const user = renderPage()
      await user.click(await screen.findByRole('button', { name: 'Retry' }))
      await user.click(screen.getByRole('button', { name: 'Retry delivery' }))
      await waitFor(() => expect(retryJob).toHaveBeenCalledWith(9))
      await waitFor(() => expect(listDeliveryJobs.mock.calls.length).toBeGreaterThan(1))
    })

    it('shows the server refusal (for example a duplicate) and keeps the dialog open', async () => {
      listDeliveryJobs.mockResolvedValue({ total: 1, items: [failedRow()] })
      retryJob.mockRejectedValue(new Error('This request already has a newer delivery.'))
      const user = renderPage()
      await user.click(await screen.findByRole('button', { name: 'Retry' }))
      await user.click(screen.getByRole('button', { name: 'Retry delivery' }))
      expect(await screen.findByText('This request already has a newer delivery.')).toBeInTheDocument()
      expect(screen.getByText('Retry this delivery?')).toBeInTheDocument()
    })
  })
})
