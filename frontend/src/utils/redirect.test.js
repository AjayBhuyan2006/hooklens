import { describe, expect, it } from 'vitest'
import { safeRedirectPath } from './redirect'

describe('safeRedirectPath', () => {
  it('accepts paths inside the app, with query strings', () => {
    expect(safeRedirectPath('/hooks/3')).toBe('/hooks/3')
    expect(safeRedirectPath('/deliveries?state=failed')).toBe('/deliveries?state=failed')
  })

  it.each([
    'https://evil.example',
    'http://evil.example/x',
    '//evil.example',
    '/\\evil.example',
    'javascript:alert(1)',
    'hooks',
    '',
    null,
    undefined,
    42,
  ])('falls back for %s', (candidate) => {
    expect(safeRedirectPath(candidate)).toBe('/')
  })

  it('never sends a signed-in user back to the login or register page', () => {
    expect(safeRedirectPath('/login')).toBe('/')
    expect(safeRedirectPath('/register')).toBe('/')
  })

  it('uses the given fallback', () => {
    expect(safeRedirectPath('nope', '/hooks')).toBe('/hooks')
  })
})
