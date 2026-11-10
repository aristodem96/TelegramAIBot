import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { DashboardPage } from '../DashboardPage'
import { ProblemsCard } from './ProblemsCard'
import { AnalyticsPage } from './AnalyticsPage'
import { addDays, rangeFor, todayIn } from './period'
import { SeriesChart, niceScale } from './SeriesChart'

const totals = (over: Record<string, unknown> = {}) => ({ sent: 0, failed: 0, skipped: 0, queued: 0, success_rate: null, ...over })
const periodOut = { date_from: '2026-11-01T00:00:00Z', date_to: '2026-11-08T00:00:00Z', bucket: 'day', timezone: 'UTC' }
const series = [
  { t: '2026-11-05', sent: 4, failed: 1, skipped: 0 },
  { t: '2026-11-06', sent: 0, failed: 0, skipped: 0 },
  { t: '2026-11-07', sent: 10, failed: 2, skipped: 3 },
]

const overview = () =>
  json(200, {
    period: periodOut,
    totals: totals({ sent: 14, failed: 3, skipped: 3, queued: 2, success_rate: 82.4 }),
    series,
    accounts: { total: 3, active: 1, paused: 1, dead: 1, disconnected: 0, premium: 1, regular: 2 },
    campaigns: { active: 1, paused: 0, draft: 2, finished: 5 },
  })

const accountRow = (over: Record<string, unknown> = {}) => ({
  id: 1,
  name: 'Alice',
  status: 'active',
  paused_until: null,
  is_premium: false,
  premium_checked_at: null,
  last_connected_at: null,
  totals: totals(),
  flood: { count: 0, seconds: 0, last_at: null },
  chats: { active: 2, excluded: 0, problem: 0, left: 0 },
  last_error: null,
  ...over,
})
const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('period helpers', () => {
  it('finds today in the given time zone, not the browser one', () => {
    const now = new Date('2026-11-07T23:30:00Z')
    expect(todayIn('UTC', now)).toBe('2026-11-07')
    expect(todayIn('Europe/Kyiv', now)).toBe('2026-11-08') // already after midnight there
    expect(todayIn('Nowhere/Zone', now)).toBe('2026-11-07') // an unknown zone falls back instead of throwing
  })
  it('builds the API range as local midnights, end exclusive', () => {
    const now = new Date('2026-11-07T12:00:00Z')
    const base = { from: '', to: '', premium: '' } as const
    expect(rangeFor({ ...base, preset: 'today' }, 'UTC', now)).toEqual({ date_from: '2026-11-07T00:00:00', date_to: '2026-11-08T00:00:00' })
    expect(rangeFor({ ...base, preset: '7d' }, 'UTC', now).date_from).toBe('2026-11-01T00:00:00')
    expect(rangeFor({ ...base, preset: '30d' }, 'UTC', now).date_from).toBe('2026-10-09T00:00:00')
    expect(rangeFor({ preset: 'custom', from: '2026-11-03', to: '2026-11-04', premium: '' }, 'UTC', now)).toEqual({
      date_from: '2026-11-03T00:00:00',
      date_to: '2026-11-05T00:00:00',
    })
    // a reversed or empty custom range collapses to one day instead of an error
    expect(rangeFor({ preset: 'custom', from: '2026-11-04', to: '2026-11-01', premium: '' }, 'UTC', now).date_to).toBe('2026-11-05T00:00:00')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
  })
})

