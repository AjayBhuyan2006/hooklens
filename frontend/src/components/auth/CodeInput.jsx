import { useId } from 'react'

/**
 * One big box for a 4-digit code. Only digits are accepted (typing or pasting
 * letters, spaces or "1 2 3 4" is cleaned up), at most four. On phones it opens
 * the number pad, and mail apps can offer the code from the email.
 *
 * There is deliberately no maxLength attribute: browsers would cut a pasted
 * "1 2 3 4" after four characters, spaces included, leaving only "12".
 */
export default function CodeInput({ value, onChange, error, disabled = false, length = 4 }) {
  const id = useId()
  const errorId = `${id}-error`

  function handleChange(event) {
    onChange(event.target.value.replace(/\D/g, '').slice(0, length))
  }

  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink-soft">
        {length}-digit code
      </label>
      <input
        id={id}
        value={value}
        onChange={handleChange}
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="one-time-code"
        placeholder={'•'.repeat(length)}
        disabled={disabled}
        data-autofocus
        aria-invalid={error ? 'true' : undefined}
        aria-describedby={error ? errorId : undefined}
        className={`h-14 w-full rounded-md border bg-ground text-center font-mono text-3xl tracking-[0.6em] text-ink placeholder:text-mute/40 transition-colors disabled:opacity-60 ${
          error ? 'border-danger/70' : 'border-line-strong hover:border-mute/60'
        }`}
      />
      {error && (
        <p id={errorId} role="alert" className="mt-1.5 text-[13px] text-danger">
          {error}
        </p>
      )}
    </div>
  )
}
