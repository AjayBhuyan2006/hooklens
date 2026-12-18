import { describe, expect, it } from 'vitest'
import { buildSearchParams } from '../services/captureService'
import { localInputToIso, validateRange, bucketLabel } from './dateRange'
import { validateFilters } from './requestFilters'
import { formatRate } from './analytics'
import { describePolicy, parseDays } from './retention'

describe('buildSearchParams', () => {
  it('sends only the filters that have a value and repeats the method', () => {
    const params = buildSearchParams({
      hookId: '3',
      methods: ['POST', 'PUT'],
      path: '  /orders ',
      ip: '',
      contentType: 'application/json',
      event: undefined,
      deliveryStatus: 'failed',
      responseStatus: '503',
      receivedFrom: '2026-12-01T00:00:00.000Z',
      receivedTo: '',
      sort: 'received_asc',
    })
    expect(params.getAll('method')).toEqual(['POST', 'PUT'])
    expect(params.get('hook_id')).toBe('3')
    expect(params.get('path')).toBe('/orders')
    expect(params.get('delivery_status')).toBe('failed')
    expect(params.get('response_status')).toBe('503')
    expect(params.get('sort')).toBe('received_asc')
    expect(params.has('ip')).toBe(false)
    expect(params.has('event')).toBe(false)
    expect(params.has('received_to')).toBe(false)
  })

  it('encodes special characters instead of building the query by hand', () => {
    const params = buildSearchParams({ path: 'a&b=c%d' })
    expect(params.toString()).toBe('path=a%26b%3Dc%25d')
  })
})

describe('validateFilters', () => {
  it('accepts an empty form and valid values', () => {
    expect(validateFilters({ responseStatus: '', from: '', to: '' })).toEqual({})
    expect(validateFilters({ responseStatus: '404', from: '2026-01-01T00:00', to: '2026-01-02T00:00' })).toEqual({})
  })
  it.each(['99', '600', 'abc', '2.5'])('rejects the response status %s', (value) => {
    expect(validateFilters({ responseStatus: value, from: '', to: '' }).responseStatus).toBeTruthy()
  })
  it('rejects a reversed date range', () => {
    expect(validateFilters({ responseStatus: '', from: '2026-02-01T00:00', to: '2026-01-01T00:00' }).from).toBeTruthy()
  })
})

describe('date helpers', () => {
  it('converts a local input to an ISO string and ignores empty or invalid input', () => {
    expect(localInputToIso('')).toBe('')
    expect(localInputToIso('not a date')).toBe('')
    expect(localInputToIso('2026-06-15T10:00')).toMatch(/^2026-06-15T|^2026-06-14T/)
  })
  it('validates custom ranges', () => {
    expect(validateRange('', '2026-01-02T00:00:00Z')).toMatch(/both/)
    expect(validateRange('2026-01-02T00:00:00Z', '2026-01-01T00:00:00Z')).toMatch(/before/)
    expect(validateRange('2024-01-01T00:00:00Z', '2026-01-01T00:00:00Z')).toMatch(/at most/)
    expect(validateRange('2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z')).toBeNull()
  })
  it('labels chart buckets', () => {
    expect(bucketLabel('2026-06-15T10:00:00', 'hour')).toBe('06-15 10:00')
    expect(bucketLabel('2026-06-15T00:00:00', 'day')).toBe('06-15')
  })
})

describe('formatRate', () => {
  it('shows a dash when nothing finished, never 0%', () => {
    expect(formatRate(null)).toBe('–')
    expect(formatRate(0)).toBe('0%')
    expect(formatRate(0.75)).toBe('75%')
    expect(formatRate(0.9333)).toBe('93.3%')
  })
})

describe('retention helpers', () => {
  it('parses the days field', () => {
    expect(parseDays('', 365)).toEqual({ value: null, error: null })
    expect(parseDays(' 30 ', 365)).toEqual({ value: 30, error: null })
    expect(parseDays('0', 365).error).toBeTruthy()
    expect(parseDays('366', 365).error).toBeTruthy()
    expect(parseDays('1.5', 365).error).toBeTruthy()
    expect(parseDays('-3', 365).error).toBeTruthy()
    expect(parseDays('ten', 365).error).toBeTruthy()
  })
  it('describes the policy in words', () => {
    expect(describePolicy({ enabled: false })).toMatch(/until you delete/)
    expect(describePolicy({ enabled: true, effective_days: 1, own_days: 1 })).toMatch(/1 day\b.*your setting/)
    expect(describePolicy({ enabled: true, effective_days: 90, own_days: null })).toMatch(/90 days.*server default/)
  })
})
