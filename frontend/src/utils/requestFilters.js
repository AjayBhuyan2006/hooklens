/** What the form holds, checked on the client for quick feedback. The server checks again. */
export function validateFilters(draft) {
  const errors = {}
  if (draft.responseStatus !== '') {
    const code = Number(draft.responseStatus)
    if (!Number.isInteger(code) || code < 100 || code > 599) errors.responseStatus = 'Use a number from 100 to 599.'
  }
  if (draft.from && draft.to && new Date(draft.from) > new Date(draft.to)) {
    errors.from = 'The start is after the end.'
  }
  return errors
}
