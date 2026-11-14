import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { ChatsPage } from './ChatsPage'
import { poolView, suggestLeave, writeView } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const member = (over: Record<string, unknown> = {}) => ({
  account_id: 1,
  account_name: 'Alice',
  is_member: true,
  is_admin: false,
  can_write: true,
  is_excluded: false,
  excluded_reason: null,
  consecutive_errors: 0,
  write_forbidden_errors: 0,
  is_problem: false,
  last_success_at: null,
  folders: [{ id: 5, title: 'Work' }],
  ...over,
})

/** One chat (one row) with the user's accounts in it. */
const chat = (over: Record<string, unknown> = {}, accounts: Record<string, unknown>[] = [{}]) => ({
  chat_id: 10,
  tg_chat_id: -1001,
  type: 'supergroup',
  title: 'Crypto Chat',
  username: 'cryptochat',
  members_count: 1200,
  slowmode_seconds: 0,
  has_comments: false,
  messages_24h: null,
  activity_checked_at: null,
  accounts: accounts.map(member),
  ...over,
})

const routes = (items: unknown[], extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/chats/grouped': () => page(items),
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
        chat({ chat_id: 11, title: 'Silent' }, [{ can_write: false, is_excluded: true, excluded_reason: 'muted', folders: [] }]),
      ]),
    )
    renderApp(<ChatsPage />)
    expect((await screen.findAllByText('Crypto Chat')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Work').length).toBeGreaterThan(0)
    const excluded = screen.getAllByRole('link', { name: /Alice/ }).find((a) => a.title.includes('muted'))!
    expect(excluded.title).toContain('Excluded') // the account's state and reason are in its chip
    expect(excluded.title).toContain('Cannot write')
  })

  it('shows one row per chat with every account in it', async () => {
    mockApi(routes([chat({}, [{}, { account_id: 2, account_name: 'Bob', is_problem: true, consecutive_errors: 4 }])]))
    renderApp(<ChatsPage />)
    const table = (await screen.findAllByRole('table'))[0]
    expect(within(table).getAllByText('Crypto Chat')).toHaveLength(1)
    expect(within(table).getByRole('link', { name: 'Alice' })).toBeTruthy()
    expect(within(table).getByRole('link', { name: 'Bob' }).title).toContain('errors in a row: 4')
  })

  it('shows activity by the thresholds and checks the chosen chats', async () => {
    const checked = new Date(Date.now() - 3600_000).toISOString()
    const calls = mockApi(
      routes(
        [
          chat({ messages_24h: 40, activity_checked_at: checked }),
          chat({ chat_id: 11, title: 'Quiet one', messages_24h: 3, activity_checked_at: checked }),
          chat({ chat_id: 12, title: 'Ghost town', messages_24h: 0, activity_checked_at: checked }),
          chat({ chat_id: 13, title: 'New one' }),
        ],
        {
          'POST /api/v1/chats/activity-check': () => json(201, { id: 'c1', total: 2, done: 0, failed: 0, missing: [], errors: {}, finished: false }),
          'GET /api/v1/chats/activity-check/c1': () => json(200, { id: 'c1', total: 2, done: 2, failed: 0, missing: [], errors: {}, finished: true }),
        },
      ),
    )
    renderApp(<ChatsPage />)
    const table = (await screen.findAllByRole('table'))[0]
    expect(within(table).getByText('Alive')).toBeTruthy()
    expect(within(table).getByText('Quiet')).toBeTruthy()
    expect(within(table).getByText('Dead')).toBeTruthy()
    expect(within(table).getByText('Not checked')).toBeTruthy()
    expect(within(table).getByText('messages in 24 h: 40')).toBeTruthy()

    await userEvent.selectOptions(screen.getByLabelText('Activity'), 'dead')
    const threshold = screen.getByLabelText('Alive from, messages a day')
    await userEvent.clear(threshold)
    await userEvent.type(threshold, '50')
    await waitFor(() => {
      const last = new URL(calls.filter((c) => c.url.includes('/grouped')).at(-1)!.url).searchParams
      expect(last.get('activity')).toBe('dead')
      expect(last.get('alive_from')).toBe('50')
    })

    await userEvent.click(within(table).getByLabelText('Crypto Chat'))
    await userEvent.click(within(table).getByLabelText('New one'))
    await userEvent.click(screen.getByRole('button', { name: 'Check activity' }))
    expect(await screen.findByText('Activity checked: 2 of 2')).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ chat_ids: [10, 13] })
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
      routes([chat({}, [{}, { account_id: 2, account_name: 'Bob' }]), chat({ chat_id: 11, title: 'Other' })], {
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
        { account_id: 2, chat_id: 10 }, // every account of the chosen chat
        { account_id: 1, chat_id: 11 },
      ],
    })
  })

  it('offers to leave a group the account cannot write to, and asks before leaving', async () => {
    const calls = mockApi(
      routes([chat({}, [{ is_problem: true, consecutive_errors: 3, write_forbidden_errors: 2, can_write: false }])], {
        'POST /api/v1/chats/actions': () => json(200, { done: [{ account_id: 1, chat_id: 10 }], skipped: [], jobs: [{ id: 10, job_id: 'lv1' }] }),
        'GET /api/v1/jobs': () => json(200, [{ job_id: 'lv1', state: 'running', result: null }]),
      }),
    )
    renderApp(<ChatsPage />)
    await screen.findAllByText('Crypto Chat')
    expect(screen.getAllByRole('link', { name: /Alice/ })[0].title).toContain('errors in a row: 3')
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByRole('button', { name: 'Leave the group' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing happens before the confirmation
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }))
    // The wait is visible: what is going on, why it is slow, and a spinner on the group that is being left.
    expect(await screen.findByRole('progressbar', { name: 'Leaving the groups…' })).toBeTruthy()
    expect(screen.getByText(/Leaving slowly, with pauses/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST' && c.url.includes('/chats/actions'))!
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
    mockApi({ ...routes([]), 'GET /api/v1/chats/grouped': () => failure(503, 'QUEUE_UNAVAILABLE') })
    renderApp(<ChatsPage />)
    expect((await screen.findByRole('alert')).textContent).toContain('Background jobs')
  })
})

