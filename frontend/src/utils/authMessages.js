/** Text for the short reasons the API puts in /login?error=... after Google sign-in. */
export const GOOGLE_ERRORS = {
  google_denied: 'Google sign-in was cancelled. You can try again or use your email and password.',
  google_failed: 'Google sign-in did not work. Please try again.',
  google_unverified_email: 'Google has not verified this email address, so it cannot be used to sign in.',
  account_disabled: 'This account has been disabled.',
  account_conflict:
    'This email is already linked to a different Google account. Sign in with that Google account instead.',
}

export const SESSION_EXPIRED_MESSAGE = 'Your session has expired. Please log in again.'

export function googleErrorMessage(code) {
  return GOOGLE_ERRORS[code] ?? null
}
