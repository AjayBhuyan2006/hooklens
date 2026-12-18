export const NAME_MAX_LENGTH = 100
export const RELAY_URL_MAX_LENGTH = 2048

/** Returns an error message, or null when the name is acceptable. A name is optional. */
export function validateName(value) {
  if (value.trim().length > NAME_MAX_LENGTH) {
    return `Use ${NAME_MAX_LENGTH} characters or fewer.`
  }
  return null
}

/**
 * Returns an error message, or null. The relay URL is optional; when given it
 * must be an absolute http or https address. The backend checks the same rules,
 * so this only saves a round trip: it is not the security boundary.
 */
export function validateRelayUrl(value) {
  const text = value.trim()
  if (text === '') return null
  if (text.length > RELAY_URL_MAX_LENGTH) {
    return `Use ${RELAY_URL_MAX_LENGTH} characters or fewer.`
  }
  let parsed
  try {
    parsed = new URL(text)
  } catch {
    return 'Enter a full address such as https://example.com/webhook.'
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return 'The address must start with http:// or https://.'
  }
  if (!parsed.hostname) return 'The address needs a host name.'
  return null
}

export const PASSWORD_MIN_LENGTH = 10
export const PASSWORD_MAX_LENGTH = 128

/** Returns an error message, or null. The API checks the same rules (and more). */
export function validateEmail(value) {
  const text = value.trim()
  if (text === '') return 'Enter your email address.'
  // Deliberately loose: the server does the real validation.
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text)) return 'Enter a valid email address.'
  if (text.length > 254) return 'That email address is too long.'
  return null
}

/** For a NEW password. Length matters more than symbols, so only length is checked. */
export function validateNewPassword(value, email = '') {
  if (value.length < PASSWORD_MIN_LENGTH) return `Use at least ${PASSWORD_MIN_LENGTH} characters.`
  if (value.length > PASSWORD_MAX_LENGTH) return `Use ${PASSWORD_MAX_LENGTH} characters or fewer.`
  if (value.trim() === '') return 'The password cannot be only spaces.'
  if (email && value.toLowerCase() === email.trim().toLowerCase()) {
    return 'The password cannot be your email address.'
  }
  return null
}
