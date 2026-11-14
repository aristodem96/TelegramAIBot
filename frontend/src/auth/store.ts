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

/** A flag (never a token) about what this browser last was: "1" had a session, "0" was not logged in. With "1" the home
 * page shows the panel's splash instead of the public landing page while the session is being restored (no landing flash
 * for someone who is about to see their panel); with "0" `public/theme-init.js` may take a visitor who once chose a
 * language to that language's home page at once. No flag: not known yet, nothing is assumed. */
export const SESSION_HINT_KEY = 'session-hint'

function setHint(on: boolean) {
  try {
    localStorage.setItem(SESSION_HINT_KEY, on ? '1' : '0')
  } catch {
    /* private mode */
  }
}

export function hasSessionHint(): boolean {
  try {
    return localStorage.getItem(SESSION_HINT_KEY) === '1'
  } catch {
    return false
  }
}

function applySession(tokens: TokenResponse) {
  accessToken = tokens.access_token
  setHint(true)
  setState({ status: 'authenticated', user: tokens.user })
}

function clearSession() {
  accessToken = null
  setHint(false)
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
    setHint(false)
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

/** What the server (the prerender) and the first client render of a page both see: nobody is logged in. */
const SERVER_STATE: AuthState = { status: 'anonymous', user: null }

export function useAuth(): AuthState {
  return useSyncExternalStore(authStore.subscribe, authStore.getSnapshot, () => SERVER_STATE)
}
