import { useCallback, useEffect, useRef, useState } from 'react'

/** Copies text. Falls back to a hidden textarea where the Clipboard API is unavailable. */
export async function writeClipboard(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  const succeeded = document.execCommand('copy')
  textarea.remove()
  if (!succeeded) throw new Error('Copy failed')
}

/** `copied` is true for a moment after a successful copy(). copy() rejects on failure. */
export function useClipboard(resetAfterMs = 1600) {
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)

  const copy = useCallback(
    async (text) => {
      await writeClipboard(text)
      setCopied(true)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setCopied(false), resetAfterMs)
    },
    [resetAfterMs],
  )

  useEffect(() => () => clearTimeout(timer.current), [])

  return { copied, copy }
}
