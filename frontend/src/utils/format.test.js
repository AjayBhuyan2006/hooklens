import { describe, expect, it } from 'vitest'
import {
  formatBytes,
  formatRelative,
  maskTokenInPath,
  mimeType,
  pluralize,
  shortWebhookUrl,
} from './format'

describe('formatBytes', () => {
  it.each([
    [0, '0 B'],
    [1, '1 B'],
    [1023, '1023 B'],
    [1024, '1 KB'],
    [1536, '1.5 KB'],
    [10 * 1024, '10 KB'],
    [1048576, '1 MB'],
    [undefined, '0 B'],
    [-5, '0 B'],
  ])('formats %s as %s', (input, expected) => {
    expect(formatBytes(input)).toBe(expected)
  })
})

describe('maskTokenInPath', () => {
  it('shortens the token in webhook paths', () => {
    expect(maskTokenInPath('/hook/MVjLXzH7AlIuGLEK8ayStpY0kbKd-ZhVsyzHaN4gPVo')).toBe('/hook/MVjL…gPVo')
  })

  it('leaves other paths and short tokens alone', () => {
    expect(maskTokenInPath('/api/hooks')).toBe('/api/hooks')
    expect(maskTokenInPath('/hook/short')).toBe('/hook/short')
    expect(maskTokenInPath('')).toBe('')
  })
})

describe('mimeType', () => {
  it('drops parameters and lower-cases', () => {
    expect(mimeType('Application/JSON; charset=utf-8')).toBe('application/json')
    expect(mimeType(null)).toBe('')
  })
})

describe('formatRelative', () => {
  const now = new Date('2026-12-10T12:00:00Z').getTime()
  const ago = (seconds) => new Date(now - seconds * 1000).toISOString()

  it('describes recent times in words', () => {
    expect(formatRelative(ago(1), now)).toBe('just now')
    expect(formatRelative(ago(30), now)).toBe('30 seconds ago')
    expect(formatRelative(ago(5 * 60), now)).toBe('5 minutes ago')
    expect(formatRelative(ago(3 * 3600), now)).toBe('3 hours ago')
    expect(formatRelative(ago(86400), now)).toBe('yesterday')
    expect(formatRelative(ago(3 * 86400), now)).toBe('3 days ago')
  })

  it('falls back to a date after a week and tolerates bad input', () => {
    expect(formatRelative(ago(30 * 86400), now)).toMatch(/2026/)
    expect(formatRelative('not a date', now)).toBe('')
    expect(formatRelative(null, now)).toBe('')
  })
})

describe('pluralize', () => {
  it('adds an s except for exactly one', () => {
    expect(pluralize(0, 'hook')).toBe('0 hooks')
    expect(pluralize(1, 'hook')).toBe('1 hook')
    expect(pluralize(2, 'request')).toBe('2 requests')
  })
})

describe('shortWebhookUrl', () => {
  it('shortens the token and drops the scheme', () => {
    expect(shortWebhookUrl('http://localhost:8000/hook/AbCdEfGhIjKlMnOpQrSt')).toBe(
      'localhost:8000/hook/AbCd…QrSt',
    )
  })
  it('returns the input when it is not a url', () => {
    expect(shortWebhookUrl('nonsense')).toBe('nonsense')
    expect(shortWebhookUrl(undefined)).toBe('')
  })
})

describe('formatDuration', () => {
  it('formats milliseconds and seconds', async () => {
    const { formatDuration } = await import('./format')
    expect(formatDuration(0)).toBe('0 ms')
    expect(formatDuration(842)).toBe('842 ms')
    expect(formatDuration(2400)).toBe('2.4 s')
    expect(formatDuration(12_000)).toBe('12 s')
    expect(formatDuration(null)).toBe('—')
    expect(formatDuration(undefined)).toBe('—')
  })
})
