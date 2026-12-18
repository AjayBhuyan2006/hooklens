import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../ui/ToastProvider'
import DeliveryPanel from './DeliveryPanel'

vi.mock('../../services/captureService', () => ({ listJobs: vi.fn() }))
import { listJobs } from '../../services/captureService'

const attempt = (overrides = {}) => ({
  id: 1,
  capture_id: 5,
  job_id: 3,
  job_attempt: 1,
  attempt_number: 1,
  kind: 'initial',
  status: 'success',
  destination_url: 'https://relay.example.com/inbound',
  response_status_code: 200,
  response_preview: '{"ok":true}',
  error_message: null,
  attempted_at: '2026-12-11T10:00:00Z',
  started_at: '2026-12-11T10:00:01Z',
  completed_at: '2026-12-11T10:00:02Z',
  duration_ms: 842,
  ...overrides,
})

const job = (overrides = {}) => ({
  id: 3,
  capture_id: 5,
  delivery_id: '8d0f2f0e-0000-4000-8000-000000000000',
  job_type: 'initial_delivery',
  status: 'completed',
  destination_url: 'https://relay.example.com/inbound',
  current_attempt: 1,
  max_attempts: 5,
  next_attempt_at: '2026-12-11T10:00:00Z',
  created_at: '2026-12-11T10:00:00Z',
  updated_at: '2026-12-11T10:00:02Z',
  completed_at: '2026-12-11T10:00:02Z',
  attempts: [attempt()],
  ...overrides,
})

function renderPanel(props = {}) {
  render(
    <ToastProvider>
      <DeliveryPanel hookId={1} captureId={5} autoRefreshMs={0} {...props} />
    </ToastProvider>,
  )
  return userEvent.setup()
}

beforeEach(() => vi.resetAllMocks())

