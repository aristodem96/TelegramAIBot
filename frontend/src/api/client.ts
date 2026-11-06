import createClient from 'openapi-fetch'

import { ApiError, toApiError } from './errors'
import type { paths } from './schema'

/** The auth store plugs in here, so the client does not import it (no import cycle). */
export const authHooks = {
  getToken: (): string | null => null,
  /** Gets a new access token with the refresh cookie; true when the session goes on. */
  refresh: async (): Promise<boolean> => false,
}

const RETRY_CODES = new Set(['TOKEN_EXPIRED', 'TOKEN_INVALID'])

async function errorCode(response: Response): Promise<string | null> {
  try {
    const body = await response.clone().json()
    return typeof body?.code === 'string' ? body.code : null
  } catch {
    return null
  }
}

/** Adds the access token; when the API says it expired, refreshes once (single flight) and repeats the request. */
async function authFetch(request: Request): Promise<Response> {
  const retry = request.clone()
  const token = authHooks.getToken()
  if (token) request.headers.set('Authorization', `Bearer ${token}`)

  let response: Response
  try {
    response = await globalThis.fetch(request)
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', 'Network error')
  }
  const isAuthCall = new URL(request.url).pathname.startsWith('/api/v1/auth/')
  if (response.status === 401 && !isAuthCall && RETRY_CODES.has((await errorCode(response)) ?? '')) {
    if (await authHooks.refresh()) {
      const fresh = authHooks.getToken()
      if (fresh) retry.headers.set('Authorization', `Bearer ${fresh}`)
      try {
        return await globalThis.fetch(retry)
      } catch {
        throw new ApiError(0, 'NETWORK_ERROR', 'Network error')
      }
    }
  }
  return response
}

export const api = createClient<paths>({
  baseUrl: typeof location !== 'undefined' ? location.origin : 'http://localhost',
  fetch: authFetch,
})

type Result<T> = { data?: T; error?: unknown; response: Response }

/** Returns the data of a call or throws `ApiError`, so screens handle errors in one place (`try` / `useMutation`). */
export function unwrap<T>(result: Result<T>): T {
  if (result.error !== undefined || result.data === undefined) {
    if (result.response.status === 204) return undefined as T
    throw toApiError(result.response.status, result.error)
  }
  return result.data
}
