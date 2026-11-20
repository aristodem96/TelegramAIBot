import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { JoiningPage } from './JoiningPage'
import { chatFilter, estimateSeconds, splitLinks, taskProgress } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const task = (over: Record<string, unknown> = {}) => ({
  id: 7,
  status: 'active',
  links: ['@news_channel', 't.me/addlist/abc12345'],
  interval_seconds: 120,
  chat_filter_count: null,
  created_at: '2026-11-07T10:00:00Z',
  finished_at: null,
  accounts_count: 2,
  total: 4,
  pending: 2,
  joined: 1,
  already: 0,
  requested: 0,
  failed: 1,
  skipped: 0,
  ...over,
})

const previewItem = (over: Record<string, unknown> = {}) => ({
  raw: '@news_channel',
  link: '@news_channel',
  kind: 'username',
  status: 'ok',
  title: 'News',
  members_count: 1500,
  already: false,
  request_needed: false,
  chats: [],
  error_code: null,
  error_text: null,
  ...over,
})

const base = (extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/accounts': () => page([account({ id: 1 }), account({ id: 2, first_name: 'Bob', username: 'bob' })]),
  'GET /api/v1/joining/tasks': () => page([]),
  ...extra,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('join helpers', () => {
  it('splits links by any separator and drops repeats', () => {
    expect(splitLinks('@a_group\n t.me/b_group, @a_group;  t.me/+hash ')).toEqual(['@a_group', 't.me/b_group', 't.me/+hash'])
    expect(splitLinks('  \n ')).toEqual([])
  })
  it('measures progress and time', () => {
    expect(taskProgress({ total: 4, pending: 1 })).toBe(75)
    expect(taskProgress({ total: 0, pending: 0 })).toBe(100)
    expect(estimateSeconds(3, 120)).toBe(240)
    expect(estimateSeconds(0, 120)).toBe(0)
  })
  it('sends a chat filter only when something is switched off', () => {
    const items = [
      previewItem({
        kind: 'chatlist',
        chats: [
          { tg_chat_id: -1, title: 'A', is_member: false },
          { tg_chat_id: -2, title: 'B', is_member: false },
        ],
      }),
    ] as never
    expect(chatFilter(items, new Set())).toBeNull()
    expect(chatFilter(items, new Set([-2]))).toEqual([-1])
    expect(chatFilter(items, new Set([99]))).toBeNull()
  })
})

describe('joining page', () => {
  it('checks the links and shows what is behind them, with the reason for failures', async () => {
    let polls = 0
    const calls = mockApi(
      base({
        'POST /api/v1/joining/previews': () =>
          json(201, {
            id: 'P1',
            account_id: 1,
            finished: false,
            items: [previewItem({ status: 'pending', title: null, members_count: null })],
          }),
        'GET /api/v1/joining/previews/P1': () => {
          polls += 1
          return json(200, {
            id: 'P1',
            account_id: 1,
            finished: true,
            items: [
              previewItem({ request_needed: true }),
              previewItem({
                raw: '@gone_group',
                link: '@gone_group',
                status: 'failed',
                title: null,
                members_count: null,
                error_code: 'NOT_FOUND',
                error_text: 'No chat with this username',
              }),
            ],
          })
        },
      }),
    )
    renderApp(<JoiningPage />)
    await userEvent.type(screen.getByLabelText('Links'), '@news_channel @gone_group')
    expect(screen.getByText('Links found: 2')).toBeTruthy()
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice$/))
    await userEvent.click(screen.getByRole('button', { name: 'Check links' }))

    expect(await screen.findByText('News')).toBeTruthy()
    expect(screen.getByText('admin approval needed')).toBeTruthy()
    expect(screen.getByText('No chat with this name.')).toBeTruthy()
    expect(polls).toBeGreaterThan(0)
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ account_id: 1, links: ['@news_channel', '@gone_group'] })
  })

  it('starts a task with the chosen accounts, the interval and the folder chats left on', async () => {
    const calls = mockApi(
      base({
        'POST /api/v1/joining/previews': () =>
          json(201, {
            id: 'P2',
            account_id: 1,
            finished: true,
            items: [
              previewItem({
                raw: 't.me/addlist/abc12345',
                link: 'https://t.me/addlist/abc12345',
                kind: 'chatlist',
                title: 'Crypto folder',
                chats: [
                  { tg_chat_id: -1001, title: 'Chat One', is_member: false },
                  { tg_chat_id: -1002, title: 'Chat Two', is_member: false },
                  { tg_chat_id: -1003, title: 'Chat Three', is_member: true },
                ],
              }),
            ],
          }),
        'GET /api/v1/joining/previews/P2': () =>
          json(200, {
            id: 'P2',
            account_id: 1,
            finished: true,
            items: [
              previewItem({
                raw: 't.me/addlist/abc12345',
                link: 'https://t.me/addlist/abc12345',
                kind: 'chatlist',
                title: 'Crypto folder',
                chats: [
                  { tg_chat_id: -1001, title: 'Chat One', is_member: false },
                  { tg_chat_id: -1002, title: 'Chat Two', is_member: false },
                  { tg_chat_id: -1003, title: 'Chat Three', is_member: true },
                ],
              }),
            ],
          }),
        'POST /api/v1/joining/tasks': () => json(201, task({ id: 9 })),
      }),
    )
    renderApp(<JoiningPage />)
    await userEvent.type(screen.getByLabelText('Links'), 't.me/addlist/abc12345')
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice$/))
    await userEvent.click(screen.getByLabelText(/(^|· )Bob$/))
    await userEvent.type(screen.getByLabelText('Pause between joins of one account, s'), '90')
    await userEvent.click(screen.getByRole('button', { name: 'Check links' }))
    await screen.findByText('Crypto folder')
    expect((screen.getByLabelText(/Chat Three/) as HTMLInputElement).disabled).toBe(true)
    await userEvent.click(screen.getByLabelText('Chat Two'))
    await userEvent.click(screen.getByRole('button', { name: 'Start joining' }))

    expect(await screen.findByText('Task #9 started.')).toBeTruthy()
    const post = calls.filter((c) => c.method === 'POST').find((c) => new URL(c.url).pathname.endsWith('/tasks'))!
    expect(await post.json()).toEqual({
      account_ids: [1, 2],
      links: ['t.me/addlist/abc12345'],
      chat_filter: [-1001],
      interval_seconds: 90,
    })
  })

  it('shows why a task was refused', async () => {
    mockApi(base({ 'POST /api/v1/joining/tasks': () => failure(400, 'JOIN_TASK_ERROR') }))
    renderApp(<JoiningPage />)
    await userEvent.type(screen.getByLabelText('Links'), 'nope!')
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice$/))
    await userEvent.click(screen.getByRole('button', { name: 'Start joining' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Could not create the task')
  })

  it('does not offer to start without links or accounts', async () => {
    mockApi(base())
    renderApp(<JoiningPage />)
    await screen.findByLabelText(/(^|· )Alice$/)
    expect((screen.getByRole('button', { name: 'Start joining' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Check links' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows task progress, per-item results with translated errors, and cancels', async () => {
    let cancelled = false
    const calls = mockApi(
      base({
        'GET /api/v1/joining/tasks': () => page([task(cancelled ? { status: 'cancelled', pending: 0, skipped: 2 } : {})]),
        'GET /api/v1/joining/tasks/7/items': () =>
          page([
            {
              id: 1, account_id: 1, account_name: 'Alice', link: '@news_channel', kind: 'username', status: 'joined',
              scheduled_at: '2026-11-07T10:00:00Z', done_at: '2026-11-07T10:00:05Z', title: 'News', joined_count: 1,
              error_code: null, error_text: null, chats: [],
            },
            {
              id: 2, account_id: 2, account_name: 'Bob', link: '@news_channel', kind: 'username', status: 'failed',
              scheduled_at: '2026-11-07T10:00:00Z', done_at: '2026-11-07T10:00:09Z', title: null, joined_count: 0,
              error_code: 'CHANNELS_TOO_MUCH', error_text: 'too many', chats: [],
            },
          ]),
        'POST /api/v1/joining/tasks/7/cancel': () => {
          cancelled = true
          return json(200, task({ status: 'cancelled', pending: 0, skipped: 2 }))
        },
      }),
    )
    renderApp(<JoiningPage />)
    expect(await screen.findByText('Task #7')).toBeTruthy()
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50')
    // the newest active task is open: its items are visible
    expect(await screen.findByText('The account is in too many chats. Leave unused ones or use Premium.')).toBeTruthy()
    expect(screen.getAllByText(/(^|· )Bob$/).length).toBeGreaterThan(1) // the account list and the failed item
    expect(screen.getAllByText('Joined').length).toBeGreaterThan(0)

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/tasks/7/cancel'))).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull())
    expect(within(document.body).getAllByText('Cancelled').length).toBeGreaterThan(0)
  })

  it('explains an empty list of tasks', async () => {
    mockApi(base())
    renderApp(<JoiningPage />)
    expect(await screen.findByText('No join tasks yet.')).toBeTruthy()
  })
})
