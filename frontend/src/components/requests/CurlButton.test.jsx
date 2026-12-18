import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ToastProvider from '../ui/ToastProvider'
import CurlButton from './CurlButton'

vi.mock('../../services/captureService', () => ({ getCurlExport: vi.fn() }))
import { getCurlExport } from '../../services/captureService'

const writeText = vi.fn()

function renderButton() {
  render(
    <ToastProvider>
      <CurlButton hookId={2} captureId={7} />
    </ToastProvider>,
  )
  const user = userEvent.setup()
  // user-event installs its own clipboard; replace it afterwards so the test can see what was copied.
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  return user
}

beforeEach(() => {
  vi.resetAllMocks()
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
})

describe('CurlButton', () => {
  it('copies the command from the server and shows the notes', async () => {
    getCurlExport.mockResolvedValue({
      command: "curl -X POST 'http://x/hook/t'",
      style: 'bash',
      notes: ['Redacted when captured, so not included: authorization.'],
      redacted_headers: ['authorization'],
      body_included: false,
    })
    const user = renderButton()
    await user.click(screen.getByRole('button', { name: 'Copy cURL' }))

    await waitFor(() => expect(writeText).toHaveBeenCalledWith("curl -X POST 'http://x/hook/t'"))
    expect(getCurlExport).toHaveBeenCalledWith(2, 7, 'bash')
    expect(await screen.findByLabelText('cURL command')).toHaveTextContent("curl -X POST 'http://x/hook/t'")
    expect(screen.getByText(/Redacted when captured/)).toBeInTheDocument()
  })

  it('asks for the PowerShell version when chosen', async () => {
    getCurlExport.mockResolvedValue({ command: 'curl.exe', style: 'powershell', notes: [], redacted_headers: [], body_included: false })
    const user = renderButton()
    await user.selectOptions(screen.getByLabelText('Command for'), 'powershell')
    await user.click(screen.getByRole('button', { name: 'Copy cURL' }))
    await waitFor(() => expect(getCurlExport).toHaveBeenCalledWith(2, 7, 'powershell'))
  })

  it('shows an error and copies nothing when the server refuses', async () => {
    getCurlExport.mockRejectedValue(new Error('Capture not found'))
    const user = renderButton()
    await user.click(screen.getByRole('button', { name: 'Copy cURL' }))
    expect(await screen.findByText('Capture not found')).toBeInTheDocument()
    expect(writeText).not.toHaveBeenCalled()
  })
})
