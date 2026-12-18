import { describe, expect, it } from 'vitest'
import { validateEmail, validateName, validateNewPassword, validateRelayUrl } from './validation'

describe('validateName', () => {
  it('accepts empty and normal names', () => {
    expect(validateName('')).toBeNull()
    expect(validateName('Stripe events')).toBeNull()
  })
  it('rejects names over 100 characters', () => {
    expect(validateName('a'.repeat(101))).toMatch(/100/)
    expect(validateName('a'.repeat(100))).toBeNull()
  })
})

describe('validateRelayUrl', () => {
  it('treats blank as valid because the field is optional', () => {
    expect(validateRelayUrl('')).toBeNull()
    expect(validateRelayUrl('   ')).toBeNull()
  })
  it('accepts http and https', () => {
    expect(validateRelayUrl('https://example.com/hook')).toBeNull()
    expect(validateRelayUrl('http://localhost:9000')).toBeNull()
  })
  it('rejects other schemes and non-urls', () => {
    expect(validateRelayUrl('ftp://example.com')).toMatch(/http/)
    expect(validateRelayUrl('javascript:alert(1)')).toMatch(/http/)
    expect(validateRelayUrl('example.com')).toMatch(/full address/)
  })
  it('rejects very long urls', () => {
    expect(validateRelayUrl(`https://example.com/${'a'.repeat(2100)}`)).toMatch(/2048/)
  })
})

describe('validateEmail', () => {
  it('accepts ordinary addresses', () => {
    expect(validateEmail('sam@example.com')).toBeNull()
    expect(validateEmail('  sam+tag@mail.example.co  ')).toBeNull()
  })

  it.each(['', '   ', 'sam', 'sam@', '@example.com', 'sam@example', 'a b@example.com'])(
    'rejects %j',
    (value) => {
      expect(validateEmail(value)).not.toBeNull()
    },
  )
})

describe('validateNewPassword', () => {
  it('accepts a long passphrase', () => {
    expect(validateNewPassword('correct horse battery staple')).toBeNull()
  })

  it('requires at least 10 characters and at most 128', () => {
    expect(validateNewPassword('123456789')).toMatch(/at least 10/)
    expect(validateNewPassword('1234567890')).toBeNull()
    expect(validateNewPassword('x'.repeat(129))).toMatch(/128/)
  })

  it('rejects blank passwords and the email address', () => {
    expect(validateNewPassword(' '.repeat(12))).toMatch(/only spaces/)
    expect(validateNewPassword('sam@example.com', 'Sam@Example.com')).toMatch(/email/)
  })
})
