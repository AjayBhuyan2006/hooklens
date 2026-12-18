import { CircleAlert, CircleCheck, Info, X } from 'lucide-react'
import { useCallback, useMemo, useRef, useState } from 'react'
import { ToastContext } from '../../hooks/useToast'

const TONES = {
  success: { icon: CircleCheck, accent: 'text-success', duration: 4000 },
  error: { icon: CircleAlert, accent: 'text-danger', duration: 7000 },
  info: { icon: Info, accent: 'text-accent', duration: 4000 },
}
const MAX_VISIBLE = 4

export default function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([])
  const nextId = useRef(1)

  const dismiss = useCallback((id) => {
    setToasts((current) => current.filter((toast) => toast.id !== id))
  }, [])

  const show = useCallback(
    (tone, message) => {
      const id = nextId.current++
      setToasts((current) => [...current, { id, tone, message }].slice(-MAX_VISIBLE))
      setTimeout(() => dismiss(id), TONES[tone].duration)
    },
    [dismiss],
  )

  const api = useMemo(
    () => ({
      success: (message) => show('success', message),
      error: (message) => show('error', message),
      info: (message) => show('info', message),
    }),
    [show],
  )

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed inset-x-4 bottom-4 z-[60] flex flex-col items-end gap-2 sm:inset-x-auto sm:right-5 sm:bottom-5"
      >
        {toasts.map((toast) => {
          const { icon: Icon, accent } = TONES[toast.tone]
          return (
            <div
              key={toast.id}
              role={toast.tone === 'error' ? 'alert' : 'status'}
              className="pointer-events-auto flex w-full max-w-sm animate-toast-in items-start gap-3 rounded-lg border border-line-strong bg-raised px-3.5 py-3 shadow-xl shadow-black/40"
            >
              <Icon className={`mt-0.5 size-4 shrink-0 ${accent}`} aria-hidden="true" />
              <p className="flex-1 text-sm leading-5 text-ink">{toast.message}</p>
              <button
                type="button"
                onClick={() => dismiss(toast.id)}
                aria-label="Dismiss notification"
                className="-mr-1 rounded p-0.5 text-mute transition-colors hover:text-ink"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}