describe('chart', () => {
  it('rounds the axis up to clean ticks', () => {
    expect(niceScale(0).ticks).toEqual([0, 1, 2, 3, 4])
    expect(niceScale(2).ticks).toEqual([0, 1, 2, 3, 4]) // whole steps only
    expect(niceScale(12).ticks).toEqual([0, 5, 10, 15, 20])
    expect(niceScale(87).ticks).toEqual([0, 25, 50, 75, 100])
    expect(niceScale(1000).ticks).toEqual([0, 250, 500, 750, 1000])
  })

  it('shows every series of a bucket in one tooltip, on hover and on focus', async () => {
    renderApp(<SeriesChart points={series} bucket="day" />)
    const col = screen.getByLabelText(/Nov 7.*Sent 10, Errors 2, Skipped 3/)
    await userEvent.hover(col)
    const tip = await screen.findByRole('tooltip')
    expect(within(tip).getByText('10')).toBeTruthy()
    expect(within(tip).getByText('2')).toBeTruthy()
    expect(within(tip).getByText('3')).toBeTruthy()
    await userEvent.unhover(col)
    expect(screen.queryByRole('tooltip')).toBeNull()
    act(() => screen.getByLabelText(/Nov 5/).focus())
    expect(within(await screen.findByRole('tooltip')).getByText('4')).toBeTruthy()
  })

  it('has a table view with the same numbers and a legend', async () => {
    renderApp(<SeriesChart points={series} bucket="day" />)
    expect(screen.getByLabelText('Legend').textContent).toContain('Errors')
    await userEvent.click(screen.getByRole('button', { name: 'Table' }))
    const rows = screen.getAllByRole('row')
    expect(rows).toHaveLength(4) // header + 3 buckets
    expect(rows[3].textContent).toContain('10')
    await userEvent.click(screen.getByRole('button', { name: 'Chart' }))
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says so when the period is empty', () => {
    renderApp(<SeriesChart points={series.map((p) => ({ ...p, sent: 0, failed: 0, skipped: 0 }))} bucket="day" />)
    expect(screen.getByText('No posts in this period')).toBeTruthy()
  })
})

describe('dashboard', () => {
  const routes = (calls?: { accounts?: Request[] }) => ({
    'GET /api/v1/analytics/overview': overview,
    'GET /api/v1/analytics/accounts': (r: Request) => {
      calls?.accounts?.push(r)
      return page([
        accountRow({ id: 1, name: 'Alice', totals: totals({ sent: 5 }) }),
        accountRow({ id: 2, name: 'Bob', status: 'paused', totals: totals({ failed: 2 }), flood: { count: 2, seconds: 900, last_at: null } }),
        accountRow({ id: 3, name: 'Dead', status: 'dead' }),
      ])
    },
  })

  it('shows the numbers, the accounts and campaigns, and who needs attention', async () => {
    mockApi(routes())
    renderApp(<DashboardPage />)
    expect(await screen.findByText('Success rate')).toBeTruthy()
    expect(screen.getByText('82.4%')).toBeTruthy()
    await screen.findByText('Bob')
    const attention = screen.getByText('Needs attention').closest('div')!.parentElement!
    expect(within(attention).queryByText('Alice')).toBeNull() // working and without errors
    expect(within(attention).getByText('Bob')).toBeTruthy()
    expect(within(attention).getByText('Errors: 2')).toBeTruthy()
    expect(within(attention).getByText('2 × · paused 15 min')).toBeTruthy()
    expect(within(attention).getByText('Dead session')).toBeTruthy()
  })

  it('asks the API for the chosen period and Premium filter', async () => {
    const calls: Request[] = []
    mockApi({ ...routes(), 'GET /api/v1/analytics/overview': (r) => (calls.push(r), overview()) })
    renderApp(<DashboardPage />)
    await screen.findByText('Success rate')
    const first = new URL(calls[0].url).searchParams
    expect(first.get('date_from')).toMatch(/^\d{4}-\d{2}-\d{2}T00:00:00$/)
    expect(first.get('premium')).toBeNull()
    await userEvent.selectOptions(screen.getByLabelText('Account type'), 'true')
    await waitFor(() => expect(new URL(calls[calls.length - 1].url).searchParams.get('premium')).toBe('true'))
    await userEvent.click(screen.getByRole('button', { name: 'Today' }))
    await waitFor(() => {
      const p = new URL(calls[calls.length - 1].url).searchParams
      expect(new Date(p.get('date_to')! + 'Z').getTime() - new Date(p.get('date_from')! + 'Z').getTime()).toBe(86400_000)
    })
  })
})

