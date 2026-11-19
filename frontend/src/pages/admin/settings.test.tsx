import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import { ServiceBanner } from '@/components/ServiceBanner'
import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { SettingsPage } from './SettingsPage'

const me = (role: string) => ({
  id: 1, email: 'boss@example.com', username: null, role, timezone: 'UTC', auto_leave_forbidden_chats: false,
  terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z',
}) // fmt: skip
const session = (role: string) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: me(role) }),
})

const empty = { uk: '', en: '', ru: '' }
const defaults = {
  tg_max_messages_per_hour: 30, tg_max_messages_per_day: 200, tg_max_comments_per_hour: 20, tg_max_comments_per_day: 120,
  interaction_max_messages_per_hour: 8, interaction_max_messages_per_day: 30, interaction_max_new_dialogs_per_day: 5,
  interaction_max_active_dialogs: 3, interaction_max_messages_per_group_day: 1500, auto_reply_max_per_hour: 20,
  auto_reply_max_per_day: 100,
} // fmt: skip
const settings = (over: Record<string, unknown> = {}) => ({
  announcement: { enabled: false, level: 'info', text: empty },
  maintenance: { enabled: false, text: empty },
  limits: { values: { ...defaults, interaction_max_new_dialogs_per_day: 8 }, defaults, overridden: ['interaction_max_new_dialogs_per_day'] },
  ...over,
})
const plan = (over: Record<string, unknown> = {}) => ({
  code: 'pro', name: 'Pro', price_usdt: 39, period_days: 30, max_accounts: 15, max_chats_per_account: 200, max_publications_per_day: 2000,
  max_ai_generations: 1000, max_active_campaigns: 20, max_searches_per_day: 20, max_search_results: 100, max_direct_per_day: 150, analytics: 'full', sort_order: 2, is_active: true, users: 4, ...over,
}) // fmt: skip

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('admin settings', () => {
  it('lets the owner change a plan: price, a limit, and "unlimited"', async () => {
    const calls = mockApi({
      ...session('owner'),
      'GET /api/v1/admin/settings': () => json(200, settings()),
      'GET /api/v1/admin/plans': () => json(200, [plan()]),
      'PUT /api/v1/admin/plans/pro': () => json(200, [plan({ price_usdt: 45, max_active_campaigns: null })]),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    expect(await screen.findByText('Users: 4')).toBeTruthy()
    const price = screen.getByLabelText('Price, USDT')
    await userEvent.clear(price)
    await userEvent.type(price, '45')
    await userEvent.clear(screen.getByLabelText('Active campaigns'))
    await userEvent.type(screen.getByLabelText('Card price, UAH (fee included)'), '1899')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' }).at(-1) as HTMLElement)
    expect(await screen.findByText('Plan saved.')).toBeTruthy()
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.json()).toEqual({
      name: 'Pro', price_usdt: 45, price_uah: 1899, price_rub: null, period_days: 30, analytics: 'full', is_active: true, max_accounts: 15,
      max_chats_per_account: 200, max_publications_per_day: 2000, max_ai_generations: 1000, max_active_campaigns: null,
      max_searches_per_day: 20, max_search_results: 100, max_direct_per_day: 150, terms: [],
    }) // fmt: skip
  })

  it('lets the owner set account limits; an empty field goes back to the default', async () => {
    const calls = mockApi({
      ...session('owner'),
      'GET /api/v1/admin/settings': () => json(200, settings()),
      'GET /api/v1/admin/plans': () => json(200, []),
      'PUT /api/v1/admin/settings/limits': () => json(200, settings()),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    const dialogs = (await screen.findByLabelText('New dialogs per account per day')) as HTMLInputElement
    expect(dialogs.value).toBe('8') // set by the owner
    const perDay = screen.getByLabelText('Lines per account per day') as HTMLInputElement
    expect(perDay.value).toBe('') // the server default, shown as the placeholder
    expect(perDay.placeholder).toBe('default: 30')
    await userEvent.type(perDay, '40')
    const sending = screen.getByLabelText('Group messages per account per hour') as HTMLInputElement
    expect(sending.placeholder).toBe('default: 30') // the sending limits are here too (ADR-040)
    await userEvent.type(sending, '60')
    await userEvent.clear(dialogs)
    await userEvent.type(screen.getByLabelText('Dialogs at once per account'), '0')
    expect((screen.getAllByRole('button', { name: 'Save' }).at(-1) as HTMLButtonElement).disabled).toBe(true) // 0 dialogs at once
    await userEvent.clear(screen.getByLabelText('Dialogs at once per account'))
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' }).at(-1) as HTMLElement)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(await calls.find((c) => c.method === 'PUT')!.json()).toMatchObject({
      interaction_max_messages_per_day: 40, interaction_max_new_dialogs_per_day: null, interaction_max_active_dialogs: null,
      tg_max_messages_per_hour: 60, tg_max_messages_per_day: null,
    })
  })

  it('turns maintenance on only after a confirmation, with a text', async () => {
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    const calls = mockApi({
      ...session('owner'),
      'GET /api/v1/admin/settings': () => json(200, settings()),
      'GET /api/v1/admin/plans': () => json(200, []),
      'PUT /api/v1/admin/settings/maintenance': () => json(200, settings({ maintenance: { enabled: true, text: { ...empty, en: 'Back soon' } } })),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    await userEvent.click(await screen.findByLabelText('Turn maintenance mode on'))
    await userEvent.type(screen.getAllByLabelText('Text (English)')[0], 'Back soon')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[0])
    expect(await screen.findByText('Saved.')).toBeTruthy()
    expect(confirm).toHaveBeenCalledTimes(1)
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.json()).toEqual({ enabled: true, text: { uk: '', en: 'Back soon', ru: '' } })
  })

  it('explains an announcement without text', async () => {
    mockApi({
      ...session('owner'),
      'GET /api/v1/admin/settings': () => json(200, settings()),
      'GET /api/v1/admin/plans': () => json(200, []),
      'PUT /api/v1/admin/settings/announcement': () => failure(422, 'ANNOUNCEMENT_EMPTY'),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    await userEvent.click(await screen.findByLabelText('Show the announcement'))
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[1])
    expect(await screen.findByText('Write the announcement text in at least one language.')).toBeTruthy()
  })

  it('is read-only for an admin', async () => {
    mockApi({
      ...session('admin'),
      'GET /api/v1/admin/settings': () => json(200, settings()),
      'GET /api/v1/admin/plans': () => json(200, [plan()]),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    expect(await screen.findByText('Only the owner can change the settings.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(((await screen.findByLabelText('Price, USDT')) as HTMLInputElement).disabled).toBe(true)
  })
})

describe('service banner', () => {
  it('shows nothing when nothing is on', async () => {
    mockApi({ 'GET /api/v1/service/status': () => json(200, { announcement: null, maintenance: null }) })
    renderApp(<ServiceBanner />)
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('shows the maintenance notice and the announcement in the interface language', async () => {
    mockApi({
      'GET /api/v1/service/status': () =>
        json(200, {
          maintenance: { enabled: true, text: { uk: 'Роботи', en: '', ru: '' } },
          announcement: { enabled: true, level: 'info', text: { uk: 'Нова ціна', en: 'New price', ru: '' } },
        }),
    })
    renderApp(<ServiceBanner />)
    expect(await screen.findByText('New price')).toBeTruthy() // the user's language
    expect(screen.getByText('Роботи')).toBeTruthy() // no English text: the filled one is used
  })

  it('has a default text when maintenance has none', async () => {
    mockApi({ 'GET /api/v1/service/status': () => json(200, { announcement: null, maintenance: { enabled: true, text: { uk: '', en: '', ru: '' } } }) })
    renderApp(<ServiceBanner />)
    expect(await screen.findByText('Maintenance: sending is paused for now.')).toBeTruthy()
  })
})
