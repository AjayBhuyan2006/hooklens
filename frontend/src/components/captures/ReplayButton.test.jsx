import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../ui/ToastProvider'
import ReplayButton from './ReplayButton'

vi.mock('../../services/captureService', () => ({
  getReplayPreview: vi.fn(),
  listJobs: vi.fn(),
  replayCapture: vi.fn(),
}))
import { getReplayPreview, listJobs, replayCapture } from '../../services/captureService'

const preview = (overrides = {}) => ({
  can_replay: true,
  blocked_reason: null,
  destination_url: 'https://relay.example.com/inbound',
  method: 'POST',
  can_override_headers: true,
  stored_secret_headers: [],
  unavailable_headers: [],
  ...overrides,
})

const tryRow = (overrides = {}) => ({
  id: 1,
  job_id: 7,
  job_attempt: 1,
  attempt_number: 2,
  kind: 'replay',
  status: 'success',
  response_status_code: 200,
  error_message: null,
  ...overrides,
})

// A delivery job as the API returns it (a replay that nobody has picked up yet).
const attempt = (overrides = {}) => ({
  id: 7,
  capture_id: 5,
  job_type: 'replay',
  status: 'pending',
  destination_url: 'https://relay.example.com/inbound',
  current_attempt: 0,
  max_attempts: 5,
  attempts: [],
  ...overrides,
})

function renderButton(props = {}) {
  const handlers = { onStarted: vi.fn(), onFinished: vi.fn() }
  render(
    <ToastProvider>
      <ReplayButton hookId={1} captureId={5} pollIntervalMs={5} {...handlers} {...props} />
    </ToastProvider>,
  )
  return { user: userEvent.setup(), ...handlers }
}

async function openDialog(user) {
  await user.click(screen.getByRole('button', { name: 'Replay' }))
  return screen.findByRole('dialog', { name: 'Replay this request?' })
}

beforeEach(() => vi.resetAllMocks())

