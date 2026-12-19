import { BookOpen, Inbox, LogOut, Menu, Send, Settings, Webhook, LayoutDashboard, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import { API_BASE_URL } from '../services/api'
import { HeaderSlotContext } from './HeaderSlot'
import Logo from './Logo'

const NAV = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/requests', label: 'Requests', icon: Inbox, end: false },
  { to: '/hooks', label: 'Hooks', icon: Webhook, end: false },
  { to: '/deliveries', label: 'Deliveries', icon: Send, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
]

function navClass({ isActive }) {
  return `flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors ${
    isActive ? 'bg-raised text-ink' : 'text-mute hover:bg-raised/60 hover:text-ink'
  }`
}

function Sidebar({ onNavigate }) {
  const { user, logout } = useAuth()
  const [signingOut, setSigningOut] = useState(false)

  async function handleSignOut() {
    setSigningOut(true)
    await logout() // ProtectedRoute then sends the user to the login page
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 items-center px-4">
        <Logo />
      </div>
      <nav aria-label="Main" className="flex-1 space-y-0.5 px-2 pt-2">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink key={to} to={to} end={end} className={navClass} onClick={onNavigate}>
            <Icon className="size-4" aria-hidden="true" />
            {label}
          </NavLink>
        ))}
      </nav>
      <div className="border-t border-line p-2">
        {/* The API reference only exists while developing: production servers keep
            /docs switched off (see DOCS_ENABLED), so the link would lead to a 404. */}
        {import.meta.env.DEV && (
          <a
            href={`${API_BASE_URL}/docs`}
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-mute transition-colors hover:bg-raised/60 hover:text-ink"
          >
            <BookOpen className="size-4" aria-hidden="true" />
            API docs
          </a>
        )}
        <div className="mt-1 border-t border-line px-2.5 pt-2.5 pb-1">
          <p className="truncate text-[13px] text-mute" title={user?.email}>
            <span className="sr-only">Signed in as </span>
            {user?.email}
          </p>
          <button
            type="button"
            onClick={handleSignOut}
            disabled={signingOut}
            className="mt-1 -ml-1.5 flex items-center gap-2 rounded-md px-1.5 py-1.5 text-sm text-ink-soft transition-colors hover:bg-raised hover:text-ink disabled:opacity-50"
          >
            <LogOut className="size-4" aria-hidden="true" />
            Sign out
          </button>
        </div>
      </div>
    </div>
  )
}

export default function AppLayout() {
  const [menuOpen, setMenuOpen] = useState(false)
  const [slot, setSlot] = useState(null)
  const location = useLocation()

  // Changing page closes the mobile menu (adjusting state while rendering is
  // the supported alternative to an effect).
  const [menuPath, setMenuPath] = useState(location.pathname)
  if (menuPath !== location.pathname) {
    setMenuPath(location.pathname)
    setMenuOpen(false)
  }

  useEffect(() => {
    if (!menuOpen) return undefined
    function onKeyDown(event) {
      if (event.key === 'Escape') setMenuOpen(false)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [menuOpen])

  return (
    <HeaderSlotContext.Provider value={slot}>
      <a
        href="#main"
        className="sr-only z-[60] rounded-md bg-accent px-3 py-2 text-sm text-accent-ink focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>

      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 hidden w-56 border-r border-line bg-panel lg:block">
        <Sidebar />
      </aside>

      {/* Mobile sidebar */}
      {menuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div
            className="absolute inset-0 animate-fade-in bg-black/60"
            onClick={() => setMenuOpen(false)}
            aria-hidden="true"
          />
          <aside
            id="mobile-menu"
            className="relative h-full w-64 animate-fade-in border-r border-line bg-panel shadow-2xl shadow-black/50"
          >
            <button
              type="button"
              onClick={() => setMenuOpen(false)}
              aria-label="Close menu"
              className="absolute top-3 right-3 rounded-md p-1.5 text-mute hover:bg-raised hover:text-ink"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
            <Sidebar onNavigate={() => setMenuOpen(false)} />
          </aside>
        </div>
      )}

      <div className="lg:pl-56">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-ground/90 px-4 backdrop-blur sm:px-6">
          <button
            type="button"
            onClick={() => setMenuOpen(true)}
            aria-label="Open menu"
            aria-expanded={menuOpen}
            aria-controls="mobile-menu"
            className="-ml-1.5 rounded-md p-1.5 text-ink-soft hover:bg-raised hover:text-ink lg:hidden"
          >
            <Menu className="size-5" aria-hidden="true" />
          </button>
          <div ref={setSlot} className="flex min-w-0 flex-1" />
        </header>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl px-4 py-6 outline-none sm:px-6 sm:py-8">
          <Outlet />
        </main>
      </div>
    </HeaderSlotContext.Provider>
  )
}