const folder = (over: Record<string, unknown> = {}) => ({
  id: 7,
  account_id: 1,
  account_name: 'Alice',
  title: 'Crypto',
  emoticon: null,
  is_chatlist: true,
  chats_count: 2,
  members_count: 1,
  chats: [
    { chat_id: 10, title: 'Crypto Chat', type: 'supergroup', is_member: true },
    { chat_id: 11, title: 'Old Chat', type: 'group', is_member: false },
  ],
  synced_at: null,
  ...over,
})

describe('folders tab', () => {
  it('is a separate tab next to the groups', async () => {
    mockApi(routes([chat()]))
    renderApp(<ChatsPage />)
    expect(screen.getByRole('link', { name: 'Folders' }).getAttribute('href')).toBe('/chats/folders')
    expect(screen.getByRole('link', { name: 'Groups' }).getAttribute('href')).toBe('/chats')
    expect((await screen.findAllByText('Crypto Chat')).length).toBeGreaterThan(0) // the groups tab is the default
  })

  it('shows the folders of the accounts with their groups', async () => {
    mockApi(routes([], { 'GET /api/v1/chats/folders': () => json(200, [folder()]) }))
    renderApp(<ChatsPage />, '/chats/folders')
    expect(await screen.findByText('Crypto')).toBeTruthy()
    expect(screen.getByText('Shared')).toBeTruthy()
    expect(screen.getByText(/Groups in the folder: 2, the account is in 1/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Show groups' }))
    expect(screen.getByText('Old Chat')).toBeTruthy()
    expect(screen.getByText('Left')).toBeTruthy() // a group the account already left has no button
    expect(screen.getAllByRole('button', { name: /Leave the group/ })).toHaveLength(1)
  })

  it('leaves a folder with its groups after the confirmation, or only the folder', async () => {
    const calls = mockApi(
      routes([], {
        'GET /api/v1/chats/folders': () => json(200, [folder()]),
        'POST /api/v1/chats/folders/leave': () => json(200, { done: [7], skipped: [], jobs: [{ id: 10, job_id: 'lf1' }, { id: 7, job_id: 'lf2' }] }),
        'GET /api/v1/jobs': () => json(200, [{ job_id: 'lf1', state: 'done', result: 'left' }, { job_id: 'lf2', state: 'running', result: null }]),
      }),
    )
    renderApp(<ChatsPage />, '/chats/folders')
    await screen.findByText('Crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Leave the folder' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing happens before the confirmation
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/The account leaves 1 group/)).toBeTruthy()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Leave' }))
    expect(await screen.findByRole('progressbar', { name: 'Leaving the folders…' })).toBeTruthy() // 1 of 2 is done: shown
    expect(await screen.findByText('(1 of 2)')).toBeTruthy()
    expect(await calls.find((c) => c.method === 'POST')!.json()).toEqual({ folder_ids: [7], leave_chats: true })

    await userEvent.click(screen.getByRole('button', { name: 'Leave the folder' }))
    const second = await screen.findByRole('dialog')
    await userEvent.click(within(second).getByLabelText(/Only remove the folder/))
    await userEvent.click(within(second).getByRole('button', { name: 'Leave' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2))
    expect(await calls.filter((c) => c.method === 'POST')[1].json()).toEqual({ folder_ids: [7], leave_chats: false })
  })

  it('leaves one group of a folder', async () => {
    const calls = mockApi(
      routes([], {
        'GET /api/v1/chats/folders': () => json(200, [folder()]),
        'POST /api/v1/chats/actions': () => json(200, { done: [{ account_id: 1, chat_id: 10 }], skipped: [], jobs: [{ id: 10, job_id: 'lv2' }] }),
        'GET /api/v1/jobs': () => json(200, [{ job_id: 'lv2', state: 'running', result: null }]),
      }),
    )
    renderApp(<ChatsPage />, '/chats/folders')
    await screen.findByText('Crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Show groups' }))
    await userEvent.click(screen.getByRole('button', { name: /Leave the group: Crypto Chat/ }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }))
    expect(await screen.findByRole('progressbar', { name: 'Leaving the groups…' })).toBeTruthy()
    expect(await calls.find((c) => c.method === 'POST' && c.url.includes('/chats/actions'))!.json()).toEqual({
      action: 'leave',
      items: [{ account_id: 1, chat_id: 10 }],
    })
  })

  it('says so when there are no folders', async () => {
    mockApi(routes([]))
    renderApp(<ChatsPage />, '/chats/folders')
    expect(await screen.findByText('No folders yet')).toBeTruthy()
  })
})
