import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../components/ui/ToastProvider'
import HooksPage from './HooksPage'

vi.mock('../services/hookService', () => ({
  listHooks: vi.fn(),
  createHook: vi.fn(),
  updateHook: vi.fn(),
  deleteHook: vi.fn(),
}))
import { deleteHook, listHooks } from '../services/hookService'

const hook = (id, name) => ({
  id,
  name,
  token: `token-${id}-xxxxxxxxxxxxxxxx`,
  webhook_url: `http://localhost:8000/hook/token-${id}-xxxxxxxxxxxxxxxx`,
  relay_url: null,
  is_active: true,
  created_at: '2026-12-10T10:00:00Z',
})

function renderPage() {
  render(
    <MemoryRouter>
      <ToastProvider>
        <HooksPage />
      </ToastProvider>
    </MemoryRouter>,
  )
  return userEvent.setup()
}

beforeEach(() => vi.clearAllMocks())

describe('HooksPage', () => {
  it('shows an empty state with a create action', async () => {
    listHooks.mockResolvedValue({ items: [], total: 0 })
    renderPage()
    expect(await screen.findByText('No hooks yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create your first hook' })).toBeInTheDocument()
  })

  it('shows the API error and retries', async () => {
    listHooks.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the HookLens API'), { status: null }))
    listHooks.mockResolvedValueOnce({ items: [hook(1, 'Orders')], total: 1 })
    const user = renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the HookLens API')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Orders')).toBeInTheDocument()
  })

  it('does not delete when the confirmation is cancelled', async () => {
    listHooks.mockResolvedValue({ items: [hook(1, 'Orders')], total: 1 })
    const user = renderPage()
    await user.click(await screen.findByRole('button', { name: 'Delete Orders' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('cannot be undone')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(deleteHook).not.toHaveBeenCalled()
    expect(screen.getByText('Orders')).toBeInTheDocument()
  })

  it('deletes after confirmation and refreshes the list', async () => {
    listHooks.mockResolvedValueOnce({ items: [hook(1, 'Orders'), hook(2, 'Billing')], total: 2 })
    listHooks.mockResolvedValueOnce({ items: [hook(2, 'Billing')], total: 1 })
    deleteHook.mockResolvedValue()
    const user = renderPage()
    await user.click(await screen.findByRole('button', { name: 'Delete Orders' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete hook' }))
    await waitFor(() => expect(screen.queryByText('Orders')).not.toBeInTheDocument())
    expect(deleteHook).toHaveBeenCalledWith(1)
    expect(screen.getByText('Billing')).toBeInTheDocument()
    expect(screen.getByText('Hook deleted')).toBeInTheDocument()
  })

  it('keeps the dialog open and explains when deleting fails', async () => {
    listHooks.mockResolvedValue({ items: [hook(1, 'Orders')], total: 1 })
    deleteHook.mockRejectedValue(new Error('Hook not found'))
    const user = renderPage()
    await user.click(await screen.findByRole('button', { name: 'Delete Orders' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete hook' }))
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('Hook not found')
  })

  it('shows capture count, last request and relay status for each hook', async () => {
    listHooks.mockResolvedValue({
      items: [
        { ...hook(1, 'Orders'), capture_count: 12, last_capture_at: '2026-12-14T10:00:00Z', relay_status: 'active' },
        { ...hook(2, 'Quiet'), capture_count: 0, last_capture_at: null, relay_status: 'not_configured' },
      ],
      total: 2,
    })
    renderPage()
    const table = await screen.findByRole('table')
    expect(within(table).getByText('12')).toBeInTheDocument()
    expect(within(table).getByText('Relaying')).toBeInTheDocument()
    expect(within(table).getByText('Never')).toBeInTheDocument()
    expect(within(table).getByText('No relay')).toBeInTheDocument()
  })

  it('searches by name, filters by status and sorts through the API', async () => {
    listHooks.mockResolvedValue({ items: [hook(1, 'Orders')], total: 1 })
    const user = renderPage()
    await screen.findByText('Orders')
    await user.type(screen.getByLabelText('Search by name'), 'ord')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(listHooks.mock.calls.at(-1)[0]).toMatchObject({ q: 'ord', skip: 0 }))
    await user.selectOptions(screen.getByLabelText('Status'), 'false')
    await waitFor(() => expect(listHooks.mock.calls.at(-1)[0]).toMatchObject({ q: 'ord', active: false }))
    await user.selectOptions(screen.getByLabelText('Sort'), 'created_asc')
    await waitFor(() => expect(listHooks.mock.calls.at(-1)[0]).toMatchObject({ sort: 'created_asc' }))
  })

  it('shows a "no match" state with a reset when a search finds nothing', async () => {
    listHooks.mockResolvedValueOnce({ items: [hook(1, 'Orders')], total: 1 })
    listHooks.mockResolvedValue({ items: [], total: 0 })
    const user = renderPage()
    await screen.findByText('Orders')
    await user.type(screen.getByLabelText('Search by name'), 'zzz')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No hook matches')).toBeInTheDocument()
    listHooks.mockResolvedValue({ items: [hook(1, 'Orders')], total: 1 })
    await user.click(screen.getAllByRole('button', { name: 'Reset' })[0])
    expect(await screen.findByText('Orders')).toBeInTheDocument()
    expect(screen.getByLabelText('Search by name')).toHaveValue('')
  })
})