describe('errors tab', () => {
  const group = (over: Record<string, unknown>) => ({ code: 'CHAT_WRITE_FORBIDDEN', category: 'chat_forbidden', count: 5, accounts: 2, chats: 3, last_at: '2026-11-07T10:00:00Z', ...over })
  const journalRow = {
    id: 9, status: 'failed', scheduled_at: '2026-11-07T10:00:00Z', sent_at: null, attempts: 1,
    error_code: 'CHAT_WRITE_FORBIDDEN', error_text: 'raw', campaign_id: 4, campaign_name: 'Spring',
    account_id: 1, account_name: 'Alice', chat_id: 10, chat_title: 'Crypto Chat', chat_type: 'supergroup',
    chat_username: null, post_id: 7, post_title: 'Promo', post_preview: '', is_comment: false,
    tg_message_id: null, message_url: null, can_retry: true,
  } // fmt: skip

  function setup() {
    const journal: Request[] = []
    mockApi({
      'GET /api/v1/analytics/errors': () =>
        json(200, { period: periodOut, total: 7, groups: [group({}), group({ code: 'FLOOD_WAIT', category: 'account_pause', count: 2 })] }),
      'GET /api/v1/publications': (r) => (journal.push(r), page([journalRow])),
    })
    renderApp(
      <Routes>
        <Route path="analytics/:tab" element={<AnalyticsPage />} />
      </Routes>,
      '/analytics/errors',
    )
    return journal
  }

  it('groups errors with explanations and lists the journal for the same period', async () => {
    const journal = setup()
    expect(await screen.findByText('Total errors: 7')).toBeTruthy()
    expect(screen.getByText('Writing forbidden')).toBeTruthy() // category badge
    expect(screen.getAllByText(/may not write/).length).toBeGreaterThan(0)
    expect(await screen.findByText('Crypto Chat')).toBeTruthy()
    const q = new URL(journal[0].url).searchParams
    expect(q.getAll('status')).toEqual(['failed', 'retry'])
    expect(q.get('date_from')).toBe('2026-11-01T00:00:00Z')
    expect(q.get('error_code')).toBeNull()
  })

  it('narrows the journal to one kind of error', async () => {
    const journal = setup()
    await screen.findByText('Crypto Chat')
    const card = screen.getByText('Telegram limited the account for acting too often').closest('li')!
    await userEvent.click(within(card).getByRole('button', { name: 'In the journal' }))
    await waitFor(() => expect(new URL(journal[journal.length - 1].url).searchParams.get('error_code')).toBe('FLOOD_WAIT'))
    expect(screen.getByText('Only the chosen reason')).toBeTruthy()
    await userEvent.click(within(card).getByRole('button', { name: 'Show all' }))
    await waitFor(() => expect(new URL(journal[journal.length - 1].url).searchParams.get('error_code')).toBeNull())
  })
})

describe('errors tab actions', () => {
  const group = { code: 'CHAT_WRITE_FORBIDDEN', category: 'chat_forbidden', count: 2, accounts: 1, chats: 2, last_at: '2026-11-07T10:00:00Z' }
  const sendRow = (id: number, chat: number, code = 'CHAT_WRITE_FORBIDDEN') => ({
    id, status: 'failed', scheduled_at: '2026-11-07T10:00:00Z', sent_at: null, attempts: 1, error_code: code, error_text: null,
    campaign_id: null, campaign_name: null, account_id: 1, account_name: 'Alice', chat_id: chat, chat_title: `Chat ${chat}`,
    chat_type: 'supergroup', chat_username: null, post_id: 7, post_title: 'Promo', post_preview: '', is_comment: false,
    tg_message_id: null, message_url: null, can_retry: true,
  }) // fmt: skip

  function setup(extraRows: unknown[] = []) {
    const actions: Request[] = []
    mockApi({
      'GET /api/v1/analytics/errors': () => json(200, { period: periodOut, total: 2, groups: [group] }),
      'GET /api/v1/publications': () => page([sendRow(1, 10), sendRow(2, 11), ...extraRows]),
      'POST /api/v1/chats/actions': async (r) => {
        actions.push(r)
        const body = await r.clone().json()
        return json(200, { done: body.items, skipped: [] })
      },
    })
    renderApp(
      <Routes>
        <Route path="analytics/:tab" element={<AnalyticsPage />} />
      </Routes>,
      '/analytics/errors',
    )
    return actions
  }

  it('excludes one pair from the row, with a reason', async () => {
    const actions = setup([sendRow(3, 12, 'FLOOD_WAIT')])
    await screen.findByText('Chat 10')
    expect(screen.getAllByRole('button', { name: 'Exclude from sending' })).toHaveLength(2) // none for the flood-wait row
    await userEvent.click(screen.getAllByRole('button', { name: 'Exclude from sending' })[0])
    await waitFor(() => expect(actions).toHaveLength(1))
    const body = await actions[0].json()
    expect(body).toMatchObject({ action: 'exclude', items: [{ account_id: 1, chat_id: 10 }] })
    expect(body.reason).toBe('Send errors (from analytics)')
    expect(await screen.findByText(/Done: 1\. Skipped: 0/)).toBeTruthy()
  })

  it('acts on the selected pairs at once and asks before leaving', async () => {
    const actions = setup()
    await screen.findByText('Chat 10')
    await userEvent.click(screen.getByLabelText('Select all on the page'))
    expect(screen.getByText('Selected: 2')).toBeTruthy()
    const bar = screen.getByText('Selected: 2').parentElement!
    await userEvent.click(within(bar).getByRole('button', { name: 'Leave the group' }))
    expect(actions).toHaveLength(0) // the confirmation comes first
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }))
    await waitFor(() => expect(actions).toHaveLength(1))
    expect(await actions[0].json()).toMatchObject({
      action: 'leave',
      items: [{ account_id: 1, chat_id: 10 }, { account_id: 1, chat_id: 11 }],
    })
    await waitFor(() => expect(screen.queryByText('Selected: 2')).toBeNull())
  })
})

