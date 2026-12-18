import { useId } from 'react'

/** A labelled text input with an optional hint and an error message. */
export function TextField({ label, error, hint, className = '', ...inputProps }) {
  const id = useId()
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const describedBy = [error ? errorId : null, hint ? hintId : null].filter(Boolean).join(' ')

  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink-soft">
        {label}
      </label>
      <input
        id={id}
        aria-invalid={error ? 'true' : undefined}
        aria-describedby={describedBy || undefined}
        className={`h-9 w-full rounded-md border bg-ground px-3 text-sm text-ink placeholder:text-mute/70 transition-colors disabled:opacity-60 ${
          error ? 'border-danger/70' : 'border-line-strong hover:border-mute/60'
        }`}
        {...inputProps}
      />
      {error && (
        <p id={errorId} className="mt-1.5 text-[13px] text-danger">
          {error}
        </p>
      )}
      {hint && (
        <p id={hintId} className="mt-1.5 text-[13px] text-mute">
          {hint}
        </p>
      )}
    </div>
  )
}

/** An on/off switch. `label` and `description` sit beside it. */
export function Switch({ checked, onChange, label, description, disabled = false }) {
  const id = useId()
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <p id={`${id}-label`} className="text-sm font-medium text-ink-soft">
          {label}
        </p>
        {description && <p className="mt-0.5 text-[13px] text-mute">{description}</p>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={`${id}-label`}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors duration-150 disabled:opacity-50 ${
          checked ? 'bg-accent' : 'bg-line-strong'
        }`}
      >
        <span
          aria-hidden="true"
          className={`absolute top-0.5 left-0.5 size-4 rounded-full bg-white transition-transform duration-150 ${
            checked ? 'translate-x-4' : ''
          }`}
        />
      </button>
    </div>
  )
}

/** A labelled drop-down. `options` is [{ value, label }]. */
export function SelectField({ label, options, className = '', ...selectProps }) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink-soft">
        {label}
      </label>
      <select
        id={id}
        className="h-9 w-full rounded-md border border-line-strong bg-ground px-2.5 text-sm text-ink transition-colors hover:border-mute/60 disabled:opacity-60"
        {...selectProps}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  )
}
