import api from './api'

/** The signed-in user ({ id, email, email_verified, ... }), or an ApiError with status 401. */
export async function getCurrentUser() {
  const response = await api.get('/api/auth/me')
  return response.data
}

/**
 * Creates the account and emails a 4-digit confirmation code. Nobody is signed in
 * yet: resolves with { email, verification_required: true }.
 */
export async function register({ email, password }) {
  const response = await api.post('/api/auth/register', { email, password })
  return response.data
}

/** Confirms an email address with the 4-digit code from the email. */
export async function verifyEmail({ email, code }) {
  const response = await api.post('/api/auth/verify-email', { email, code })
  return response.data
}

/** Asks for a new code. The answer is the same for every address. */
export async function resendVerification(email) {
  const response = await api.post('/api/auth/resend-verification', { email })
  return response.data
}

/** Emails a 6-digit reset code. The answer is the same for every address. */
export async function forgotPassword(email) {
  const response = await api.post('/api/auth/forgot-password', { email })
  return response.data
}

/** Sets a new password with the emailed code. The API also signs the person in (cookie). */
export async function resetPassword({ email, code, newPassword }) {
  const response = await api.post('/api/auth/reset-password', { email, code, new_password: newPassword })
  return response.data
}

/** The API sets the login cookie itself; nothing is returned or stored here. */
export async function login({ email, password }) {
  const response = await api.post('/api/auth/login', { email, password })
  return response.data
}

export async function logout() {
  await api.post('/api/auth/logout')
}

/** Which optional sign-in methods the server has configured: { google: boolean }. */
export async function getProviders() {
  const response = await api.get('/api/auth/providers')
  return response.data
}
