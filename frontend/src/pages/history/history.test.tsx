import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { HistoryPage } from './HistoryPage'
import { errorLabel, explainError, periodStart, postName } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const row = (over: Record<string, unknown> = {}) => ({
  id: 1,
  status: 'sent',
  scheduled_at: '2026-11-07T10:00:00Z',
  sent_at: '2026-11-07T10:00:05Z',
  attempts: 1,
  error_code: null,
  error_text: null,
  campaign_id: 3,
  campaign_name: 'Spring',
  account_id: 1,
  account_name: 'Alice',
  chat_id: 10,
  chat_title: 'Crypto Chat',
  chat_type: 'supergroup',
  chat_username: 'cryptochat',
  post_id: 7,
  post_title: 'Promo',
  post_preview: 'Hello',
  is_comment: false,
  tg_message_id: 77,
  message_url: 'https://t.me/cryptochat/77',
  can_retry: false,
  ...over,
})

const summary = (over: Record<string, unknown> = {}) =>
  json(200, {
    by_status: [
      { status: 'pending', count: 0 },
      { status: 'sent', count: 5 },
      { status: 'failed', count: 2 },
      { status: 'skipped', count: 1 },
      { status: 'retry', count: 1 },
    ],
    errors: [{ code: 'CHAT_WRITE_FORBIDDEN', count: 2 }],
    ...over,
  })

const routes = (items: unknown[], extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/publications': () => page(items),
  'GET /api/v1/publications/summary': () => summary(),
  'GET /api/v1/campaigns': () => page([{ id: 3, name: 'Spring' }]),
  'GET /api/v1/accounts': () => page([account()]),
  ...extra,
})

const failed = (over: Record<string, unknown> = {}) =>
  row({
    id: 2,
    status: 'failed',
    sent_at: null,
    error_code: 'CHAT_WRITE_FORBIDDEN',
    error_text: 'raw',
    attempts: 3,
    tg_message_id: null,
    message_url: null,
    can_retry: true,
    ...over,
  })

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('history helpers', () => {
  it('explains known error codes and shows the raw text for unknown ones', () => {
    const t = i18n.t.bind(i18n)
    expect(explainError(t, 'CHAT_WRITE_FORBIDDEN', 'raw')).toContain('may not write')
    expect(explainError(t, 'TG_WEIRD', 'Something odd')).toBe('Telegram error (TG_WEIRD). Details: Something odd')
    expect(explainError(t, 'TG_WEIRD', null)).toBe('Telegram error (TG_WEIRD).')
    expect(errorLabel(t, 'FLOOD_WAIT')).toBe('Telegram limited the account for acting too often')
    expect(errorLabel(t, 'TG_WEIRD')).toBe('TG_WEIRD')
  })
  it('computes the start of a period', () => {
    const now = new Date('2026-11-07T12:00:00Z')
    expect(periodStart('all', now)).toBeUndefined()
    expect(periodStart('day', now)).toBe('2026-11-06T12:00:00.000Z')
    expect(periodStart('week', now)).toBe('2026-10-31T12:00:00.000Z')
  })
  it('names a post by title, else by the first line of its text', () => {
    expect(postName({ post_title: 'Promo', post_preview: 'x' })).toBe('Promo')
    expect(postName({ post_title: null, post_preview: 'First line\nsecond' })).toBe('First line')
  })
})

