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
const settings = (over: Record<string, unknown> = {}) => ({
  announcement: { enabled: false, level: 'info', text: empty },
  maintenance: { enabled: false, text: empty },
  ...over,
})
const plan = (over: Record<string, unknown> = {}) => ({
  code: 'pro', name: 'Pro', price_usdt: 39, period_days: 30, max_accounts: 15, max_chats_per_account: 200, max_publications_per_day: 2000,
  max_ai_generations: 1000, max_active_campaigns: 20, analytics: 'full', sort_order: 2, is_active: true, users: 4, ...over,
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
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' }).at(-1) as HTMLElement)
    expect(await screen.findByText('Plan saved.')).toBeTruthy()
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.json()).toEqual({
      name: 'Pro', price_usdt: 45, period_days: 30, analytics: 'full', is_active: true, max_accounts: 15,
      max_chats_per_account: 200, max_publications_per_day: 2000, max_ai_generations: 1000, max_active_campaigns: null,
    }) // fmt: skip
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
