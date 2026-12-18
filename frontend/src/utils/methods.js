const KNOWN = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

/** The CSS colour used for a request's left edge in tables. */
export function methodColor(method) {
  return `var(--color-m-${KNOWN.includes(method) ? method.toLowerCase() : 'other'})`
}