describe('problems block', () => {
  const problem = (over: Record<string, unknown>) => ({
    id: 1, type: 'account_dead', severity: 'critical', account_id: 1, account_name: 'Alice', chat_id: null, chat_title: null,
    campaign_id: null, campaign_name: null, details: null, opened_at: '2026-11-07T10:00:00Z', ...over,
  }) // fmt: skip

  it('lists problems with advice and acts on a chat problem', async () => {
    const actions: Request[] = []
    mockApi({
      'GET /api/v1/problems': () =>
        json(200, [
          problem({}),
          problem({ id: 2, type: 'chat_access_lost', severity: 'serious', account_id: 2, account_name: 'Bob', chat_id: 10, chat_title: 'Crypto Chat' }),
          problem({ id: 3, type: 'campaign_error_streak', severity: 'serious', account_id: null, account_name: null, campaign_id: 4, campaign_name: 'Spring', details: { count: 5 } }),
        ]),
      'POST /api/v1/chats/actions': (r) => (actions.push(r), json(200, { done: [{ account_id: 2, chat_id: 10 }], skipped: [] })),
    })
    renderApp(<ProblemsCard keep={(path) => path} />)
    expect(await screen.findByText('Account Alice: the session was revoked or the account deleted')).toBeTruthy()
    expect(screen.getByText('Account Bob cannot write in the group “Crypto Chat”')).toBeTruthy()
    expect(screen.getByText('Campaign “Spring”: the last 5 sends in a row failed')).toBeTruthy()
    expect(screen.getByText('Reconnect the account or remove it from the list.')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Spring' }).getAttribute('href')).toBe('/analytics/campaigns/4')
    expect(screen.getAllByRole('button', { name: 'Exclude from sending' })).toHaveLength(1) // only the group problem has actions
    await userEvent.click(screen.getByRole('button', { name: 'Exclude from sending' }))
    await waitFor(() => expect(actions).toHaveLength(1))
    expect(await actions[0].json()).toMatchObject({ action: 'exclude', items: [{ account_id: 2, chat_id: 10 }] })
  })

  it('hides one problem or all of them', async () => {
    let shown = [problem({}), problem({ id: 2, account_id: 2, account_name: 'Bob' }), problem({ id: 3, account_id: 3, account_name: 'Carl' })]
    mockApi({
      'GET /api/v1/problems': () => json(200, shown),
      'POST /api/v1/problems/1/dismiss': () => ((shown = shown.filter((p) => p.id !== 1)), new Response(null, { status: 204 })),
      'POST /api/v1/problems/dismiss-all': () => ((shown = []), new Response(null, { status: 204 })),
    })
    renderApp(<ProblemsCard keep={(path) => path} />)
    await screen.findByText('Account Alice: the session was revoked or the account deleted')
    await userEvent.click(screen.getAllByRole('button', { name: 'Hide' })[0])
    await waitFor(() => expect(screen.queryByText('Account Alice: the session was revoked or the account deleted')).toBeNull())
    expect(screen.getByText('Account Bob: the session was revoked or the account deleted')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Hide all' }))
    expect(await screen.findByText('No problems.')).toBeTruthy()
  })

  it('says so when there are none', async () => {
    mockApi({ 'GET /api/v1/problems': () => json(200, []) })
    renderApp(<ProblemsCard keep={(path) => path} />)
    expect(await screen.findByText('No problems.')).toBeTruthy()
  })
})
