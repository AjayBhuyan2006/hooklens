import axios from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'
import api, { API_BASE_URL, ApiError, getTotalCount, setUnauthorizedHandler, toApiError } from './api'

const responseError = (status, data) => ({ response: { status, data } })

describe('toApiError', () => {
  it('uses a string detail as the message', () => {
    const error = toApiError(responseError(404, { detail: 'Hook not found' }))

    expect(error).toBeInstanceOf(ApiError)
    expect(error.message).toBe('Hook not found')
    expect(error.status).toBe(404)
  })

  it('keeps the short code the API adds to some errors', () => {
    const error = toApiError(
      responseError(401, { detail: 'Your session has expired. Please log in again.', code: 'session_expired' }),
    )

    expect(error.code).toBe('session_expired')
    expect(error.message).toBe('Your session has expired. Please log in again.')
    expect(toApiError(responseError(404, { detail: 'Hook not found' })).code).toBeNull()
  })

  it('turns FastAPI validation errors into field errors', () => {
    const error = toApiError(
      responseError(422, {
        detail: [
          {
            loc: ['body', 'relay_url'],
            msg: 'Value error, relay_url must be a valid http or https URL',
          },
          { loc: ['body', 'name'], msg: 'String should have at most 100 characters' },
        ],
      }),
    )

    expect(error.status).toBe(422)
    expect(error.fieldErrors).toEqual({
      relay_url: 'relay_url must be a valid http or https URL',
      name: 'String should have at most 100 characters',
    })
    expect(error.message).toBe('relay_url must be a valid http or https URL')
  })

  it('has a generic message for errors without a detail', () => {
    expect(toApiError(responseError(500, {})).message).toBe(
      'The server returned an error (HTTP 500).',
    )
  })

  it('explains an unreachable backend and names the address', () => {
    const error = toApiError({ request: {}, message: 'Network Error' })

    expect(error.status).toBeNull()
    expect(error.message).toContain(API_BASE_URL)
    expect(error.message).toContain('CORS')
  })

  it('explains timeouts', () => {
    expect(toApiError({ code: 'ECONNABORTED' }).message).toMatch(/too long/)
  })

  it('returns an existing ApiError unchanged', () => {
    const original = new ApiError('x')

    expect(toApiError(original)).toBe(original)
  })
})

describe('getTotalCount', () => {
  it('reads the X-Total-Count header', () => {
    expect(getTotalCount({ headers: { 'x-total-count': '42' } })).toBe(42)
  })

  it('uses the fallback when the header is missing or invalid', () => {
    expect(getTotalCount({ headers: {} }, 7)).toBe(7)
    expect(getTotalCount({ headers: { 'x-total-count': 'abc' } }, 3)).toBe(3)
    expect(getTotalCount({}, 1)).toBe(1)
  })
})

describe('axios cancellation', () => {
  it('is recognised by axios.isCancel (the interceptor lets it through untouched)', () => {
    expect(axios.isCancel(new axios.CanceledError('cancelled'))).toBe(true)
  })
})


describe('how the client authenticates', () => {
  it('sends the login cookie and the CSRF header, and never an Authorization header', () => {
    expect(api.defaults.withCredentials).toBe(true)
    expect(api.defaults.headers['X-Requested-By']).toBe('hooklens')
    expect(api.defaults.headers.Authorization).toBeUndefined()
  })
})

describe('401 handling', () => {
  const original = api.defaults.adapter
  afterEach(() => {
    api.defaults.adapter = original
    setUnauthorizedHandler(null)
  })

  function answerWith(status, data = { detail: 'x' }) {
    api.defaults.adapter = (config) =>
      Promise.reject(
        new axios.AxiosError('failed', 'ERR_BAD_REQUEST', config, null, {
          status,
          data,
          headers: {},
          config,
        }),
      )
  }

  it('tells the app that the session ended when a data request gets 401', async () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    answerWith(401, { detail: 'Not authenticated' })

    await expect(api.get('/api/hooks')).rejects.toMatchObject({ status: 401 })

    expect(handler).toHaveBeenCalledTimes(1)
  })

  it('does not treat a wrong password or the startup check as an expired session', async () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    answerWith(401, { detail: 'Incorrect email or password' })

    await expect(api.post('/api/auth/login', {})).rejects.toMatchObject({
      message: 'Incorrect email or password',
    })
    await expect(api.get('/api/auth/me')).rejects.toMatchObject({ status: 401 })

    expect(handler).not.toHaveBeenCalled()
  })

  it('ignores other errors', async () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    answerWith(404)

    await expect(api.get('/api/hooks/9')).rejects.toMatchObject({ status: 404 })

    expect(handler).not.toHaveBeenCalled()
  })
})
