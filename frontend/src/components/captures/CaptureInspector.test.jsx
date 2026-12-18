import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import ToastProvider from '../ui/ToastProvider'
import CaptureInspector from './CaptureInspector'

const base = {
  id: 5,
  hook_id: 1,
  method: 'POST',
  path: '/hook/abcdefghijklmnopqrstuvwxyz',
  ip_address: '203.0.113.9',
  content_type: 'application/json',
  body_size: 17,
  received_at: '2026-12-10T10:00:00Z',
  headers: { 'content-type': 'application/json', authorization: '[REDACTED]', 'x-id': '42' },
  query_params: { tag: ['a', 'b'], empty: [''] },
  body: '{"a":1,"b":[true]}',
  body_encoding: 'utf-8',
}

function renderInspector(overrides = {}) {
  render(
    <ToastProvider>
      <CaptureInspector capture={{ ...base, ...overrides }} />
    </ToastProvider>,
  )
  return userEvent.setup()
}

vi.mock('../../services/captureService', () => ({
  getReplayPreview: vi.fn(),
  listJobs: vi.fn(),
  replayCapture: vi.fn(),
}))
import { getReplayPreview, listJobs, replayCapture } from '../../services/captureService'

describe('CaptureInspector', () => {
  it('replays from the inspector and opens the Delivery tab with the new job', async () => {
    const replayJob = {
      id: 9, capture_id: 5, delivery_id: 'd', job_type: 'replay', status: 'completed',
      destination_url: 'https://relay.example.com/in', current_attempt: 1, max_attempts: 5,
      next_attempt_at: '2026-12-12T10:00:00Z', created_at: '2026-12-12T10:00:00Z',
      updated_at: '2026-12-12T10:00:01Z', completed_at: '2026-12-12T10:00:01Z',
      attempts: [{
        id: 9, capture_id: 5, job_id: 9, job_attempt: 1, attempt_number: 2, kind: 'replay',
        status: 'success', destination_url: 'https://relay.example.com/in', response_status_code: 200,
        response_preview: null, error_message: null, attempted_at: '2026-12-12T10:00:00Z',
        started_at: '2026-12-12T10:00:00Z', completed_at: '2026-12-12T10:00:01Z', duration_ms: 90,
      }],
    }
    getReplayPreview.mockResolvedValue({
      can_replay: true, blocked_reason: null, destination_url: 'https://relay.example.com/in',
      method: 'POST', can_override_headers: true, stored_secret_headers: [], unavailable_headers: [],
    })
    replayCapture.mockResolvedValue({ ...replayJob, status: 'pending', current_attempt: 0, attempts: [] })
    listJobs.mockResolvedValue([replayJob])
    const user = renderInspector()

    await user.click(screen.getByRole('button', { name: 'Replay' }))
    await user.click(await screen.findByRole('button', { name: 'Replay request' }))

    expect(await screen.findByRole('tab', { name: 'Delivery', selected: true })).toBeInTheDocument()
    expect(await screen.findByRole('article', { name: 'Attempt 2' })).toBeInTheDocument()
    expect(replayCapture).toHaveBeenCalledWith(1, 5, {})
  })

  it('starts on the overview and masks the token in the path', () => {
    renderInspector()
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('203.0.113.9')).toBeInTheDocument()
    expect(screen.queryByText(base.path)).not.toBeInTheDocument()
  })

  it('lists headers and shows redacted values as redacted', async () => {
    const user = renderInspector()
    await user.click(screen.getByRole('tab', { name: /Headers/ }))
    expect(screen.getByText('x-id')).toBeInTheDocument()
    expect(screen.getByText('redacted')).toBeInTheDocument()
    expect(screen.queryByText('[REDACTED]')).not.toBeInTheDocument()
  })

  it('shows every value of a repeated query parameter', async () => {
    const user = renderInspector()
    await user.click(screen.getByRole('tab', { name: /Query params/ }))
    expect(screen.getByText('a')).toBeInTheDocument()
    expect(screen.getByText('b')).toBeInTheDocument()
    expect(screen.getByText('(empty)')).toBeInTheDocument()
  })

  it('pretty-prints JSON bodies', async () => {
    const user = renderInspector()
    await user.click(screen.getByRole('tab', { name: 'Body' }))
    const pre = document.querySelector('pre')
    expect(pre.textContent).toBe('{\n  "a": 1,\n  "b": [\n    true\n  ]\n}')
  })

  it('shows invalid JSON as plain text instead of failing', async () => {
    const user = renderInspector({ body: '{"a":', body_size: 5 })
    await user.click(screen.getByRole('tab', { name: 'Body' }))
    expect(document.querySelector('pre').textContent).toBe('{"a":')
    expect(screen.getByText(/Text ·/)).toBeInTheDocument()
  })

  it('handles an empty body', async () => {
    const user = renderInspector({ body: '', body_size: 0 })
    await user.click(screen.getByRole('tab', { name: 'Body' }))
    expect(screen.getByText('No body')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy body' })).not.toBeInTheDocument()
  })

  it('shows a hex dump for binary bodies and copies the base64', async () => {
    const user = renderInspector({ body: 'AAEC/w==', body_encoding: 'base64', body_size: 4, content_type: 'application/octet-stream' })
    const writeText = vi.spyOn(navigator.clipboard, 'writeText')
    await user.click(screen.getByRole('tab', { name: 'Body' }))
    expect(screen.getByText(/binary or not valid text/)).toBeInTheDocument()
    expect(document.querySelector('pre').textContent).toContain('00 01 02 ff')
    await user.click(screen.getByRole('button', { name: 'Copy base64' }))
    expect(writeText).toHaveBeenCalledWith('AAEC/w==')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('copies headers as name: value lines', async () => {
    const user = renderInspector()
    const writeText = vi.spyOn(navigator.clipboard, 'writeText')
    await user.click(screen.getByRole('tab', { name: /Headers/ }))
    await user.click(screen.getByRole('button', { name: 'Copy headers' }))
    expect(writeText.mock.calls[0][0]).toContain('content-type: application/json')
  })
})
