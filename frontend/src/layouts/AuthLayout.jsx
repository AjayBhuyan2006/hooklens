import { useEffect } from 'react'
import Logo from './Logo'

/** The frame of the login and registration pages: a centred card, no sidebar. */
export default function AuthLayout({ title, subtitle, children, footer }) {
  useEffect(() => {
    document.title = `${title} · HookLens`
  }, [title])

  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-4 py-10">
      <div className="mb-8">
        <Logo />
      </div>
      <main className="w-full max-w-sm rounded-xl border border-line bg-panel p-6 shadow-2xl shadow-black/30 sm:p-7">
        <h1 className="text-lg font-medium text-ink">{title}</h1>
        {subtitle && <p className="mt-1 text-sm leading-5 text-mute">{subtitle}</p>}
        <div className="mt-5">{children}</div>
      </main>
      {footer && <p className="mt-5 text-sm text-mute">{footer}</p>}
    </div>
  )
}
