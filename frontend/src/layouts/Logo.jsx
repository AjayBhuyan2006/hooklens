/** A lens: a ring with a dot in it. The dot is the request being inspected. */
export function LogoMark({ className = 'size-6' }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="2" />
      <circle cx="12" cy="12" r="3.2" fill="var(--color-accent)" />
    </svg>
  )
}

export default function Logo() {
  return (
    <span className="flex items-center gap-2.5 text-ink">
      <LogoMark />
      <span className="text-[15px] font-semibold tracking-tight">HookLens</span>
    </span>
  )
}
