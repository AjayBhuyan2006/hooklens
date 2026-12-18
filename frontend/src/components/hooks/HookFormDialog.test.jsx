import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../services/api'
import ToastProvider from '../ui/ToastProvider'
import HookFormDialog from './HookFormDialog'

vi.mock('../../services/hookService', () => ({
  createHook: vi.fn(),
  updateHook: vi.fn(),
}))
import { createHook, updateHook } from '../../services/hookService'

const existing = {
  id: 7,
  name: 'Stripe',
  relay_url: 'https://example.com/a',
  is_active: true,
}

function renderDialog(props = {}) {
  const onClose = vi.fn()
  const onSaved = vi.fn()
  render(
    <ToastProvider>
      <HookFormDialog onClose={onClose} onSaved={onSaved} {...props} />
    </ToastProvider>,
  )
  return { onClose, onSaved, user: userEvent.setup() }
}

beforeEach(() => vi.clearAllMocks())

describe('create hook dialog', () => {
  it('blocks an invalid relay URL without calling the API', async () => {
    const { user } = renderDialog()
    await user.type(screen.getByLabelText(/relay url/i), 'ftp://example.com')
    await user.click(screen.getByRole('button', { name: 'Create hook' }))
    expect(await screen.findByText(/must start with http/i)).toBeInTheDocument()
    expect(createHook).not.toHaveBeenCalled()
  })

  it('sends the trimmed values and reports the created hook', async () => {
    createHook.mockResolvedValue({ id: 9 })
    const { user, onSaved } = renderDialog()
    await user.type(screen.getByLabelText('Name'), '  Orders  ')
    await user.type(screen.getByLabelText(/relay url/i), 'https://example.com/x')
    await user.click(screen.getByRole('button', { name: 'Create hook' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: 9 }))
    expect(createHook).toHaveBeenCalledWith({ name: 'Orders', relayUrl: 'https://example.com/x' })
  })

  it('disables the form while saving so it cannot be submitted twice', async () => {
    let finish
    createHook.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const { user } = renderDialog()
    await user.click(screen.getByRole('button', { name: 'Create hook' }))
    const button = await screen.findByRole('button', { name: 'Create hook' })
    expect(button).toBeDisabled()
    expect(screen.getByLabelText('Name')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    await user.click(button)
    expect(createHook).toHaveBeenCalledTimes(1)
    finish({ id: 1 })
  })

  it('shows a server error and keeps the dialog open', async () => {
    createHook.mockRejectedValue(new ApiError('Storage is unavailable', { status: 503 }))
    const { user, onSaved } = renderDialog()
    await user.click(screen.getByRole('button', { name: 'Create hook' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Storage is unavailable')
    expect(onSaved).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Create hook' })).toBeEnabled()
  })

  it('places server validation errors next to the field', async () => {
    createHook.mockRejectedValue(
      new ApiError('bad', { status: 422, fieldErrors: { relay_url: 'relay_url must be a valid http or https URL' } }),
    )
    const { user } = renderDialog()
    await user.click(screen.getByRole('button', { name: 'Create hook' }))
    expect(await screen.findByText(/must be a valid http/)).toBeInTheDocument()
  })
})

describe('edit hook dialog', () => {
  it('keeps Save disabled until something changes', async () => {
    const { user } = renderDialog({ hook: existing })
    const save = screen.getByRole('button', { name: 'Save changes' })
    expect(save).toBeDisabled()
    await user.type(screen.getByLabelText('Name'), '!')
    expect(save).toBeEnabled()
  })

  it('sends only the changed fields, and null when a field is cleared', async () => {
    updateHook.mockResolvedValue({ ...existing, is_active: false, relay_url: null })
    const { user, onSaved } = renderDialog({ hook: existing })
    await user.clear(screen.getByLabelText(/relay url/i))
    await user.click(screen.getByRole('switch', { name: 'Active' }))
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(updateHook).toHaveBeenCalledWith(7, { relay_url: null, is_active: false })
  })
})
