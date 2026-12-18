import { Check, Copy, Terminal } from 'lucide-react'
import { useState } from 'react'
import { useClipboard } from '../../hooks/useClipboard'
import { useToast } from '../../hooks/useToast'
import { getCurlExport } from '../../services/captureService'
import Button from '../ui/Button'

const STYLES = [
  { id: 'bash', label: 'bash / macOS / Linux' },
  { id: 'powershell', label: 'Windows PowerShell' },
]

/**
 * "Copy cURL": asks the server for a command that repeats the captured request,
 * copies it, and shows what could NOT be included (redacted headers, binary
 * bodies). Redacted values are never stored, so they can never be exported.
 */
export default function CurlButton({ hookId, captureId }) {
  const [style, setStyle] = useState('bash')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const { copied, copy } = useClipboard()
  const toast = useToast()

  async function handleCopy() {
    setBusy(true)
    try {
      const exported = await getCurlExport(hookId, captureId, style)
      setResult(exported)
      await copy(exported.command)
    } catch (error) {
      toast.error(error?.message ?? 'Could not create the cURL command.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <div>
          <label htmlFor="curl-style" className="mb-1.5 block text-sm font-medium text-ink-soft">
            Command for
          </label>
          <select
            id="curl-style"
            value={style}
            onChange={(event) => {
              setStyle(event.target.value)
              setResult(null)
            }}
            className="h-8 rounded-md border border-line-strong bg-ground px-2 text-[13px] text-ink"
          >
            {STYLES.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <Button size="sm" onClick={handleCopy} loading={busy}>
          {copied ? (
            <Check className="size-4 text-success" aria-hidden="true" />
          ) : (
            <Copy className="size-4" aria-hidden="true" />
          )}
          {copied ? 'Copied cURL' : 'Copy cURL'}
        </Button>
      </div>

      {result && (
        <div className="space-y-2">
          <pre
            aria-label="cURL command"
            className="max-h-72 overflow-auto rounded-md border border-line bg-ground p-3 font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap break-all text-ink-soft"
          >
            {result.command}
          </pre>
          {result.notes.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-[13px] text-mute">
              {result.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {!result && (
        <p className="flex items-center gap-1.5 text-[13px] text-mute">
          <Terminal className="size-3.5" aria-hidden="true" />
          Sensitive header values were never stored, so they are not in the command.
        </p>
      )}
    </div>
  )
}
