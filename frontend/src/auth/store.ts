import { useSyncExternalStore } from 'react'

import { api, authHooks, unwrap } from '@/api/client'
import { ApiError } from '@/api/errors'
import type { components } from '@/api/schema'

export type User = components['schemas']['UserOut']
type TokenResponse = components['schemas']['TokenResponse']

export type AuthState = {
  status: 'loading' | 'authenticated' | 'anonymous'
  user: User | null
  /** The user pressed "Log out" (not an expired session): the login page must not send the next login "back". */
  loggedOut?: boolean
}

/** The access token lives only in memory (never in storage); a reload restores the session from the refresh cookie. */
let accessToken: string | null = null
let state: AuthState = { status: 'loading', user: null }
const listeners = new Set<() => void>()

function setState(next: AuthState) {
  state = next
  listeners.forEach((l) => l())
}

function applySession(tokens: TokenResponse) {
  accessToken = tokens.access_token
  setState({ status: 'authenticated', user: tokens.user })
}

function clearSession() {
  accessToken = null
  setState({ status: 'anonymous', user: null })
}

export const authStore = {
  subscribe(listener: () => void) {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
  getSnapshot: () => state,
  getToken: () => accessToken,
  /** Test helper: back to the initial state. */
  reset() {
    accessToken = null
    refreshing = null
    setState({ status: 'loading', user: null })
  },
}

let refreshing: Promise<boolean> | null = null
const REFRESH_RETRY_DELAY = 300

async function refreshOnce(): Promise<'ok' | 'rejected' | 'offline'> {
  try {
    applySession(unwrap(await api.POST('/api/v1/auth/refresh')))
    return 'ok'
  } catch (error) {
    return error instanceof ApiError && error.status === 0 ? 'offline' : 'rejected'
  }
}

/**
 * Exchanges the refresh cookie for a new access token. Parallel callers share one request. A rejection is tried once
 * more shortly after: another tab may have rotated the cookie at the same moment, and the browser now holds the new one.
 */
export function refreshSession(): Promise<boolean> {
  refreshing ??= (async () => {
    let result = await refreshOnce()
    if (result === 'rejected') {
      await new Promise((resolve) => setTimeout(resolve, REFRESH_RETRY_DELAY))
      result = await refreshOnce()
    }
    if (result === 'rejected') clearSession()
    if (result === 'offline' && state.status === 'loading') clearSession()
    return result === 'ok'
  })().finally(() => {
    refreshing = null
  })
  return refreshing
}

authHooks.getToken = authStore.getToken
authHooks.refresh = refreshSession

export async function bootstrapAuth() {
  await refreshSession()
}

export async function login(email: string, password: string) {
  applySession(unwrap(await api.POST('/api/v1/auth/login', { body: { email, password } })))
}

export async function loginWithTelegram(auth: Record<string, string | number>, acceptTerms = false) {
  applySession(unwrap(await api.POST('/api/v1/auth/telegram', { body: { auth, accept_terms: acceptTerms } })))
}

export async function register(email: string, password: string, acceptTerms: boolean) {
  applySession(
    unwrap(await api.POST('/api/v1/auth/register', { body: { email, password, accept_terms: acceptTerms } })),
  )
}

export async function logout() {
  try {
    await api.POST('/api/v1/auth/logout')
  } finally {
    accessToken = null
    setState({ status: 'anonymous', user: null, loggedOut: true })
  }
}

/** The user object changed on the server (a setting): keep the session, replace the profile. */
export function updateUser(user: User) {
  if (state.status === 'authenticated') setState({ status: 'authenticated', user })
}

export async function changePassword(currentPassword: string, newPassword: string) {
  applySession(
    unwrap(
      await api.POST('/api/v1/auth/change-password', {
        body: { current_password: currentPassword, new_password: newPassword },
      }),
    ),
  )
}

export function useAuth(): AuthState {
  return useSyncExternalStore(authStore.subscribe, authStore.getSnapshot)
}
