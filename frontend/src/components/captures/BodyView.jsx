import { Inbox } from 'lucide-react'
import { useMemo } from 'react'
import { describeBody, hexDump, tokenizeJson } from '../../utils/body'
import { formatBytes } from '../../utils/format'
import CopyButton from '../ui/CopyButton'
import { EmptyState } from '../ui/States'

const TOKEN_COLORS = {
  key: 'text-m-get',
  string: 'text-m-post',
  number: 'text-accent-strong',
  literal: 'text-m-put',
  plain: '',
}

// Colouring creates one element per token; very large bodies are shown plain.
const HIGHLIGHT_LIMIT = 100_000
const BASE64_PREVIEW_CHARS = 2_000

function Code({ children }) {
  return (
    <pre className="max-h-[32rem] overflow-auto rounded-md border border-line bg-ground p-4 font-mono text-[13px] leading-6 text-ink-soft">
      {children}
    </pre>
  )
}

function JsonCode({ text }) {
  const tokens = useMemo(
    () => (text.length > HIGHLIGHT_LIMIT ? null : tokenizeJson(text)),
    [text],
  )
  if (!tokens) return <Code>{text}</Code>
  return (
    <Code>
      {tokens.map((token, index) => (
        <span key={index} className={TOKEN_COLORS[token.type]}>
          {token.text}
        </span>
      ))}
    </Code>
  )
}

function BinaryBody({ base64, size }) {
  const dump = useMemo(() => hexDump(base64), [base64])
  const truncated = base64.length > BASE64_PREVIEW_CHARS
  return (
    <div className="space-y-4">
      <p className="text-sm text-mute">
        This body is binary or not valid text ({formatBytes(size)}). It is shown as a hex dump of
        the first bytes; “Copy base64” copies all of it.
      </p>
      <Code>{dump.join('\n')}</Code>
      <details className="group">
        <summary className="cursor-pointer text-sm text-ink-soft hover:text-ink">Base64</summary>
        <div className="mt-2">
          <Code>{truncated ? `${base64.slice(0, BASE64_PREVIEW_CHARS)}…` : base64}</Code>
          {truncated && (
            <p className="mt-1.5 text-[13px] text-mute">Showing the first {BASE64_PREVIEW_CHARS} characters.</p>
          )}
        </div>
      </details>
    </div>
  )
}

/** Shows a captured body as formatted JSON, plain text, a hex dump, or "empty". */
export default function BodyView({ capture }) {
  const body = useMemo(() => describeBody(capture), [capture])

  if (body.kind === 'empty') {
    return (
      <EmptyState
        icon={Inbox}
        title="No body"
        description="This request was sent without a body."
      />
    )
  }

  const copyText = body.kind === 'binary' ? body.base64 : capture.body
  const kindLabel = { json: 'JSON', text: 'Text', binary: 'Binary' }[body.kind]

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-mute">
          {kindLabel} · {formatBytes(capture.body_size)}
        </p>
        <CopyButton
          text={copyText}
          label={body.kind === 'binary' ? 'Copy base64' : 'Copy body'}
        />
      </div>
      {body.kind === 'json' && <JsonCode text={body.text} />}
      {body.kind === 'text' && <Code>{body.text}</Code>}
      {body.kind === 'binary' && <BinaryBody base64={body.base64} size={body.size} />}
    </div>
  )
}

