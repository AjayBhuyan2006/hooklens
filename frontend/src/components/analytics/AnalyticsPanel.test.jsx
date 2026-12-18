import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AnalyticsPanel from './AnalyticsPanel'

// jsdom has no layout, so the charts cannot size themselves; render their children as plain boxes.
vi.mock('recharts', () => {
  const Box = ({ children }) => <div>{children}</div>
  const Nothing = () => null
  return {
    ResponsiveContainer: Box, LineChart: Box, BarChart: Box, Bar: Box,
    Line: Nothing, XAxis: Nothing, YAxis: Nothing, CartesianGrid: Nothing, Tooltip: Nothing, Cell: Nothing,
  }
})
vi.mock('../../services/analyticsService', () => ({ getOverview: vi.fn() }))
import { getOverview } from '../../services/analyticsService'

const overview = (overrides = {}) => ({
  range: { start: '2026-12-08T00:00:00Z', end: '2026-12-15T00:00:00Z', bucket: 'day', timezone: 'UTC' },
  total_hooks: 4,
  active_hooks: 3,
  total_captures: 120,
  deliveries: { completed: 90, failed: 10, pending: 5, success_rate: 0.9 },
  volume: [{ bucket: '2026-12-14T00:00:00', count: 12 }],
  top_hooks: [{ hook_id: 1, name: 'Stripe', count: 80 }],
  methods: [{ method: 'POST', count: 100 }, { method: 'GET', count: 20 }],
  recent_failures: [
    { job_id: 5, capture_id: 77, hook_id: 1, hook_name: 'Stripe', method: 'POST', failed_at: '2026-12-14T10:00:00Z', attempts: 3, last_response_status_code: 503, last_error: null },
  ],
  ...overrides,
})

function renderPanel() {
  render(<MemoryRouter><AnalyticsPanel /></MemoryRouter>)
  return userEvent.setup()
}

beforeEach(() => vi.resetAllMocks())

describe('AnalyticsPanel', () => {
  it('shows the numbers the server computed, without calculating anything itself', async () => {
    getOverview.mockResolvedValue(overview())
    renderPanel()
    expect(await screen.findByText('120')).toBeInTheDocument()
    expect(screen.getByText('90%')).toBeInTheDocument()
    expect(screen.getByText('3 active')).toBeInTheDocument()
    expect(screen.getByText('90 delivered · 10 failed · 5 pending')).toBeInTheDocument()
    expect(screen.getByText('Stripe', { selector: 'a' })).toHaveAttribute('href', '/hooks/1')
    expect(screen.getByText(/Destination replied 503/)).toBeInTheDocument()
  })

  it('handles an empty account honestly: dash for the rate, empty messages, no fake numbers', async () => {
    getOverview.mockResolvedValue(
      overview({
        total_hooks: 0, active_hooks: 0, total_captures: 0,
        deliveries: { completed: 0, failed: 0, pending: 0, success_rate: null },
        volume: [], top_hooks: [], methods: [], recent_failures: [],
      }),
    )
    renderPanel()
    expect(await screen.findByText('No requests in this range')).toBeInTheDocument()
    expect(screen.getByText('No finished deliveries yet')).toBeInTheDocument()
    expect(screen.getByText('–')).toBeInTheDocument()
    expect(screen.getByText('No hook received a request in this range.')).toBeInTheDocument()
    expect(screen.getByText('No failed deliveries in this range.')).toBeInTheDocument()
  })

  it('asks again with a new range when a preset is chosen', async () => {
    getOverview.mockResolvedValue(overview())
    const user = renderPanel()
    await screen.findByText('120')
    const first = getOverview.mock.calls[0][0]
    await user.click(screen.getByRole('button', { name: 'Last 24 hours' }))
    await waitFor(() => expect(getOverview.mock.calls.length).toBeGreaterThan(1))
    const last = getOverview.mock.calls.at(-1)[0]
    expect(new Date(last.end) - new Date(last.start)).toBe(24 * 3_600_000)
    expect(new Date(first.end) - new Date(first.start)).toBe(7 * 24 * 3_600_000)
  })

  it('rejects an invalid custom range without calling the server', async () => {
    getOverview.mockResolvedValue(overview())
    const user = renderPanel()
    await screen.findByText('120')
    const calls = getOverview.mock.calls.length
    await user.click(screen.getByRole('button', { name: 'Apply range' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose both')
    expect(getOverview.mock.calls.length).toBe(calls)
  })

  it('shows an error with a retry when the statistics cannot be loaded', async () => {
    getOverview.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    getOverview.mockResolvedValueOnce(overview())
    const user = renderPanel()
    expect(await screen.findByText('Could not load statistics')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /try again|retry/i }))
    expect(await screen.findByText('120')).toBeInTheDocument()
    expect(within(screen.getByLabelText('Analytics')).queryByText('Could not load statistics')).toBeNull()
  })
})
