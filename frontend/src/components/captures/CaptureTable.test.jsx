import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { DeliveryBadge } from '../ui/Badges'
import CaptureTable from './CaptureTable'

const rows = [
  { id: 2, hook_id: 1, method: 'POST', path: '/hook/abcdefghijklmnopqrstuvwxyz', ip_address: '1.2.3.4', content_type: 'application/json', body_size: 3, received_at: '2026-12-11T10:00:00Z', delivery_status: 'failed' },
  { id: 1, hook_id: 1, method: 'GET', path: '/hook/abcdefghijklmnopqrstuvwxyz', ip_address: '1.2.3.4', content_type: null, body_size: 0, received_at: '2026-12-11T09:00:00Z', delivery_status: null },
]

function renderTable(props) {
  render(
    <MemoryRouter>
      <CaptureTable captures={rows} {...props} />
    </MemoryRouter>,
  )
}

describe('CaptureTable relay column', () => {
  it('is hidden unless asked for', () => {
    renderTable({})
    expect(screen.queryByRole('columnheader', { name: 'Relay' })).not.toBeInTheDocument()
  })

  it('shows each request status, and a dash when it was not relayed', () => {
    renderTable({ showDelivery: true })
    expect(screen.getByRole('columnheader', { name: 'Relay' })).toBeInTheDocument()
    const [, postRow, getRow] = screen.getAllByRole('row')
    expect(within(postRow).getByText('Failed')).toBeInTheDocument()
    expect(within(getRow).getByText('—', { selector: 'span.text-mute' })).toBeInTheDocument()
  })
})

describe('DeliveryBadge', () => {
  it.each([
    ['pending', 'Waiting'],
    ['retrying', 'Retry scheduled'],
    ['processing', 'Sending'],
    ['success', 'Delivered'],
    ['failed', 'Failed'],
  ])('labels %s as %s', (status, label) => {
    render(<DeliveryBadge status={status} />)
    expect(screen.getByText(label)).toBeInTheDocument()
  })
})