describe('ReplayButton', () => {
  it('asks for confirmation and explains the risk before anything is sent', async () => {
    getReplayPreview.mockResolvedValue(preview())
    const { user } = renderButton()

    const dialog = await openDialog(user)

    expect(await within(dialog).findByText('https://relay.example.com/inbound')).toBeInTheDocument()
    expect(within(dialog).getByText('The destination may process this event twice.')).toBeInTheDocument()
    expect(within(dialog).getByText(/handles repeated events safely/)).toBeInTheDocument()
    expect(within(dialog).getByText(/original sender is not contacted/)).toBeInTheDocument()
    expect(replayCapture).not.toHaveBeenCalled()
  })

  it('does nothing when the person cancels', async () => {
    getReplayPreview.mockResolvedValue(preview())
    const { user, onStarted } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(replayCapture).not.toHaveBeenCalled()
    expect(onStarted).not.toHaveBeenCalled()
  })

  it('shows a loading state while starting, then reports a delivered replay', async () => {
    getReplayPreview.mockResolvedValue(preview())
    let accept
    replayCapture.mockReturnValue(new Promise((resolve) => (accept = resolve)))
    listJobs.mockResolvedValue([
      attempt({ id: 1, job_type: 'initial_delivery', status: 'completed', current_attempt: 1 }),
      attempt({ status: 'completed', current_attempt: 1, attempts: [tryRow()] }),
    ])
    const { user, onStarted, onFinished } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')

    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    expect(within(dialog).getByRole('button', { name: 'Replay request' })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled()
    expect(replayCapture).toHaveBeenCalledWith(1, 5, {})

    accept(attempt())

    expect(await screen.findByText('Replay queued.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(onStarted).toHaveBeenCalledWith(expect.objectContaining({ id: 7, job_type: 'replay' }))
    expect(await screen.findByText('Replay delivered (HTTP 200).')).toBeInTheDocument()
    expect(onFinished).toHaveBeenCalledWith(expect.objectContaining({ id: 7, status: 'completed' }))
  })

  it('says a retry is scheduled when the first try failed but tries are left', async () => {
    getReplayPreview.mockResolvedValue(preview())
    replayCapture.mockResolvedValue(attempt())
    listJobs.mockResolvedValue([
      attempt({
        status: 'pending',
        current_attempt: 1,
        attempts: [tryRow({ status: 'failed', response_status_code: 503, error_message: 'HTTP 503' })],
      }),
    ])
    const { user, onFinished } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')
    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    expect(await screen.findByText(/will retry it automatically/)).toBeInTheDocument()
    expect(screen.queryByText(/failed permanently/)).not.toBeInTheDocument()
    expect(onFinished).toHaveBeenCalledTimes(1)
  })

  it('explains that headers cannot be added when the server has no encryption key', async () => {
    getReplayPreview.mockResolvedValue(
      preview({ can_override_headers: false, unavailable_headers: ['authorization'] }),
    )
    const { user } = renderButton()
    const dialog = await openDialog(user)

    expect(await within(dialog).findByText(/RELAY_SECRET_KEY/)).toBeInTheDocument()
    expect(within(dialog).queryByLabelText('authorization')).not.toBeInTheDocument()
  })

  it('reports a failed replay with the reason', async () => {
    getReplayPreview.mockResolvedValue(preview())
    replayCapture.mockResolvedValue(attempt())
    listJobs
      .mockResolvedValueOnce([attempt({ status: 'processing', current_attempt: 1 })])
      .mockResolvedValue([
        attempt({
          status: 'failed',
          current_attempt: 1,
          attempts: [tryRow({ status: 'failed', response_status_code: 500, error_message: 'The destination answered with HTTP 500.' })],
        }),
      ])
    const { user, onFinished } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')
    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    expect(await screen.findByText(/Replay failed permanently\. The destination answered with HTTP 500\./)).toBeInTheDocument()
    expect(onFinished).toHaveBeenCalledTimes(1)
  })

  it('keeps polling after a poll that fails', async () => {
    getReplayPreview.mockResolvedValue(preview())
    replayCapture.mockResolvedValue(attempt())
    listJobs
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValue([attempt({ status: 'completed', current_attempt: 1, attempts: [tryRow({ response_status_code: 204 })] })])
    const { user } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')
    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    expect(await screen.findByText('Replay delivered (HTTP 204).')).toBeInTheDocument()
  })

  it('explains why a replay is not possible and disables the button', async () => {
    getReplayPreview.mockResolvedValue(
      preview({ can_replay: false, blocked_reason: 'This hook is inactive. Activate it to replay requests.' }),
    )
    const { user } = renderButton()
    const dialog = await openDialog(user)

    expect(await within(dialog).findByRole('note')).toHaveTextContent('This hook is inactive')
    expect(within(dialog).getByRole('button', { name: 'Replay request' })).toBeDisabled()
    expect(within(dialog).queryByText('The destination may process this event twice.')).not.toBeInTheDocument()
  })

  it('lists credentials that are unavailable and sends only the values that were typed', async () => {
    getReplayPreview.mockResolvedValue(
      preview({
        unavailable_headers: ['authorization', 'x-api-key'],
        stored_secret_headers: ['cookie'],
      }),
    )
    replayCapture.mockResolvedValue(attempt())
    listJobs.mockResolvedValue([attempt({ status: 'completed', current_attempt: 1, attempts: [tryRow()] })])
    const { user } = renderButton()
    const dialog = await openDialog(user)

    const authorization = await within(dialog).findByLabelText('authorization')
    expect(authorization).toHaveAttribute('type', 'password') // not shown on screen
    expect(within(dialog).getByLabelText('x-api-key')).toHaveValue('')
    expect(within(dialog).getByText(/never kept these credentials/)).toBeInTheDocument()
    expect(within(dialog).getByText(/encrypted storage/)).toHaveTextContent('cookie')

    await user.type(authorization, 'Bearer fresh')
    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    await waitFor(() => expect(replayCapture).toHaveBeenCalledWith(1, 5, { authorization: 'Bearer fresh' }))
  })

  it('shows the server message and stays open when the replay is refused', async () => {
    getReplayPreview.mockResolvedValue(preview())
    replayCapture.mockRejectedValueOnce(
      Object.assign(new Error('This request is still being delivered. Wait for it to finish before replaying.'), { status: 409 }),
    )
    const { user, onStarted } = renderButton()
    const dialog = await openDialog(user)
    await within(dialog).findByText('POST')

    await user.click(within(dialog).getByRole('button', { name: 'Replay request' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('still being delivered')
    expect(onStarted).not.toHaveBeenCalled()
    expect(within(dialog).getByRole('button', { name: 'Replay request' })).toBeEnabled()
  })

  it('shows an error with a retry when the check cannot be loaded', async () => {
    getReplayPreview.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    getReplayPreview.mockResolvedValueOnce(preview())
    const { user } = renderButton()
    const dialog = await openDialog(user)

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Cannot reach the HookLens API')
    expect(within(dialog).getByRole('button', { name: 'Replay request' })).toBeDisabled()

    await user.click(within(dialog).getByRole('button', { name: 'Try again' }))
    expect(await within(dialog).findByText('POST')).toBeInTheDocument()
  })
})
