import { API_BASE_URL } from '../../services/api'

/**
 * "Continue with Google". It is a normal link, not a fetch: the browser must
 * leave this page and go to Google, and come back through the API's callback.
 * Nothing secret is involved here; the API creates the state and PKCE values.
 */
export default function GoogleButton() {
  return (
    <a
      href={`${API_BASE_URL}/api/auth/google/login`}
      className="inline-flex h-9 w-full items-center justify-center gap-2.5 rounded-md border border-line-strong bg-raised px-3.5 text-sm text-ink transition-colors duration-150 hover:border-mute/60 hover:bg-[#2b2e34]"
    >
      <svg aria-hidden="true" viewBox="0 0 48 48" className="size-4">
        <path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z" />
        <path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.6 5.9c4.4-4.1 7-10.1 7-17.6z" />
        <path fill="#FBBC05" d="M10.5 28.7c-.5-1.5-.8-3-.8-4.7s.3-3.2.8-4.7l-7.9-6.1C.9 16.4 0 20.1 0 24s.9 7.6 2.6 10.8l7.9-6.1z" />
        <path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.6-5.9c-2.1 1.4-4.9 2.3-8.3 2.3-6.3 0-11.6-4.1-13.5-9.8l-7.9 6.1C6.5 42.6 14.6 48 24 48z" />
      </svg>
      Continue with Google
    </a>
  )
}

/** The line between the Google button and the email form. */
export function OrDivider() {
  return (
    <div className="my-5 flex items-center gap-3 text-xs text-mute" role="separator">
      <span className="h-px flex-1 bg-line" />
      or use your email
      <span className="h-px flex-1 bg-line" />
    </div>
  )
}
