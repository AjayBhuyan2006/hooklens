import { describe, expect, it } from 'vitest'
import {
  describeBody,
  headersToText,
  hexDump,
  prettyPrintJson,
  queryParamsToText,
  tokenizeJson,
} from './body'

describe('prettyPrintJson', () => {
  it('indents nested objects and arrays', () => {
    expect(prettyPrintJson('{"a":1,"b":[1,2],"c":{"d":true}}')).toBe(
      ['{', '  "a": 1,', '  "b": [', '    1,', '    2', '  ],', '  "c": {', '    "d": true', '  }', '}'].join('\n'),
    )
  })

  it('keeps big integers exactly as written', () => {
    const output = prettyPrintJson('{"id":9007199254740993,"price":10.50}')

    expect(output).toContain('9007199254740993')
    expect(output).toContain('10.50')
  })

  it('keeps empty objects and arrays on one line', () => {
    expect(prettyPrintJson('{"a":{},"b":[ ]}')).toBe('{\n  "a": {},\n  "b": []\n}')
  })

  it('does not touch braces, commas or spaces inside strings', () => {
    const output = prettyPrintJson('{"text":"a, b: {c} \\"quoted\\" [d]"}')

    expect(output).toBe('{\n  "text": "a, b: {c} \\"quoted\\" [d]"\n}')
  })

  it('handles unicode and scalar documents', () => {
    expect(prettyPrintJson('{"n":"héllo ✓"}')).toContain('"héllo ✓"')
    expect(prettyPrintJson('"just a string"')).toBe('"just a string"')
    expect(prettyPrintJson('42')).toBe('42')
  })

  it('throws on invalid JSON', () => {
    expect(() => prettyPrintJson('{"a": ')).toThrow()
    expect(() => prettyPrintJson('not json')).toThrow()
  })
})

describe('tokenizeJson', () => {
  const pretty = '{\n  "name": "Ada",\n  "age": 36,\n  "ok": true,\n  "next": null,\n  "list": [-1.5e3]\n}'

  it('classifies keys, strings, numbers and literals', () => {
    const tokens = tokenizeJson(pretty)
    const typeOf = (text) => tokens.find((token) => token.text === text)?.type

    expect(typeOf('"name"')).toBe('key')
    expect(typeOf('"Ada"')).toBe('string')
    expect(typeOf('36')).toBe('number')
    expect(typeOf('true')).toBe('literal')
    expect(typeOf('null')).toBe('literal')
    expect(typeOf('-1.5e3')).toBe('number')
  })

  it('loses nothing: the tokens join back into the original text', () => {
    expect(
      tokenizeJson(pretty)
        .map((token) => token.text)
        .join(''),
    ).toBe(pretty)
  })

  it('treats a string that merely contains a colon as a string', () => {
    const tokens = tokenizeJson('{\n  "url": "http://x.test/a:b"\n}')

    expect(tokens.find((token) => token.text === '"http://x.test/a:b"').type).toBe('string')
  })
})

describe('describeBody', () => {
  const base = { body: '', body_size: 0, body_encoding: 'utf-8', content_type: null }

  it('recognises an empty body', () => {
    expect(describeBody(base)).toEqual({ kind: 'empty' })
    expect(describeBody(null)).toEqual({ kind: 'empty' })
  })

  it('pretty-prints JSON announced by the content type', () => {
    const result = describeBody({
      ...base,
      body: '{"a":1}',
      body_size: 7,
      content_type: 'application/json; charset=utf-8',
    })

    expect(result).toEqual({ kind: 'json', text: '{\n  "a": 1\n}' })
  })

  it('also recognises JSON when the content type says nothing', () => {
    expect(describeBody({ ...base, body: '[1,2]', body_size: 5 }).kind).toBe('json')
  })

  it('falls back to text when JSON is announced but invalid', () => {
    const result = describeBody({
      ...base,
      body: '{broken',
      body_size: 7,
      content_type: 'application/json',
    })

    expect(result).toEqual({ kind: 'text', text: '{broken' })
  })

  it('does not treat a bare number as JSON unless announced', () => {
    expect(describeBody({ ...base, body: '12345', body_size: 5 }).kind).toBe('text')
  })

  it('shows plain text and form data as text', () => {
    expect(describeBody({ ...base, body: 'hello', body_size: 5 })).toEqual({
      kind: 'text',
      text: 'hello',
    })
    expect(describeBody({ ...base, body: 'a=1&b=2', body_size: 7 }).kind).toBe('text')
  })

  it('reports binary bodies with their base64 and size', () => {
    expect(
      describeBody({ ...base, body: 'AAEC', body_size: 3, body_encoding: 'base64' }),
    ).toEqual({ kind: 'binary', base64: 'AAEC', size: 3 })
  })
})

describe('hexDump', () => {
  it('formats offset, hex bytes and an ASCII column', () => {
    expect(hexDump('SGVsbG8=')).toEqual([
      `00000000  48 65 6c 6c 6f${' '.repeat(47 - 14)}  |Hello|`,
    ])
  })

  it('wraps at 16 bytes per line and shows unprintable bytes as dots', () => {
    const base64 = btoa(String.fromCharCode(...Array.from({ length: 20 }, (_, i) => i)))
    const lines = hexDump(base64)

    expect(lines).toHaveLength(2)
    expect(lines[0].startsWith('00000000  00 01 02')).toBe(true)
    expect(lines[0].endsWith('|................|')).toBe(true)
    expect(lines[1].startsWith('00000010  10 11 12 13')).toBe(true)
  })

  it('stops after maxBytes', () => {
    const base64 = btoa('a'.repeat(100))

    expect(hexDump(base64, 32)).toHaveLength(2)
  })

  it('returns nothing for invalid base64', () => {
    expect(hexDump('***not base64***')).toEqual([])
  })
})

describe('copy text helpers', () => {
  it('formats headers as name: value lines', () => {
    expect(headersToText({ 'content-type': 'text/plain', 'x-a': '1' })).toBe(
      'content-type: text/plain\nx-a: 1',
    )
    expect(headersToText({})).toBe('')
  })

  it('formats repeated query parameters one per line', () => {
    expect(queryParamsToText({ tag: ['a', 'b'], x: ['1'] })).toBe('tag=a\ntag=b\nx=1')
  })
})
