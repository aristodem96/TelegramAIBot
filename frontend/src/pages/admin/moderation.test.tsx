import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { AccountsPage } from './AccountsPage'
import { AdminAccountPage } from './AdminAccountPage'
import { CampaignsPage } from './CampaignsPage'
import { PostsPage } from './PostsPage'
import { PublicationsPage } from './PublicationsPage'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const accountRow = (over: Record<string, unknown> = {}) => ({
  id: 5, user_id: 3, owner_email: 'anna@x.io', name: 'Annie', tg_user_id: 100, phone: '+380501112233', username: 'annie', is_premium: true,
  status: 'active', paused_until: null, last_error: null, spam_status: null, has_proxy: true, chats: 4, failed_24h: 2,
  last_activity_at: '2026-11-08T09:00:00Z', created_at: '2026-10-01T09:00:00Z', ...over,
}) // fmt: skip

const accountCard = (over: Record<string, unknown> = {}) => ({
  ...accountRow(), has_own_api: false, spam_until: null, spam_checked_at: null, last_connected_at: null, active_campaigns: 1, sent_7d: 9, failed_7d: 2,
  chat_list: [{ chat_id: 11, title: 'Crypto chat', username: 'crypto', type: 'supergroup', is_member: true, is_admin: false, is_excluded: false, excluded_reason: null, consecutive_errors: 3, last_success_at: null, last_error_at: null }],
  events: [], audit: [], ...over,
}) // fmt: skip

const postRow = (over: Record<string, unknown> = {}) => ({
  id: 7, user_id: 3, owner_email: 'anna@x.io', title: 'Promo', text_preview: 'Buy now', text_length: 7, media_count: 0, source: 'ai',
  review_status: null, campaign_id: null, is_blocked: false, blocked_reason: null, created_at: '2026-11-08T09:00:00Z', ...over,
}) // fmt: skip

const me = (role: string) => ({ id: 1, email: 'boss@example.com', username: null, role, timezone: 'UTC', auto_leave_forbidden_chats: false, terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z' }) // fmt: skip
const session = (role: string) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: me(role) }),
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('moderation: accounts', () => {
  it('lists every account with owner, groups and errors, and filters by status', async () => {
    const calls = mockApi({ 'GET /api/v1/admin/accounts': () => page([accountRow()]) })
    renderApp(<AccountsPage />)
    expect(await screen.findByText('Annie')).toBeTruthy()
    expect(screen.getByText('anna@x.io')).toBeTruthy()
    expect(screen.getByText('4')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'dead')
    await waitFor(() => expect(calls.some((c) => c.url.includes('status=dead'))).toBe(true))
  })

  it('pauses an account with a reason and shows the result', async () => {
    let card = accountCard()
    const calls = mockApi({
      'GET /api/v1/admin/accounts/5': () => json(200, card),
      'POST /api/v1/admin/accounts/5/pause': async (r) => {
        const body = await r.json()
        card = accountCard({ status: 'paused', last_error: 'ADMIN_PAUSE', paused_until: '2026-11-09T09:00:00Z', audit: [{ id: 1, created_at: '2026-11-08T10:00:00Z', actor_id: 2, actor_email: 'admin@x.io', action: 'admin.account.pause', target_type: 'tg_account', target_id: 5, data: { reason: body.reason }, ip: null }] })
        return json(200, card)
      },
    })
    renderApp(
      <Routes>
        <Route path="/admin/moderation/accounts/:id" element={<AdminAccountPage />} />
      </Routes>,
      '/admin/moderation/accounts/5',
    )
    expect(await screen.findByText('Crypto chat')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Pause' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Pause' })
    expect((confirm as HTMLButtonElement).disabled).toBe(true) // a reason is required
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'checking the account')
    await userEvent.clear(within(dialog).getByLabelText('Hours (1–720)'))
    await userEvent.type(within(dialog).getByLabelText('Hours (1–720)'), '6')
    await userEvent.click(confirm)
    expect(await screen.findByRole('button', { name: 'End pause' })).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')
    expect(await post?.json()).toEqual({ reason: 'checking the account', hours: 6 })
    expect(screen.getByText('checking the account')).toBeTruthy()
  })

  it('excludes a group from the pool', async () => {
    const calls = mockApi({
      'GET /api/v1/admin/accounts/5': () => json(200, accountCard()),
      'POST /api/v1/admin/accounts/5/exclude-chat': () => json(200, accountCard()),
    })
    renderApp(
      <Routes>
        <Route path="/admin/moderation/accounts/:id" element={<AdminAccountPage />} />
      </Routes>,
      '/admin/moderation/accounts/5',
    )
    await screen.findByText('Crypto chat')
    await userEvent.click(screen.getByRole('button', { name: 'Exclude from pool' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'spam in the group')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Exclude from pool' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(await calls.find((c) => c.method === 'POST')?.json()).toEqual({ reason: 'spam in the group', chat_id: 11 })
  })
})

