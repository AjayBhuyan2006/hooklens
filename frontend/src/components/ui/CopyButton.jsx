import { Check, Copy } from 'lucide-react'
import { useClipboard } from '../../hooks/useClipboard'
import { useToast } from '../../hooks/useToast'
import Button from './Button'

/**
 * Copies `text` (a string, or a function returning one) and shows "Copied"
 * for a moment. With `iconOnly`, `label` becomes the accessible name.
 */
export default function CopyButton({
  text,
  label = 'Copy',
  copiedLabel = 'Copied',
  iconOnly = false,
  variant = 'secondary',
  size = 'sm',
  disabled = false,
  className = '',
}) {
  const { copied, copy } = useClipboard()
  const toast = useToast()

  async function handleClick(event) {
    event.stopPropagation()
    try {
      await copy(typeof text === 'function' ? text() : text)
    } catch {
      toast.error('Could not copy. Select the text and copy it manually.')
    }
  }

  const Icon = copied ? Check : Copy
  const buttonSize = iconOnly ? (size === 'sm' ? 'icon-sm' : 'icon') : size

  return (
    <Button
      variant={variant}
      size={buttonSize}
      onClick={handleClick}
      disabled={disabled}
      aria-label={iconOnly ? (copied ? copiedLabel : label) : undefined}
      title={iconOnly ? label : undefined}
      className={className}
    >
      <Icon className={`size-4 ${copied ? 'text-success' : ''}`} aria-hidden="true" />
      {!iconOnly && (copied ? copiedLabel : label)}
    </Button>
  )
}
