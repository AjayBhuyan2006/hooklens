import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import CopyButton from './CopyButton'
import ToastProvider from './ToastProvider'

// userEvent.setup() installs a fake clipboard on navigator; we spy on it.
describe('CopyButton', () => {
  it('copies and confirms', async () => {
    const user = userEvent.setup()
    const writeText = vi.spyOn(navigator.clipboard, 'writeText')
    render(<ToastProvider><CopyButton text="hello" label="Copy URL" /></ToastProvider>)
    await user.click(screen.getByRole('button', { name: 'Copy URL' }))
    expect(writeText).toHaveBeenCalledWith('hello')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('tells the user when copying is refused', async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
    render(<ToastProvider><CopyButton text="x" /></ToastProvider>)
    await user.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByText(/Could not copy/)).toBeInTheDocument()
  })
})
