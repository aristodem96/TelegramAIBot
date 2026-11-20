import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { LoginPage } from '@/pages/LoginPage'
import { RegisterPage } from '@/pages/RegisterPage'
import { TelegramCard } from '@/pages/settings/cards'
import { failure, json, mockApi, renderApp } from '@/test-utils'

const user = (over: Record<string, unknown> = {}) => ({
  id: 1, email: 'a@x.io', username: null, telegram_linked: false, email_login: true, role: 'user', timezone: 'UTC',
  auto_leave_forbidden_chats: false, terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z', ...over,
}) // fmt: skip
const config = (enabled = true) => json(200, { enabled, bot_username: enabled ? 'MyLoginBot' : null, bot_id: enabled ? 4242 : null })
const widgetData = { id: 777, first_name: 'Annie', username: 'annie', auth_date: 1790000000, hash: 'abc' }

const auth = vi.fn()

/** telegram.org's script is not loaded in tests: this stands in for its `Telegram.Login.auth` (the pop-up). */
function stubWidget() {
  auth.mockReset()
  auth.mockImplementation((_options: unknown, callback: (user: unknown) => void) => callback(widgetData))
  vi.stubGlobal('Telegram', { Login: { auth } })
}

async function pressTelegram() {
  await userEvent.click(await screen.findByRole('button', { name: 'Continue with Telegram' }))
}

beforeEach(async () => {
  stubWidget()
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('log in with Telegram', () => {
  it('shows no button when the server has no login bot', async () => {
    mockApi({ 'GET /api/v1/auth/telegram/config': () => config(false) })
    renderApp(<LoginPage />)
    await screen.findByRole('button', { name: 'Log in' })
    await waitFor(() => expect(screen.queryByTestId('telegram-login')).toBeNull())
  })

  it('sends the widget data unchanged and logs in', async () => {
    const calls = mockApi({
      'GET /api/v1/auth/telegram/config': () => config(),
      'POST /api/v1/auth/telegram': () => json(200, { access_token: 'T', token_type: 'bearer', expires_in: 900, user: user({ telegram_linked: true }) }),
    })
    renderApp(<LoginPage />)
    await screen.findByTestId('telegram-login')
    await pressTelegram()
    expect(auth.mock.calls[0][0]).toMatchObject({ bot_id: 4242, request_access: 'write' })
    await waitFor(() => expect(authStore.getSnapshot().status).toBe('authenticated'))
    const post = calls.find((c) => c.url.endsWith('/auth/telegram') && c.method === 'POST')
    expect(await post?.json()).toEqual({ auth: widgetData, accept_terms: false })
  })

  it('tells an unknown Telegram account to register first', async () => {
    mockApi({
      'GET /api/v1/auth/telegram/config': () => config(),
      'POST /api/v1/auth/telegram': () => failure(404, 'TELEGRAM_NOT_REGISTERED'),
    })
    renderApp(<LoginPage />)
    await screen.findByTestId('telegram-login')
    await pressTelegram()
    expect(await screen.findByText(/not linked yet/)).toBeTruthy()
  })

  it('registers through Telegram only after the terms are accepted', async () => {
    const calls = mockApi({
      'GET /api/v1/auth/telegram/config': () => config(),
      'POST /api/v1/auth/telegram': () => json(200, { access_token: 'T', token_type: 'bearer', expires_in: 900, user: user({ email: null, email_login: false, telegram_linked: true }) }),
    })
    renderApp(<RegisterPage />)
    // The button is visible from the start; before the terms a click only points to the checkbox.
    await screen.findByTestId('telegram-login')
    const hint = 'To sign up with Google or Telegram, first tick the terms box above.'
    expect(screen.getByText(hint)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: hint }))
    expect(calls.some((c) => c.url.endsWith('/auth/telegram') && c.method === 'POST')).toBe(false)
    expect(document.activeElement).toBe(screen.getByRole('checkbox'))
    await userEvent.click(screen.getByRole('checkbox'))
    expect(screen.queryByRole('button', { name: hint })).toBeNull()
    await pressTelegram()
    await waitFor(() => expect(authStore.getSnapshot().status).toBe('authenticated'))
    const post = calls.find((c) => c.url.endsWith('/auth/telegram') && c.method === 'POST')
    expect(await post?.json()).toEqual({ auth: widgetData, accept_terms: true })
  })
})

describe('linking in the settings', () => {
  async function open(me: Record<string, unknown>, extra: Record<string, () => Response> = {}) {
    mockApi({
      'POST /api/v1/auth/refresh': () => json(200, { access_token: 'T', token_type: 'bearer', expires_in: 900, user: me }),
      'GET /api/v1/auth/telegram/config': () => config(),
      ...extra,
    })
    await bootstrapAuth()
    renderApp(<TelegramCard />)
  }

  it('links a Telegram account', async () => {
    await open(user(), { 'POST /api/v1/auth/telegram/link': () => json(200, user({ telegram_linked: true })) })
    await screen.findByTestId('telegram-login')
    await pressTelegram()
    expect(await screen.findByText('Telegram is linked')).toBeTruthy()
  })

  it('unlinks it, and explains when it is the only way to log in', async () => {
    await open(user({ telegram_linked: true, email_login: false }), {
      'DELETE /api/v1/auth/telegram/link': () => failure(409, 'TELEGRAM_ONLY_LOGIN'),
    })
    expect(await screen.findByText('This is your only way to log in: add an e-mail and a password first.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Unlink' }))
    await waitFor(() => expect(screen.getAllByText('This is your only way to log in: add an e-mail and a password first.').length).toBe(2))
  })
})