describe('history page', () => {
  it('lists sends with status counts and a link to the message', async () => {
    mockApi(routes([row(), failed()]))
    renderApp(<HistoryPage />)
    expect((await screen.findAllByText('Crypto Chat')).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: /^Sent · 5$/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^Failed · 2$/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^All · 9$/ })).toBeTruthy()
    const link = screen.getAllByRole('link', { name: 'Open the message' })[0] as HTMLAnchorElement
    expect(link.href).toBe('https://t.me/cryptochat/77')
    expect(link.rel).toContain('noopener')
  })

  it('explains why a send failed, in plain words', async () => {
    mockApi(routes([failed()]))
    renderApp(<HistoryPage />)
    expect((await screen.findAllByText(/may not write to this group/)).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Attempts: 3').length).toBeGreaterThan(0)
  })

  it('shows when a delayed send is retried', async () => {
    mockApi(routes([row({ id: 4, status: 'retry', sent_at: null, error_code: 'FLOOD_WAIT', scheduled_at: '2099-01-01T00:00:00Z' })]))
    renderApp(<HistoryPage />)
    expect((await screen.findAllByText(/Next attempt:/)).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Telegram limited the account/).length).toBeGreaterThan(0)
  })

  it('sends the filters to the API and reads the campaign from the link', async () => {
    const calls = mockApi(routes([row()]))
    renderApp(<HistoryPage />, '/history?campaign_id=3')
    await screen.findAllByText('Crypto Chat')
    await userEvent.click(screen.getByRole('button', { name: /^Failed · 2$/ }))
    await userEvent.selectOptions(screen.getByLabelText('Period'), 'week')
    await userEvent.type(screen.getByLabelText('Search by chat title or @username'), 'cry')
    await waitFor(() => {
      const last = new URL(calls.filter((c) => new URL(c.url).pathname === '/api/v1/publications').at(-1)!.url).searchParams
      expect(last.getAll('campaign_id')).toEqual(['3'])
      expect(last.getAll('status')).toEqual(['failed'])
      expect(last.get('q')).toBe('cry')
      expect(last.get('date_from')).toBeTruthy()
    })
    // The status chips count the other filters, not the chosen status.
    const summaryCall = calls.filter((c) => new URL(c.url).pathname.endsWith('/summary')).at(-1)!
    expect(new URL(summaryCall.url).searchParams.has('status')).toBe(false)
  })

  it('filters by a reason found in the data', async () => {
    const calls = mockApi(routes([failed()]))
    renderApp(<HistoryPage />)
    await screen.findAllByText('Crypto Chat')
    await userEvent.selectOptions(screen.getByLabelText('Reason'), 'CHAT_WRITE_FORBIDDEN')
    await waitFor(() => {
      const last = new URL(calls.filter((c) => new URL(c.url).pathname === '/api/v1/publications').at(-1)!.url).searchParams
      expect(last.get('error_code')).toBe('CHAT_WRITE_FORBIDDEN')
    })
  })

  it('explains an empty history and an empty filter result', async () => {
    mockApi(routes([]))
    renderApp(<HistoryPage />)
    expect(await screen.findByText('No publications yet')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Search by chat title or @username'), 'zzz')
    expect(await screen.findByText('Nothing matches these filters')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Reset filters' }))
    expect(await screen.findByText('No publications yet')).toBeTruthy()
  })

  it('offers retry only for failed / skipped sends and asks before retrying', async () => {
    const calls = mockApi(
      routes([row(), failed()], {
        'POST /api/v1/publications/retry': () => json(200, { done: [2], skipped: [] }),
      }),
    )
    renderApp(<HistoryPage />)
    await screen.findAllByText('Crypto Chat')
    const table = screen.getAllByRole('table')[0]
    expect(within(table).getAllByRole('button', { name: 'Retry' })).toHaveLength(1)
    await userEvent.click(within(table).getByRole('button', { name: 'Retry' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing before the confirmation
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/Queued for retry: 1/)).toBeTruthy()
    expect(await calls.find((c) => c.method === 'POST')!.json()).toEqual({ ids: [2] })
  })

  it('retries the selected sends together and lists the ones that could not be queued', async () => {
    const calls = mockApi(
      routes([failed(), failed({ id: 3, status: 'skipped', error_code: 'CAMPAIGN_PAUSED' }), row()], {
        'POST /api/v1/publications/retry': () =>
          json(200, { done: [2], skipped: [{ id: 3, code: 'POST_BLOCKED' }] }),
      }),
    )
    renderApp(<HistoryPage />)
    await screen.findAllByText('Crypto Chat')
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByLabelText('Select all on the page'))
    await userEvent.click(screen.getByRole('button', { name: 'Retry selected' }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Retry' }))
    const status = await screen.findByText(/Queued for retry: 1/)
    expect(status.textContent).toContain('#3:')
    expect(await calls.find((c) => c.method === 'POST')!.json()).toEqual({ ids: [2, 3] })
  })

  it('shows a failed request', async () => {
    mockApi({ ...routes([]), 'GET /api/v1/publications': () => failure(503, 'QUEUE_UNAVAILABLE') })
    renderApp(<HistoryPage />)
    expect((await screen.findByRole('alert')).textContent).toContain('Background jobs')
  })
})
