import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { UserPage } from './UserPage'
import { UsersPage } from './UsersPage'

const me = (role: string) => ({
  id: 1, email: 'boss@example.com', username: null, role, timezone: 'UTC', auto_leave_forbidden_chats: false,
  terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z',
}) // fmt: skip
const session = (role: string) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: me(role) }),
})

const plan = { code: 'start', name: 'Start', price_usdt: 15, period_days: 30, max_accounts: 3, max_chats_per_account: 50, max_publications_per_day: 300, max_ai_generations: 100, max_active_campaigns: 3, analytics: 'basic' } // fmt: skip

const row = (over: Record<string, unknown> = {}) => ({
  id: 5, email: 'anna@x.io', username: null, role: 'user', status: 'active', created_at: '2026-10-01T09:00:00Z',
  last_login_at: '2026-11-07T09:00:00Z', plan_code: 'start', plan_state: 'trial', active_until: '2026-11-10T09:00:00Z',
  accounts: 2, active_campaigns: 1, sent_7d: 30, failed_7d: 4, has_note: false, restricted: false, ...over,
}) // fmt: skip

const card = (over: Record<string, unknown> = {}) => ({
  ...row(), tg_user_id: null, timezone: 'Europe/Kyiv', blocked_reason: null, admin_note: null, limit_overrides: {}, restrictions: [],
  subscription: {
    plan, state: 'trial', started_at: '2026-11-07T09:00:00Z', active_until: '2026-11-10T09:00:00Z', grace_until: '2026-11-13T09:00:00Z',
    limits: [
      { kind: 'accounts', limit: 3, used: 2, over: false },
      { kind: 'chats_per_account', limit: 50, used: 10, over: false },
      { kind: 'publications_per_day', limit: 300, used: 20, over: false },
      { kind: 'ai_generations', limit: 100, used: 5, over: false },
      { kind: 'active_campaigns', limit: 3, used: 1, over: false },
    ],
  },
  counts: { accounts: 2, posts: 3, campaigns: 1, active_campaigns: 1, publications: 34, ai_requests: 5 },
  payments: [], audit: [], ...over,
}) // fmt: skip

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

const renderCard = (userId = 5) =>
  renderApp(
    <Routes>
      <Route path="/admin/users/:id" element={<UserPage />} />
    </Routes>,
    `/admin/users/${userId}`,
  )

describe('users list', () => {
  it('shows plan, activity and marks, and sends the filters', async () => {
    const calls = mockApi({
      'GET /api/v1/admin/users': () =>
        json(200, {
          items: [row(), row({ id: 6, email: 'bob@x.io', status: 'blocked', restricted: true, has_note: true, plan_state: 'expired', failed_7d: 0 })],
          total: 2, limit: 50, offset: 0,
        }),
    })
    renderApp(<UsersPage />)
    expect(await screen.findByRole('link', { name: 'anna@x.io' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'anna@x.io' }).getAttribute('href')).toBe('/admin/users/5')
    expect(screen.getAllByText('Blocked').some((el) => el.tagName === 'SPAN')).toBe(true)
    expect(screen.getByText('restricted')).toBeTruthy()
    expect(screen.getByText('has a note')).toBeTruthy()
    expect(screen.getByText('/ 4')).toBeTruthy() // failed sends

    await userEvent.selectOptions(screen.getByLabelText('Status'), 'blocked')
    await userEvent.selectOptions(screen.getByLabelText('Subscription'), 'expired')
    await userEvent.type(screen.getByLabelText('Search'), 'bob')
    await waitFor(() => {
      const url = new URL(calls[calls.length - 1].url)
      expect(url.searchParams.get('status')).toBe('blocked')
      expect(url.searchParams.get('plan_state')).toBe('expired')
      expect(url.searchParams.get('q')).toBe('bob')
    })
  })

  it('says when nobody matches', async () => {
    mockApi({ 'GET /api/v1/admin/users': () => json(200, { items: [], total: 0, limit: 50, offset: 0 }) })
    renderApp(<UsersPage />)
    expect(await screen.findByText('No users found.')).toBeTruthy()
  })
})

