import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api, unwrap } from '@/api/client'
import { ApiError } from '@/api/errors'

import { authStore, bootstrapAuth, changePassword, login, logout, refreshSession } from './store'

const USER = {
  id: 1,
  email: 'a@x.io',
  username: null,
  role: 'user',
  timezone: 'UTC',
  auto_leave_forbidden_chats: false,
  terms_accepted_at: null,
  last_login_at: null,
  created_at: '2026-01-01T00:00:00Z',
}
const tokens = (token: string) => ({ access_token: token, token_type: 'bearer', expires_in: 900, user: USER })
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const failure = (status: number, code: string) => json(status, { code, message: code, params: {} })

type Handler = (request: Request) => Response | Promise<Response>
function mockApi(routes: Record<string, Handler>) {
  const calls: Request[] = []
  const fetchMock = vi.fn(async (request: Request) => {
    calls.push(request.clone())
    const path = new URL(request.url).pathname
    const handler = routes[`${request.method} ${path}`]
    if (!handler) throw new Error(`unexpected ${request.method} ${path}`)
    return handler(request)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

beforeEach(() => {
  authStore.reset()
  vi.useRealTimers()
})
afterEach(() => vi.unstubAllGlobals())

describe('auth store', () => {
  it('login keeps the user and the token in memory', async () => {
    const calls = mockApi({ 'POST /api/v1/auth/login': () => json(200, tokens('T1')) })
    await login('a@x.io', 'secret pass')
    expect(authStore.getSnapshot()).toEqual({ status: 'authenticated', user: USER })
    expect(authStore.getToken()).toBe('T1')
    expect(await calls[0].json()).toEqual({ email: 'a@x.io', password: 'secret pass', language: expect.stringMatching(/^(uk|ru|en)$/) })
    expect(JSON.stringify(Object.entries(localStorage))).not.toContain('T1')
  })

  it('wrong credentials throw a translatable ApiError and stay anonymous', async () => {
    mockApi({ 'POST /api/v1/auth/login': () => failure(401, 'INVALID_CREDENTIALS') })
    await expect(login('a@x.io', 'x')).rejects.toMatchObject({ status: 401, code: 'INVALID_CREDENTIALS' })
    expect(authStore.getSnapshot().user).toBeNull()
    expect(authStore.getToken()).toBeNull()
  })

  it('bootstrap restores the session from the refresh cookie', async () => {
    mockApi({ 'POST /api/v1/auth/refresh': () => json(200, tokens('R1')) })
    await bootstrapAuth()
    expect(authStore.getSnapshot().status).toBe('authenticated')
    expect(authStore.getToken()).toBe('R1')
  })

  it('bootstrap without a valid cookie ends anonymous (after one more try)', async () => {
    const calls = mockApi({ 'POST /api/v1/auth/refresh': () => failure(401, 'REFRESH_INVALID') })
    await bootstrapAuth()
    expect(authStore.getSnapshot()).toEqual({ status: 'anonymous', user: null })
    expect(calls).toHaveLength(2)
  })

  it('a second try catches a cookie another tab has just rotated', async () => {
    let n = 0
    mockApi({
      'POST /api/v1/auth/refresh': () => (n++ === 0 ? failure(401, 'REFRESH_INVALID') : json(200, tokens('R2'))),
    })
    await bootstrapAuth()
    expect(authStore.getSnapshot().status).toBe('authenticated')
  })

  it('no connection at start is not a session', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
    await bootstrapAuth()
    expect(authStore.getSnapshot().status).toBe('anonymous')
  })

  it('parallel refreshes share one request', async () => {
    const calls = mockApi({ 'POST /api/v1/auth/refresh': () => json(200, tokens('R3')) })
    const results = await Promise.all([refreshSession(), refreshSession(), refreshSession()])
    expect(results).toEqual([true, true, true])
    expect(calls).toHaveLength(1)
  })

  it('logout clears the session even if the request fails', async () => {
    mockApi({
      'POST /api/v1/auth/login': () => json(200, tokens('T1')),
      'POST /api/v1/auth/logout': () => failure(500, 'INTERNAL_ERROR'),
    })
    await login('a@x.io', 'secret pass')
    await logout()
    expect(authStore.getSnapshot()).toEqual({ status: 'anonymous', user: null, loggedOut: true }) // not an expired session
    expect(authStore.getToken()).toBeNull()
  })

  it('change password takes the fresh token', async () => {
    mockApi({
      'POST /api/v1/auth/login': () => json(200, tokens('T1')),
      'POST /api/v1/auth/change-password': () => json(200, tokens('T2')),
    })
    await login('a@x.io', 'secret pass')
    await changePassword('secret pass', 'new secret pass')
    expect(authStore.getToken()).toBe('T2')
  })
})

describe('api client', () => {
  it('sends the access token', async () => {
    const calls = mockApi({
      'POST /api/v1/auth/login': () => json(200, tokens('T1')),
      'GET /api/v1/me': () => json(200, USER),
    })
    await login('a@x.io', 'secret pass')
    unwrap(await api.GET('/api/v1/me'))
    expect(calls[1].headers.get('authorization')).toBe('Bearer T1')
  })

  it('refreshes once on TOKEN_EXPIRED and repeats the request with the new token', async () => {
    let first = true
    const calls = mockApi({
      'POST /api/v1/auth/login': () => json(200, tokens('OLD')),
      'POST /api/v1/auth/refresh': () => json(200, tokens('NEW')),
      'GET /api/v1/me': (request) => {
        if (first) {
          first = false
          return failure(401, 'TOKEN_EXPIRED')
        }
        return request.headers.get('authorization') === 'Bearer NEW' ? json(200, USER) : failure(401, 'TOKEN_INVALID')
      },
    })
    await login('a@x.io', 'secret pass')
    expect(unwrap(await api.GET('/api/v1/me')).email).toBe('a@x.io')
    expect(calls.map((c) => `${c.method} ${new URL(c.url).pathname}`)).toEqual([
      'POST /api/v1/auth/login',
      'GET /api/v1/me',
      'POST /api/v1/auth/refresh',
      'GET /api/v1/me',
    ])
  })

  it('does not loop when the refresh fails: the user is logged out', async () => {
    mockApi({
      'POST /api/v1/auth/login': () => json(200, tokens('OLD')),
      'POST /api/v1/auth/refresh': () => failure(401, 'REFRESH_INVALID'),
      'GET /api/v1/me': () => failure(401, 'TOKEN_EXPIRED'),
    })
    await login('a@x.io', 'secret pass')
    await expect(async () => unwrap(await api.GET('/api/v1/me'))).rejects.toMatchObject({ code: 'TOKEN_EXPIRED' })
    expect(authStore.getSnapshot().status).toBe('anonymous')
  })

  it('does not retry other 401s (wrong login keeps its own error)', async () => {
    const calls = mockApi({ 'POST /api/v1/auth/login': () => failure(401, 'INVALID_CREDENTIALS') })
    await expect(login('a@x.io', 'x')).rejects.toBeInstanceOf(ApiError)
    expect(calls).toHaveLength(1)
  })

  it('reports a lost connection as NETWORK_ERROR', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
    await expect(login('a@x.io', 'x')).rejects.toMatchObject({ status: 0, code: 'NETWORK_ERROR' })
  })
})
