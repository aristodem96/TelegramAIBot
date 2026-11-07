import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { ChatsPage } from './ChatsPage'
import { poolView, suggestLeave, writeView } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const chat = (over: Record<string, unknown> = {}) => ({
  account_id: 1,
  account_name: 'Alice',
  chat_id: 10,
  tg_chat_id: -1001,
  type: 'supergroup',
  title: 'Crypto Chat',
  username: 'cryptochat',
  members_count: 1200,
  slowmode_seconds: 0,
  has_comments: false,
  is_member: true,
  is_admin: false,
  can_write: true,
  rights: { send_text: true },
  is_excluded: false,
  excluded_reason: null,
  excluded_at: null,
  consecutive_errors: 0,
  write_forbidden_errors: 0,
  is_problem: false,
  last_success_at: null,
  last_error_at: null,
  folders: [{ id: 5, title: 'Work' }],
  ...over,
})

const routes = (items: unknown[], extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/chats': () => page(items),
  'GET /api/v1/chats/folders': () => json(200, []),
  'GET /api/v1/accounts': () => page([account()]),
  ...extra,
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('chat state views', () => {
  it('tells where a chat stands for sending', () => {
    expect(poolView({ is_member: false, is_excluded: true, is_problem: false }).key).toBe('left')
    expect(poolView({ is_member: true, is_excluded: true, is_problem: true }).key).toBe('excluded')
    expect(poolView({ is_member: true, is_excluded: false, is_problem: true }).variant).toBe('danger')
    expect(poolView({ is_member: true, is_excluded: false, is_problem: false }).key).toBe('active')
  })
  it('treats a channel as comments-only and flags unknown rights', () => {
    expect(writeView({ type: 'channel', can_write: null, has_comments: true }).key).toBe('comments')
    expect(writeView({ type: 'channel', can_write: null, has_comments: false }).key).toBe('no')
    expect(writeView({ type: 'group', can_write: null, has_comments: false }).key).toBe('unknown')
    expect(writeView({ type: 'group', can_write: false, has_comments: false }).variant).toBe('danger')
  })
  it('suggests leaving only members that failed to write', () => {
    expect(suggestLeave({ is_member: true, write_forbidden_errors: 2 })).toBe(true)
    expect(suggestLeave({ is_member: false, write_forbidden_errors: 2 })).toBe(false)
    expect(suggestLeave({ is_member: true, write_forbidden_errors: 0 })).toBe(false)
  })
})

describe('chats page', () => {
  it('lists chats with rights, folders and state', async () => {
    mockApi(
      routes([
        chat(),
        chat({ chat_id: 11, title: 'Silent', can_write: false, is_excluded: true, excluded_reason: 'muted', folders: [] }),
      ]),
    )
    renderApp(<ChatsPage />)
    expect((await screen.findAllByText('Crypto Chat')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Work').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Cannot write').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Excluded').length).toBeGreaterThan(0)
    expect(screen.getAllByText('muted').length).toBeGreaterThan(0)
  })

  it('explains an empty list', async () => {
    mockApi(routes([]))
    renderApp(<ChatsPage />)
    expect(await screen.findByText('No chats yet')).toBeTruthy()
  })

  it('sends filters to the API', async () => {
    const calls = mockApi(routes([chat()]))
    renderApp(<ChatsPage />)
    await screen.findAllByText('Crypto Chat')
    await userEvent.selectOptions(screen.getByLabelText('State'), 'problem')
    await userEvent.selectOptions(screen.getByLabelText('Rights'), 'no')
    await userEvent.type(screen.getByLabelText('Search by title or @username'), 'cry')
    await waitFor(() => {
      const last = new URL(calls[calls.length - 1].url).searchParams
      expect(last.get('state')).toBe('problem')
      expect(last.get('can_write')).toBe('false')
      expect(last.get('q')).toBe('cry')
    })
  })

  it('needs an account before a folder can be chosen, then filters by it', async () => {
    const calls = mockApi(
      routes([chat()], {
        'GET /api/v1/chats/folders': () =>
          json(200, [{ id: 5, account_id: 1, title: 'Work', emoticon: null, is_chatlist: false, chats_count: 2, synced_at: null }]),
      }),
    )
    renderApp(<ChatsPage />)
    await screen.findAllByText('Crypto Chat')
    expect((screen.getByLabelText('Folder') as HTMLSelectElement).disabled).toBe(true)
    await userEvent.selectOptions(screen.getByLabelText('Account'), '1')
    await userEvent.selectOptions(await screen.findByRole('option', { name: 'Work (2)' }).then(() => screen.getByLabelText('Folder')), '5')
    await waitFor(() => {
      const last = new URL(calls[calls.length - 1].url).searchParams
      expect(last.getAll('account_id')).toEqual(['1'])
      expect(last.get('folder_id')).toBe('5')
    })
  })

  it('excludes the selected chats and reports skipped ones', async () => {
    const calls = mockApi(
      routes([chat(), chat({ chat_id: 11, title: 'Other' })], {
        'POST /api/v1/chats/actions': () =>
          json(200, { done: [{ account_id: 1, chat_id: 10 }], skipped: [{ account_id: 1, chat_id: 11, code: 'NOT_MEMBER' }] }),
      }),
    )
    renderApp(<ChatsPage />)
    await screen.findAllByText('Crypto Chat')
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByLabelText('Select all on the page'))
    await userEvent.click(screen.getByRole('button', { name: 'Exclude from sending' }))
    const status = await screen.findByText(/Excluded: 1/)
    expect(status.textContent).toContain('Other: The account is no longer in this group.')
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({
      action: 'exclude',
      items: [
        { account_id: 1, chat_id: 10 },
        { account_id: 1, chat_id: 11 },
      ],
    })
  })

  it('offers to leave a group the account cannot write to, and asks before leaving', async () => {
    const calls = mockApi(
      routes([chat({ is_problem: true, consecutive_errors: 3, write_forbidden_errors: 2, can_write: false })], {
        'POST /api/v1/chats/actions': () => json(200, { done: [{ account_id: 1, chat_id: 10 }], skipped: [] }),
      }),
    )
    renderApp(<ChatsPage />)
    await screen.findAllByText('Crypto Chat')
    expect(screen.getAllByText(/errors in a row: 3/).length).toBeGreaterThan(0)
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByRole('button', { name: 'Leave the group' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing happens before the confirmation
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }))
    expect(await screen.findByText(/Leaving started: 1/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ action: 'leave', items: [{ account_id: 1, chat_id: 10 }] })
  })

  it('switches auto-leave on and keeps the user in sync', async () => {
    const user = {
      id: 1, email: 'a@x.io', username: null, role: 'user', timezone: 'UTC', auto_leave_forbidden_chats: false,
      terms_accepted_at: null, last_login_at: null, created_at: '2026-01-01T00:00:00Z',
    }
    mockApi(
      routes([chat()], {
        'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user }),
        'PATCH /api/v1/me': () => json(200, { ...user, auto_leave_forbidden_chats: true }),
      }),
    )
    await bootstrapAuth()
    renderApp(<ChatsPage />)
    const box = screen.getByLabelText(/Automatically leave groups/) as HTMLInputElement
    expect(box.checked).toBe(false)
    await userEvent.click(box)
    await waitFor(() => expect(authStore.getSnapshot().user?.auto_leave_forbidden_chats).toBe(true))
    expect((screen.getByLabelText(/Automatically leave groups/) as HTMLInputElement).checked).toBe(true)
  })

  it('shows a failed request', async () => {
    mockApi({ ...routes([]), 'GET /api/v1/chats': () => failure(503, 'QUEUE_UNAVAILABLE') })
    renderApp(<ChatsPage />)
    expect((await screen.findByRole('alert')).textContent).toContain('Background jobs')
  })
})