describe('moderation: content', () => {
  it('opens a post and blocks it with a reason', async () => {
    let blocked = false
    const card = () => ({
      ...postRow({ is_blocked: blocked, blocked_reason: blocked ? 'Forbidden advertising' : null }), text: 'Buy now at my shop', media: [], has_premium_content: false, blocked_at: null,
      campaigns: [{ id: 2, name: 'Spring', status: 'active' }], publications: 3, audit: [],
    }) // fmt: skip
    const calls = mockApi({
      'GET /api/v1/admin/content/posts': () => page([postRow()]),
      'GET /api/v1/admin/content/posts/7': () => json(200, card()),
      'POST /api/v1/admin/content/posts/7/block': () => {
        blocked = true
        return json(200, card())
      },
    })
    renderApp(<PostsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Promo' }))
    expect(await screen.findByText('Buy now at my shop')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Block post' }))
    const dialogs = await screen.findAllByRole('dialog')
    const reasonDialog = dialogs[dialogs.length - 1]
    await userEvent.type(within(reasonDialog).getByLabelText('Reason'), 'Forbidden advertising')
    await userEvent.click(within(reasonDialog).getByRole('button', { name: 'Block post' }))
    expect(await screen.findByText('Reason for blocking: Forbidden advertising')).toBeTruthy()
    expect(await calls.find((c) => c.method === 'POST')?.json()).toEqual({ reason: 'Forbidden advertising' })
    expect(screen.getByRole('button', { name: 'Unblock' })).toBeTruthy()
  })

  it('stops a running campaign', async () => {
    const row = { id: 2, user_id: 3, owner_email: 'anna@x.io', name: 'Spring', status: 'active', target_mode: 'groups', schedule_type: 'interval', ai_mode: 'off', next_run_at: null, last_run_at: null, targets: 1, accounts: 1, posts: 1, sent_7d: 5, failed_7d: 1, created_at: '2026-11-01T09:00:00Z' }
    const detail = { ...row, sender_mode: 'any', interval_seconds: 3600, cron: null, run_at: null, starts_at: null, ends_at: null, timezone: 'UTC', last_run_result: null,
      targets_list: [{ chat_id: 11, title: 'Crypto chat', username: null, type: 'supergroup', enabled: true, account_name: null }],
      accounts_list: [{ account_id: 5, name: 'Annie', status: 'active' }],
      posts_list: [{ post_id: 7, title: 'Promo', text_preview: 'Buy now', is_blocked: false }], audit: [] } // fmt: skip
    const calls = mockApi({
      'GET /api/v1/admin/content/campaigns': () => page([row]),
      'GET /api/v1/admin/content/campaigns/2': () => json(200, detail),
      'POST /api/v1/admin/content/campaigns/2/stop': () => json(200, { skipped: 4 }),
    })
    renderApp(<CampaignsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Spring' }))
    expect(await screen.findByText('Crypto chat')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Stop campaign' }))
    const dialogs = await screen.findAllByRole('dialog')
    const reasonDialog = dialogs[dialogs.length - 1]
    await userEvent.type(within(reasonDialog).getByLabelText('Reason'), 'mass mailing')
    await userEvent.click(within(reasonDialog).getByRole('button', { name: 'Stop campaign' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(await calls.find((c) => c.method === 'POST')?.json()).toEqual({ reason: 'mass mailing' })
  })

  it('shows the text of the sends and the error code', async () => {
    mockApi({
      'GET /api/v1/admin/content/publications': () =>
        page([{ id: 1, user_id: 3, owner_email: 'anna@x.io', status: 'failed', scheduled_at: '2026-11-08T09:00:00Z', sent_at: null, error_code: 'PEER_FLOOD', error_text: 'Too many reports', campaign_id: 2, campaign_name: 'Spring', account_id: 5, account_name: 'Annie', chat_id: 11, chat_title: 'Crypto chat', post_id: 7, text: 'Buy now at my shop', is_comment: false, message_url: null }]),
    })
    renderApp(<PublicationsPage />, '/admin/moderation/publications?campaign=2')
    expect(await screen.findByText('Buy now at my shop')).toBeTruthy()
    expect(screen.getByText('PEER_FLOOD')).toBeTruthy()
    expect(screen.getByText('Sends of campaign #2.')).toBeTruthy()
  })

  it('shows the server error when an action is refused', async () => {
    mockApi({
      'GET /api/v1/admin/accounts/5': () => json(200, accountCard({ status: 'paused', last_error: 'ADMIN_PAUSE' })),
      'POST /api/v1/admin/accounts/5/resume': () => failure(409, 'NOT_PAUSED_BY_ADMIN'),
    })
    renderApp(
      <Routes>
        <Route path="/admin/moderation/accounts/:id" element={<AdminAccountPage />} />
      </Routes>,
      '/admin/moderation/accounts/5',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'End pause' }))
    expect(await screen.findByText('This is not a pause by the administration.')).toBeTruthy()
  })
})

describe('moderation: session export (owner)', () => {
  const routes = (role: string, extra: Record<string, () => Response | Promise<Response>> = {}) => ({
    ...session(role),
    'GET /api/v1/admin/accounts/5': () => json(200, accountCard()),
    ...extra,
  })
  const open = () =>
    renderApp(
      <Routes>
        <Route path="/admin/moderation/accounts/:id" element={<AdminAccountPage />} />
      </Routes>,
      '/admin/moderation/accounts/5',
    )

  it('is not offered to an admin', async () => {
    mockApi(routes('admin'))
    await bootstrapAuth()
    open()
    await screen.findByText('Crypto chat')
    expect(screen.queryByRole('button', { name: 'Export session' })).toBeNull()
  })

  it('needs a reason, then shows the session once', async () => {
    const calls = mockApi(
      routes('owner', {
        'POST /api/v1/admin/accounts/5/export-session': () =>
          json(200, { format: 'string', filename: 'account-5.txt', content: 'SECRET-SESSION', api_id: 123, api_hash: 'abc' }),
      }),
    )
    await bootstrapAuth()
    open()
    await userEvent.click(await screen.findByRole('button', { name: 'Export session' }))
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Export session' }) as HTMLButtonElement
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'too short')
    expect(confirm.disabled).toBe(true)
    await userEvent.type(within(dialog).getByLabelText('Reason'), ' to be valid')
    await userEvent.click(confirm)
    expect(await screen.findByDisplayValue('SECRET-SESSION')).toBeTruthy()
    expect(screen.getByText(/api_id: 123/)).toBeTruthy()
    expect(await calls.find((c) => c.url.endsWith('/export-session'))?.json()).toEqual({ reason: 'too short to be valid', format: 'string' })
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByDisplayValue('SECRET-SESSION')).toBeNull()
  })
})
