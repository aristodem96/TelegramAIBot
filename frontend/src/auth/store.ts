import i18n from 'i18next'
import { useSyncExternalStore } from 'react'

import { api, authHooks, unwrap } from '@/api/client'
import { ApiError } from '@/api/errors'
import type { components } from '@/api/schema'
import { currentSource } from '@/lib/attribution'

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

type Lang = 'uk' | 'ru' | 'en'

/** The language of letters (ADR-053): the interface's, if the site has it. */
function letterLanguage(): Lang {
  const code = i18n.language
  return code === 'ru' || code === 'en' ? code : 'uk'
}

/** 403 `EMAIL_NOT_VERIFIED` {email}: the e-mail of a new registration is not confirmed yet (a new letter went out). */
export async function login(email: string, password: string) {
  applySession(
    unwrap(await api.POST('/api/v1/auth/login', { body: { email, password, language: letterLanguage() } })),
  )
}

export async function loginWithTelegram(auth: Record<string, string | number>, acceptTerms = false) {
  applySession(
    unwrap(
      await api.POST('/api/v1/auth/telegram', { body: { auth, accept_terms: acceptTerms, source: currentSource() } }),
    ),
  )
}

/** The ID token of the Google button (ADR-059); `acceptTerms` registers an unknown Google account. */
export async function loginWithGoogle(credential: string, acceptTerms = false) {
  applySession(
    unwrap(
      await api.POST('/api/v1/auth/google', {
        body: { credential, accept_terms: acceptTerms, source: currentSource() },
      }),
    ),
  )
}

/** Returns the e-mail to confirm when the server sent a code (ADR-053), or null when the session started at once. */
export async function register(email: string, password: string, acceptTerms: boolean): Promise<string | null> {
  const result = unwrap(
    await api.POST('/api/v1/auth/register', {
      body: { email, password, accept_terms: acceptTerms, language: letterLanguage(), source: currentSource() },
    }),
  )
  if ('access_token' in result) {
    applySession(result)
    return null
  }
  return result.email
}

/** The code from the letter (or the token of its link): the e-mail is confirmed and the session starts. */
export async function verifyEmail(email: string, proof: { code?: string; token?: string }) {
  applySession(unwrap(await api.POST('/api/v1/auth/email/verify', { body: { email, ...proof } })))
}

export async function resendVerification(email: string) {
  unwrap(await api.POST('/api/v1/auth/email/resend', { body: { email, language: letterLanguage() } }))
}

export async function forgotPassword(email: string) {
  unwrap(await api.POST('/api/v1/auth/password/forgot', { body: { email, language: letterLanguage() } }))
}

/** A new password by the code (or the link) from the letter; the session starts with it. */
export async function resetPassword(email: string, proof: { code?: string; token?: string }, password: string) {
  applySession(unwrap(await api.POST('/api/v1/auth/password/reset', { body: { email, password, ...proof } })))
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