describe('user card', () => {
  it('blocks a user only with a reason', async () => {
    const calls = mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/5': () => json(200, card()),
      'POST /api/v1/admin/users/5/block': () => json(200, card({ status: 'blocked', blocked_reason: 'spam' })),
    })
    await bootstrapAuth()
    renderCard()
    expect(await screen.findByText('anna@x.io')).toBeTruthy()
    expect(screen.getByText('Europe/Kyiv')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Block' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Block' }) as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'spam')
    await userEvent.click(confirm)
    expect(await screen.findByText('Blocked. Reason: spam')).toBeTruthy()
    const call = calls.find((c) => c.url.endsWith('/block'))
    expect(await call?.json()).toEqual({ reason: 'spam' })
    expect(screen.getByRole('button', { name: 'Unblock' })).toBeTruthy()
  })

  it('saves own limits, "unlimited" and forbidden features', async () => {
    const calls = mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/5': () => json(200, card()),
      'PUT /api/v1/admin/users/5/restrictions': () => json(200, card({ limit_overrides: { accounts: 10, active_campaigns: null }, restrictions: ['ai'] })),
    })
    await bootstrapAuth()
    renderCard()
    await screen.findByText('Limits and restrictions')
    await userEvent.type(screen.getByLabelText('Own limit: Accounts'), '10')
    await userEvent.click(screen.getByLabelText('Unlimited: Active campaigns'))
    await userEvent.click(screen.getByLabelText('AI (generation, editing, personas)'))
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[0])
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.json()).toEqual({ limit_overrides: { accounts: 10, active_campaigns: null }, restrictions: ['ai'] })
  })

  it('gives a plan by hand', async () => {
    const calls = mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/5': () => json(200, card()),
      'POST /api/v1/admin/users/5/subscription': () => json(200, card()),
    })
    await bootstrapAuth()
    renderCard()
    await screen.findByText('Start plan')
    await userEvent.selectOptions(screen.getByLabelText('Plan'), 'business')
    const days = screen.getByLabelText('Days')
    await userEvent.clear(days)
    await userEvent.type(days, '90')
    await userEvent.click(screen.getByRole('button', { name: 'Give' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/subscription') && c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/subscription') && c.method === 'POST')
    expect(await post?.json()).toEqual({ plan_code: 'business', days: 90 })
  })

  it('shows the temporary password once after a reset', async () => {
    vi.stubGlobal('confirm', () => true)
    mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/5': () => json(200, card()),
      'POST /api/v1/admin/users/5/reset-password': () => json(200, { temporary_password: 'Xy-12345abcde' }),
    })
    await bootstrapAuth()
    renderCard()
    await screen.findByText('anna@x.io')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByText('Xy-12345abcde')).toBeTruthy()
  })

  it('keeps an admin away from other admins; only an owner changes roles', async () => {
    mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/7': () => json(200, card({ id: 7, email: 'other@x.io', role: 'admin' })),
    })
    await bootstrapAuth()
    const view = renderCard(7)
    expect(await screen.findByText('Only an owner changes admins and owners.')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Block' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByLabelText('Role')).toBeNull()
    view.unmount()

    authStore.reset()
    const calls = mockApi({
      ...session('owner'),
      'GET /api/v1/admin/users/7': () => json(200, card({ id: 7, email: 'other@x.io', role: 'admin' })),
      'PUT /api/v1/admin/users/7/role': () => json(200, card({ id: 7, role: 'user' })),
    })
    await bootstrapAuth()
    renderCard(7)
    expect((await screen.findByRole('button', { name: 'Block' }) as HTMLButtonElement).disabled).toBe(false)
    await userEvent.selectOptions(screen.getByLabelText('Role'), 'user')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[0])
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(await calls.find((c) => c.method === 'PUT')?.json()).toEqual({ role: 'user' })
  })

  it('explains an error from the server', async () => {
    mockApi({
      ...session('admin'),
      'GET /api/v1/admin/users/5': () => json(200, card({ status: 'blocked', blocked_reason: 'x' })),
      'POST /api/v1/admin/users/5/unblock': () => failure(403, 'CANNOT_MANAGE_ADMIN'),
    })
    await bootstrapAuth()
    renderCard()
    await userEvent.click(await screen.findByRole('button', { name: 'Unblock' }))
    expect(await screen.findByText('Only an owner can change admins and owners.')).toBeTruthy()
  })
})