describe('DeliveryPanel', () => {
  it('shows a delivered job with its attempt details', async () => {
    listJobs.mockResolvedValue([job()])
    renderPanel()

    expect(screen.getByRole('status')).toBeInTheDocument()
    const section = await screen.findByRole('region', { name: 'Original delivery job 3' })
    expect(within(section).getAllByText('Delivered')[0]).toBeInTheDocument()
    expect(within(section).getByText('Try 1 of 5')).toBeInTheDocument()
    const card = within(section).getByRole('article', { name: 'Attempt 1' })
    expect(within(card).getByText('HTTP 200')).toBeInTheDocument()
    expect(within(card).getByText('842 ms')).toBeInTheDocument()
    expect(within(card).getByText('{"ok":true}')).toBeInTheDocument()
    expect(listJobs).toHaveBeenCalledWith(1, 5, expect.objectContaining({ signal: expect.anything() }))
  })

  it('tells a scheduled retry from a permanent failure', async () => {
    listJobs.mockResolvedValue([
      job({
        id: 10,
        status: 'pending',
        current_attempt: 2,
        next_attempt_at: new Date(Date.now() + 60_000).toISOString(),
        completed_at: null,
        attempts: [
          attempt({ id: 1, status: 'failed', response_status_code: 503, error_message: 'The destination answered with HTTP 503.' }),
          attempt({ id: 2, job_attempt: 2, attempt_number: 2, status: 'failed', response_status_code: 503, error_message: 'The destination answered with HTTP 503.' }),
        ],
      }),
      job({
        id: 11,
        job_type: 'replay',
        status: 'failed',
        current_attempt: 1,
        attempts: [attempt({ id: 3, attempt_number: 3, status: 'failed', response_status_code: 404, error_message: 'The destination answered with HTTP 404.' })],
      }),
    ])
    renderPanel()

    const retrying = await screen.findByRole('region', { name: 'Original delivery job 10' })
    expect(within(retrying).getByText('Retry scheduled')).toBeInTheDocument()
    expect(within(retrying).getByText('Try 2 of 5')).toBeInTheDocument()
    expect(within(retrying).getByText(/Next try/)).toBeInTheDocument()
    expect(within(retrying).getByText(/^in \d+ (second|minute)s?$/)).toBeInTheDocument()
    expect(within(retrying).queryByText('Failed permanently')).not.toBeInTheDocument()
    expect(within(retrying).getAllByRole('article')).toHaveLength(2)

    const failed = screen.getByRole('region', { name: 'Manual replay job 11' })
    expect(within(failed).getByText('Failed permanently')).toBeInTheDocument()
    expect(within(failed).getByText(/will not be retried automatically/)).toBeInTheDocument()
    expect(within(failed).queryByText('Retry scheduled')).not.toBeInTheDocument()
  })

  it('tells the person a waiting job needs the worker', async () => {
    listJobs.mockResolvedValue([job({ status: 'pending', current_attempt: 0, attempts: [], completed_at: null })])
    renderPanel()
    const section = await screen.findByRole('region', { name: /job 3/ })
    expect(within(section).getByText('Waiting')).toBeInTheDocument()
    expect(within(section).getByText(/python -m app\.worker/)).toBeInTheDocument()
    expect(within(section).getByText('Try 0 of 5')).toBeInTheDocument()
  })

  it('explains a connection failure that produced no response', async () => {
    listJobs.mockResolvedValue([
      job({
        status: 'failed',
        attempts: [
          attempt({
            status: 'failed',
            response_status_code: null,
            response_preview: null,
            error_message: 'Could not connect to the destination (refused, unreachable, or a TLS error).',
          }),
        ],
      }),
    ])
    renderPanel()
    const card = await screen.findByRole('article', { name: 'Attempt 1' })
    expect(within(card).getByText('No response')).toBeInTheDocument()
    expect(within(card).getByRole('note')).toHaveTextContent('Could not connect')
    expect(within(card).queryByText(/Destination reply/)).not.toBeInTheDocument()
  })

  it('tells the person a request that was not relayed was only captured', async () => {
    listJobs.mockResolvedValue([])
    renderPanel()
    expect(await screen.findByText('Not relayed')).toBeInTheDocument()
    expect(screen.getByText(/no relay URL/)).toBeInTheDocument()
  })

  it('refreshes on request', async () => {
    listJobs.mockResolvedValueOnce([job({ status: 'processing', attempts: [attempt({ status: 'processing', completed_at: null, response_status_code: null, response_preview: null, duration_ms: null })], completed_at: null })])
    listJobs.mockResolvedValueOnce([job()])
    const user = renderPanel()
    expect((await screen.findAllByText('Sending'))[0]).toBeInTheDocument()
    expect(screen.getByText(/Not finished yet/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Refresh' }))

    expect((await screen.findAllByText('Delivered'))[0]).toBeInTheDocument()
    expect(listJobs).toHaveBeenCalledTimes(2)
  })

  it('refreshes by itself while a job is active, and stops when it is done', async () => {
    listJobs.mockResolvedValueOnce([job({ status: 'pending', current_attempt: 0, attempts: [], completed_at: null })])
    listJobs.mockResolvedValue([job()])
    renderPanel({ autoRefreshMs: 20 })

    expect((await screen.findAllByText('Delivered'))[0]).toBeInTheDocument()
    const calls = listJobs.mock.calls.length
    await new Promise((resolve) => setTimeout(resolve, 80))
    expect(listJobs.mock.calls.length).toBe(calls) // finished: no more polling
  })

  it('keeps the last result when a refresh fails', async () => {
    listJobs.mockResolvedValueOnce([job()])
    listJobs.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    const user = renderPanel()
    await screen.findByRole('region', { name: /job 3/ })

    await user.click(screen.getByRole('button', { name: 'Refresh' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Could not refresh'))
    expect(screen.getByRole('region', { name: /job 3/ })).toBeInTheDocument()
  })

  it('shows an error with a retry button when the API call fails', async () => {
    listJobs.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    listJobs.mockResolvedValueOnce([job()])
    const user = renderPanel()
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the HookLens API')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect((await screen.findAllByText('Delivered'))[0]).toBeInTheDocument()
  })
})
