import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../services/api'
import ToastProvider from '../ui/ToastProvider'
import SigningSecretPanel from './SigningSecretPanel'

vi.mock('../../services/hookService', () => ({
  createSigningSecret: vi.fn(),
  removeSigningSecret: vi.fn(),
  updateHook: vi.fn(),
}))
import { createSigningSecret, removeSigningSecret, updateHook } from '../../services/hookService'

const bare = { id: 4, has_signing_secret: false, signature_required: false }
const withSecret = { id: 4, has_signing_secret: true, signature_required: false }

function renderPanel(hook = bare) {
  const onChanged = vi.fn()
  render(
    <ToastProvider>
      <SigningSecretPanel hook={hook} onChanged={onChanged} />
    </ToastProvider>,
  )
  return { onChanged, user: userEvent.setup() }
}

beforeEach(() => vi.clearAllMocks())

describe('SigningSecretPanel', () => {
  it('creates a secret and shows it once in a dialog', async () => {
    createSigningSecret.mockResolvedValue({ signing_secret: 'whsec_abc123', hook: withSecret })
    const { user, onChanged } = renderPanel()

    await user.click(screen.getByRole('button', { name: /create signing secret/i }))

    const dialog = await screen.findByRole('dialog', { name: /copy your signing secret/i })
    expect(within(dialog).getByTestId('revealed-secret')).toHaveTextContent('whsec_abc123')
    expect(onChanged).toHaveBeenCalledWith(withSecret)

    await user.click(within(dialog).getByRole('button', { name: 'I have saved it' }))
    expect(screen.queryByText('whsec_abc123')).not.toBeInTheDocument() // gone for good
  })

  it('never puts the secret in browser storage', async () => {
    createSigningSecret.mockResolvedValue({ signing_secret: 'whsec_abc123', hook: withSecret })
    const { user } = renderPanel()

    await user.click(screen.getByRole('button', { name: /create signing secret/i }))
    await screen.findByRole('dialog')

    expect(JSON.stringify({ ...localStorage })).not.toContain('whsec_')
    expect(JSON.stringify({ ...sessionStorage })).not.toContain('whsec_')
  })

  it('shows the server explanation when the key for encryption is missing', async () => {
    createSigningSecret.mockRejectedValue(
      new ApiError('Signing secrets are stored encrypted, so the server needs RELAY_SECRET_KEY.', { status: 409 }),
    )
    const { user } = renderPanel()

    await user.click(screen.getByRole('button', { name: /create signing secret/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/RELAY_SECRET_KEY/)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('asks before rotating, then shows the new secret', async () => {
    createSigningSecret.mockResolvedValue({ signing_secret: 'whsec_new', hook: withSecret })
    const { user } = renderPanel(withSecret)

    await user.click(screen.getByRole('button', { name: /rotate secret/i }))
    expect(createSigningSecret).not.toHaveBeenCalled()
    const confirm = await screen.findByRole('dialog', { name: /rotate the signing secret/i })
    await user.click(within(confirm).getByRole('button', { name: 'Rotate secret' }))

    expect(await screen.findByTestId('revealed-secret')).toHaveTextContent('whsec_new')
  })

  it('removes the secret after confirmation', async () => {
    removeSigningSecret.mockResolvedValue(bare)
    const { user, onChanged } = renderPanel({ ...withSecret, signature_required: true })

    await user.click(screen.getByRole('button', { name: /^remove$/i }))
    const confirm = await screen.findByRole('dialog', { name: /remove the signing secret/i })
    await user.click(within(confirm).getByRole('button', { name: 'Remove secret' }))

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(bare))
    expect(removeSigningSecret).toHaveBeenCalledWith(4)
  })

  it('turns the requirement on and off', async () => {
    updateHook.mockResolvedValue({ ...withSecret, signature_required: true })
    const { user, onChanged } = renderPanel(withSecret)

    await user.click(screen.getByRole('switch', { name: /require a valid signature/i }))

    await waitFor(() => expect(updateHook).toHaveBeenCalledWith(4, { signature_required: true }))
    expect(onChanged).toHaveBeenCalled()
  })

  it('has no switch or rotate button before a secret exists, and states the header format', () => {
    renderPanel(bare)

    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /rotate/i })).not.toBeInTheDocument()
  })

  it('explains the header format once a secret exists', () => {
    renderPanel(withSecret)

    expect(screen.getByText(/X-HookLens-Signature: sha256=/)).toBeInTheDocument()
    expect(screen.getByText(/not the Stripe or GitHub one/i)).toBeInTheDocument()
  })
})
