/**
 * Helpers that turn a captured request body into something readable.
 *
 * The API sends the body as `body` plus `body_encoding`:
 *   "utf-8"   the body is text
 *   "base64"  the body is binary (or not valid text), encoded as base64
 */

/**
 * Re-indents JSON text WITHOUT parsing it into JavaScript values, so numbers
 * keep their exact digits (JSON.parse would round 9007199254740993) and key
 * order is untouched. Throws if the text is not valid JSON.
 */
export function prettyPrintJson(text) {
  JSON.parse(text) // validates; throws SyntaxError on bad input

  const indentUnit = '  '
  let output = ''
  let depth = 0
  let inString = false
  let escaped = false

  for (let index = 0; index < text.length; index += 1) {
    const char = text[index]

    if (inString) {
      output += char
      if (escaped) escaped = false
      else if (char === '\\') escaped = true
      else if (char === '"') inString = false
      continue
    }

    if (char === ' ' || char === '\n' || char === '\r' || char === '\t') continue

    if (char === '"') {
      inString = true
      output += char
    } else if (char === '{' || char === '[') {
      // Keep empty containers on one line: {} and [].
      let next = index + 1
      while (/\s/.test(text[next] ?? '')) next += 1
      const closing = char === '{' ? '}' : ']'
      if (text[next] === closing) {
        output += char + closing
        index = next
      } else {
        depth += 1
        output += `${char}\n${indentUnit.repeat(depth)}`
      }
    } else if (char === '}' || char === ']') {
      depth -= 1
      output += `\n${indentUnit.repeat(depth)}${char}`
    } else if (char === ',') {
      output += `,\n${indentUnit.repeat(depth)}`
    } else if (char === ':') {
      output += ': '
    } else {
      output += char
    }
  }
  return output
}

const JSON_TOKEN =
  /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(?=\s*:))|("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*")|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g

/**
 * Splits pretty-printed JSON into [{ type, text }] so it can be coloured with
 * ordinary React elements (no HTML strings, so nothing can be injected).
 * type is one of: key, string, literal, number, plain.
 */
export function tokenizeJson(text) {
  const tokens = []
  let lastIndex = 0
  for (const match of text.matchAll(JSON_TOKEN)) {
    if (match.index > lastIndex) {
      tokens.push({ type: 'plain', text: text.slice(lastIndex, match.index) })
    }
    const type = match[1] ? 'key' : match[2] ? 'string' : match[3] ? 'literal' : 'number'
    tokens.push({ type, text: match[0] })
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < text.length) tokens.push({ type: 'plain', text: text.slice(lastIndex) })
  return tokens
}

/**
 * Decides how the inspector shows a capture's body.
 *
 * Returns one of:
 *   { kind: 'empty' }
 *   { kind: 'json',   text }                 valid JSON, pretty-printed
 *   { kind: 'text',   text }                 anything else that is text
 *   { kind: 'binary', base64, size }         not text; shown as base64 + hex
 */
export function describeBody(capture) {
  if (!capture || capture.body_size === 0 || capture.body === '') return { kind: 'empty' }

  if (capture.body_encoding === 'base64') {
    return { kind: 'binary', base64: capture.body, size: capture.body_size }
  }

  const text = capture.body
  const looksLikeJson =
    /json/i.test(capture.content_type ?? '') || /^\s*[{[]/.test(text)
  if (looksLikeJson) {
    try {
      return { kind: 'json', text: prettyPrintJson(text) }
    } catch {
      // Not valid JSON after all: fall through and show it as text.
    }
  }
  return { kind: 'text', text }
}

/** A classic hex dump of the first `maxBytes` bytes of a base64 string. */
export function hexDump(base64, maxBytes = 256) {
  let binary
  try {
    binary = atob(base64)
  } catch {
    return []
  }
  const length = Math.min(binary.length, maxBytes)
  const lines = []
  for (let offset = 0; offset < length; offset += 16) {
    const chunk = Array.from({ length: Math.min(16, length - offset) }, (_, i) =>
      binary.charCodeAt(offset + i),
    )
    const hex = chunk.map((byte) => byte.toString(16).padStart(2, '0')).join(' ')
    const ascii = chunk
      .map((byte) => (byte >= 32 && byte < 127 ? String.fromCharCode(byte) : '.'))
      .join('')
    lines.push(`${offset.toString(16).padStart(8, '0')}  ${hex.padEnd(47, ' ')}  |${ascii}|`)
  }
  return lines
}

/** Headers as "name: value" lines, ready to paste into a terminal or a bug report. */
export function headersToText(headers) {
  return Object.entries(headers ?? {})
    .map(([name, value]) => `${name}: ${value}`)
    .join('\n')
}

/** Query parameters as "name=value" lines (one line per value). */
export function queryParamsToText(queryParams) {
  return Object.entries(queryParams ?? {})
    .flatMap(([name, values]) => values.map((value) => `${name}=${value}`))
    .join('\n')
}
