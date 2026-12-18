/**
 * Where to go after signing in. Only a path inside this app is accepted, so a
 * crafted link cannot send a freshly signed-in user to another site
 * (an "open redirect"). "//evil.example" and "https://evil.example" are refused.
 */
export function safeRedirectPath(candidate, fallback = '/') {
  if (typeof candidate !== 'string') return fallback
  if (!candidate.startsWith('/') || candidate.startsWith('//') || candidate.includes('\\')) {
    return fallback
  }
  if (candidate === '/login' || candidate === '/register') return fallback
  return candidate
}
