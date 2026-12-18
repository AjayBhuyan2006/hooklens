import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RequestsPage from './RequestsPage'

vi.mock('../services/captureService', () => ({ searchCaptures: vi.fn() }))
vi.mock('../services/hookService', () => ({ listHooks: vi.fn() }))
import { searchCaptures } from '../services/captureService'
import { listHooks } from '../services/hookService'

const capture = (id, overrides = {}) => ({
  id,
  hook_id: 2,
  hook_name: 'Stripe',
  method: 'POST',
  path: '/hook/abcdefghijklmnopqrstuvwxyz0123456789',
  ip_address: '203.0.113.7',
  content_type: 'application/json',
  event_name: 'invoice.paid',
  body_size: 10,
  received_at: '2026-12-14T10:00:00Z',
  delivery_status: 'failed',
  ...overrides,
})

function renderPage() {
  render(
    <MemoryRouter>
      <RequestsPage />
    </MemoryRouter>,
  )
  return userEvent.setup()
}

const lastFilters = () => searchCaptures.mock.calls.at(-1)[0]
const lastPaging = () => searchCaptures.mock.calls.at(-1)[1]

beforeEach(() => {
  vi.resetAllMocks()
  listHooks.mockResolvedValue({ items: [{ id: 2, name: 'Stripe' }], total: 1 })
  searchCaptures.mockResolvedValue({ items: [capture(1)], total: 1 })
})

describe('RequestsPage', () => {
  it('loads the newest requests first without any filter and shows the event name', async () => {
    renderPage()
    expect(await screen.findByText('invoice.paid')).toBeInTheDocument()
    expect(lastFilters().sort).toBe('received_desc')
    expect(lastFilters().methods).toEqual([])
    expect(lastPaging()).toMatchObject({ skip: 0, limit: 20 })
  })

  it('sends every filter to the server and returns to the first page', async () => {
    const user = renderPage()
    await screen.findByText('invoice.paid')
    await user.selectOptions(screen.getByLabelText('Hook'), '2')
    await user.type(screen.getByLabelText('Path contains'), '/orders')
    await user.type(screen.getByLabelText('Sender IP'), '203.0.113.7')
    await user.type(screen.getByLabelText('Content type'), 'application/json')
    await user.type(screen.getByLabelText('Event name'), 'push')
    await user.selectOptions(screen.getByLabelText('Delivery status'), 'failed')
    await user.type(screen.getByLabelText('Destination replied with'), '503')
    await user.click(screen.getByRole('button', { name: 'POST' }))
    await user.click(screen.getByRole('button', { name: 'PUT' }))
    await user.click(screen.getByRole('button', { name: 'Search' }))

    await waitFor(() => expect(lastFilters().event).toBe('push'))
    expect(lastFilters()).toMatchObject({
      hookId: '2',
      methods: ['POST', 'PUT'],
      path: '/orders',
      ip: '203.0.113.7',
      contentType: 'application/json',
      deliveryStatus: 'failed',
      responseStatus: '503',
    })
    expect(lastPaging().skip).toBe(0)
  })

  it('does not call the server for an invalid response status and says why', async () => {
    const user = renderPage()
    await screen.findByText('invoice.paid')
    const calls = searchCaptures.mock.calls.length
    await user.type(screen.getByLabelText('Destination replied with'), '99')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Use a number from 100 to 599.')).toBeInTheDocument()
    expect(searchCaptures.mock.calls.length).toBe(calls)
  })

  it('shows a friendly empty state with a reset when nothing matches', async () => {
    searchCaptures.mockResolvedValueOnce({ items: [capture(1)], total: 1 })
    searchCaptures.mockResolvedValue({ items: [], total: 0 })
    const user = renderPage()
    await screen.findByText('invoice.paid')
    await user.type(screen.getByLabelText('Event name'), 'nothing')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No request matches these filters')).toBeInTheDocument()

    searchCaptures.mockResolvedValue({ items: [capture(1)], total: 1 })
    await user.click(screen.getAllByRole('button', { name: /Reset filters/ })[0])
    await waitFor(() => expect(lastFilters().event).toBe(''))
    expect(screen.getByLabelText('Event name')).toHaveValue('')
    expect(await screen.findByText('invoice.paid')).toBeInTheDocument()
  })

  it('sorts at once and pages with skip', async () => {
    searchCaptures.mockResolvedValue({ items: [capture(1)], total: 45 })
    const user = renderPage()
    await screen.findByText('1–20 of 45')
    await user.click(screen.getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(lastPaging().skip).toBe(20))
    await user.selectOptions(screen.getByLabelText('Sort'), 'received_asc')
    await waitFor(() => expect(lastFilters().sort).toBe('received_asc'))
    expect(lastPaging().skip).toBe(0)
  })

  it('shows an error with a retry', async () => {
    searchCaptures.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    const user = renderPage()
    expect(await screen.findByText('Could not search requests')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /try again|retry/i }))
    expect(await screen.findByText('invoice.paid')).toBeInTheDocument()
    expect(within(document.body).queryByText('Could not search requests')).toBeNull()
  })
})
