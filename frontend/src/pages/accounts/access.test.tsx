import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, json, mockApi, renderApp } from '@/test-utils'

import { PremiumTerm } from './PremiumTerm'
import { TelegramAccessCard } from './TelegramAccessCard'

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

const pending = (id: string) => ({ id, status: 'pending', items: [], error_code: null, error_text: null })
const session = (hash: string, over: Record<string, unknown> = {}) => ({
  hash, current: false, device: 'Pixel 8', platform: 'Android', system: '14', app: 'Telegram Android 11.2',
  created: '2026-11-08T10:00:00Z', active: '2026-11-08T11:00:00Z', place: 'Berlin, Germany', country_code: 'DE',
  ip: '203.0.113.7', ...over,
}) // fmt: skip

describe('Telegram codes and sessions', () => {
  it('shows the login code from Telegram', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/7/telegram/codes': () => json(202, pending('C1')),
      'GET /api/v1/accounts/telegram/codes/C1': () =>
        json(200, {
          ...pending('C1'),
          status: 'done',
          items: [{ message_id: 9, date: new Date().toISOString(), text: 'Login code: 48213. Do not give it to anyone', code: '48213' }],
        }),
    })
    renderApp(<TelegramAccessCard accountId={7} />)
    await userEvent.click(screen.getByRole('button', { name: 'Get code' }))
    expect((await screen.findByTestId('tg-code')).textContent).toBe('48213')
    expect(screen.getByText(/Refreshing every 5 s/)).toBeTruthy()
    expect(calls[0].url).toContain('/api/v1/accounts/7/telegram/codes')
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
  })

  it('lists sessions and ends a foreign one after a confirmation', async () => {
    let listed = 0
    const calls = mockApi({
      'POST /api/v1/admin/accounts/7/telegram/sessions': () => json(202, { ...pending(`S${++listed}`) }),
      'GET /api/v1/accounts/telegram/sessions/S1': () =>
        json(200, { ...pending('S1'), status: 'done', items: [session('1', { current: true, ip: null, app: 'Telegram Desktop 6.9' }), session('-42')] }),
      'GET /api/v1/accounts/telegram/sessions/S2': () =>
        json(200, { ...pending('S2'), status: 'done', items: [session('1', { current: true, ip: null, app: 'Telegram Desktop 6.9' })] }),
      'POST /api/v1/admin/accounts/7/telegram/sessions/reset': () => json(202, { id: 'R1', status: 'pending', error_code: null, error_text: null }),
      'GET /api/v1/accounts/telegram/session-resets/R1': () => json(200, { id: 'R1', status: 'done', error_code: null, error_text: null }),
    })
    renderApp(<TelegramAccessCard accountId={7} scope="owner" />)
    await userEvent.click(screen.getByRole('button', { name: 'Show sessions' }))
    expect(await screen.findByText('This service')).toBeTruthy()
    expect(screen.getByText(/Berlin, Germany · 203\.0\.113\.7/)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'End' })).toHaveLength(1) // not for our own session
    await userEvent.click(screen.getByRole('button', { name: 'End' }))
    await userEvent.click(screen.getByRole('button', { name: 'Yes, end it' }))
    expect(await screen.findByText('The session has been ended.')).toBeTruthy()
    const reset = calls.find((c) => c.url.endsWith('/sessions/reset'))!
    expect(await reset.json()).toEqual({ hash: '-42' })
    await waitFor(() => expect(screen.queryByText('Telegram Android 11.2')).toBeNull()) // the list was read again
  })

  it('explains why Telegram refused', async () => {
    mockApi({
      'POST /api/v1/accounts/7/telegram/sessions': () => json(202, pending('S1')),
      'GET /api/v1/accounts/telegram/sessions/S1': () =>
        json(200, { ...pending('S1'), status: 'failed', error_code: 'SESSION_TOO_FRESH', error_text: 'too fresh' }),
    })
    renderApp(<TelegramAccessCard accountId={7} />)
    await userEvent.click(screen.getByRole('button', { name: 'Show sessions' }))
    expect(await screen.findByText(/less than 24 hours old/)).toBeTruthy()
  })
})

describe('Premium term', () => {
  it('sets the end of Premium in months', async () => {
    const calls = mockApi({
      'PUT /api/v1/accounts/7/premium': () => json(200, account({ id: 7, is_premium: true, premium_until: '2026-12-08T10:00:00Z' })),
    })
    renderApp(<PremiumTerm account={account({ id: 7, is_premium: true, premium_since: '2026-11-08T10:00:00Z' }) as never} />)
    expect(screen.getByText('Active, end date unknown')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Set the term…'), '3')
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await calls[0].json()).toEqual({ months: 3 })
  })

  it('says No without Premium', () => {
    renderApp(<PremiumTerm account={account({ id: 7, is_premium: false }) as never} />)
    expect(screen.getByText('No')).toBeTruthy()
  })
})
