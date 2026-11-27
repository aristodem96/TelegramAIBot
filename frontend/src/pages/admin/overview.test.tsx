import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { OverviewPage } from './OverviewPage'

const period = { start: '2026-10-09T10:00:00Z', end: '2026-11-08T10:00:00Z', days: 30 }
const days = ['2026-11-06', '2026-11-07', '2026-11-08']

const routes = (over: Record<string, () => Response | Promise<Response>> = {}) => ({
  'GET /api/v1/admin/stats/system': () => json(200, { worker_alive: true, worker_processes: 1, worker_processes_alive: 1, queue_length: 3, connected_clients: 2, overdue_sends: 0, service_errors_24h: 0, open_problems: [{ type: 'account_dead', count: 2 }], maintenance: false }),
  'GET /api/v1/admin/stats/users': () => json(200, { period, total: 120, new: 14, blocked: 3, active_24h: 40, active_7d: 70, subscriptions: [{ state: 'active', users: 30 }, { state: 'trial', users: 10 }], registrations: days.map((day, i) => ({ day, count: i })) }),
  'GET /api/v1/admin/stats/finance': () => json(200, { period, currency: 'USDT', paid_count: 5, paid_total: 145, mrr: 399.5, new_payers: 3, renewals: 2, churned: 1, by_plan: [{ code: 'pro', name: 'Pro', subscribers: 12, revenue: 145 }], revenue: days.map((day) => ({ day, amount: 10 })), recent: [{ id: 1, user_id: 7, user_email: 'bob@x.io', plan_code: 'pro', amount: 29, currency: 'USDT', status: 'paid', created_at: '2026-11-07T10:00:00Z', paid_at: '2026-11-07T10:05:00Z' }] }),
  'GET /api/v1/admin/stats/telegram': () => json(200, { period, accounts: 50, by_status: [{ status: 'active', count: 45 }, { status: 'dead', count: 5 }], premium: 8, spam_limited: 2, chats_in_pool: 300, active_campaigns: 9, sends: [], success_rate: 92.5, per_day: 410.2, series: days.map((day) => ({ day, sent: 5, failed: 1 })) }),
  'GET /api/v1/admin/stats/errors': () => json(200, { period, failed: 12, top_codes: [{ code: 'PEER_FLOOD', count: 7 }], top_users: [{ user_id: 7, email: 'bob@x.io', failed: 6, sent: 30 }], top_accounts: [{ account_id: 4, name: 'Annie', user_id: 7, owner_email: 'bob@x.io', failed: 5 }] }),
  'GET /api/v1/admin/stats/ai': () => json(200, { period, model: 'claude-haiku-5-5', requests: 80, input_tokens: 200000, output_tokens: 90000, cache_read_tokens: 1000, cache_write_tokens: 500, cost: 0.0652, by_kind: [{ kind: 'generate', requests: 70 }], top_users: [{ user_id: 7, email: 'bob@x.io', requests: 50, tokens: 150000, cost: 0.04 }], series: days.map((day) => ({ day, requests: 10, cost: 0.01 })) }),
  ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('admin overview', () => {
  it('says so when a chart has no data', async () => {
    mockApi(routes({ 'GET /api/v1/admin/stats/users': () => json(200, { period, total: 1, new: 0, blocked: 0, active_24h: 0, active_7d: 0, subscriptions: [], registrations: days.map((day) => ({ day, count: 0 })) }) }))
    renderApp(<OverviewPage />)
    expect(await screen.findByText('No data in this period.')).toBeTruthy()
  })

  it('shows every block of the service statistics', async () => {
    mockApi(routes())
    renderApp(<OverviewPage />)
    expect(await screen.findByText('running')).toBeTruthy() // system
    expect(screen.getByText('account dead: 2')).toBeTruthy()
    expect(await screen.findByText('120')).toBeTruthy() // users
    expect(screen.getByText('$399.5')).toBeTruthy() // MRR
    expect(screen.getAllByText('$145').length).toBe(2) // the tile and the plan row
    expect(await screen.findByText('92.5%')).toBeTruthy() // Telegram
    const errors = (await screen.findByText('Most frequent errors')).parentElement as HTMLElement
    expect(within(errors).getByText('PEER_FLOOD')).toBeTruthy()
    expect(await screen.findByText('$0.0652')).toBeTruthy() // AI
    expect(screen.getByText('Model: claude-haiku-5-5')).toBeTruthy()
    expect(screen.getAllByText('bob@x.io').length).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('Registrations per day')).toBeTruthy() // a titled chart with its total and peak
    expect(screen.getByText('Total: 3')).toBeTruthy()
    expect(screen.getByText(/^Peak: .*8.* — 2$/)).toBeTruthy()
  })

  it('opens what is behind the queue and the connected accounts', async () => {
    const job = { id: 'publish:5:0:1', function: 'publish', args: ['5'], state: 'waiting', run_at: '2026-11-08T10:00:00Z', enqueued_at: '2026-11-08T09:59:00Z', tries: 2, account_id: 4, account_name: 'Annie', user_id: 7, owner: 'bob@x.io', process: 0 }
    const tick = { ...job, id: 'cron:tick:1', function: 'tick', args: [], state: 'running', tries: 1, account_id: null, account_name: null, user_id: null, owner: null }
    const calls = mockApi(
      routes({
        'GET /api/v1/admin/stats/system/queue': () => json(200, { total: 2, jobs: [tick, job] }),
        'GET /api/v1/admin/stats/system/clients': () => json(200, { total: 2, accounts: [
          { account_id: 4, name: 'Annie', phone: '+380501112233', username: 'annie', status: 'active', is_premium: true, user_id: 7, owner: 'bob@x.io', worker: 'w-1', process: 0, lock_expires_in: 50, jobs: ['publish'] },
          { account_id: 9, name: null, phone: null, username: null, status: null, is_premium: false, user_id: null, owner: null, worker: 'w-1', process: 0, lock_expires_in: 20, jobs: [] },
        ] }),
      }),
    )
    renderApp(<OverviewPage />)
    expect(calls.some((c) => c.url.includes('/system/queue'))).toBe(false) // only when the dialog opens

    await userEvent.click(await screen.findByRole('button', { name: /Task queue/ }))
    const queue = await screen.findByRole('dialog')
    expect(await within(queue).findByText('Scheduler (every 30 s)')).toBeTruthy()
    expect(within(queue).getByText('running')).toBeTruthy()
    expect(within(queue).getByText('Sending a message')).toBeTruthy()
    expect(within(queue).getByText('try 2')).toBeTruthy()
    expect(within(queue).getByRole('link', { name: 'Annie' }).getAttribute('href')).toBe('/admin/moderation/accounts/4')
    expect(within(queue).getByRole('link', { name: 'bob@x.io' }).getAttribute('href')).toBe('/admin/users/7')
    await userEvent.keyboard('{Escape}')

    await userEvent.click(screen.getByRole('button', { name: /Connected accounts/ }))
    const clients = await screen.findByRole('dialog')
    expect(await within(clients).findByText('+380501112233 · @annie')).toBeTruthy()
    expect(within(clients).getByText('Sending a message')).toBeTruthy() // its job in the queue
    expect(within(clients).getByText('Account #9 (deleted)')).toBeTruthy()
    expect(within(clients).getByText('No jobs — the connection waits for the next one')).toBeTruthy()
    expect(within(clients).queryByText(/^process/)).toBeNull() // one worker process: nothing about processes
  })

  it('shows the worker processes when the accounts are spread over several (ADR-068)', async () => {
    const job = { id: 'sync:1', function: 'sync_chats', args: ['7'], state: 'waiting', run_at: '2026-11-08T10:00:00Z', enqueued_at: '2026-11-08T09:59:00Z', tries: 1, account_id: 7, account_name: 'Annie', user_id: 7, owner: 'bob@x.io', process: 1 }
    const tick = { ...job, id: 'cron:tick:1', function: 'tick', args: [], state: 'running', account_id: null, account_name: null, user_id: null, owner: null, process: 0 }
    mockApi(
      routes({
        'GET /api/v1/admin/stats/system': () => json(200, { worker_alive: false, worker_processes: 2, worker_processes_alive: 1, queue_length: 2, connected_clients: 1, overdue_sends: 0, service_errors_24h: 0, open_problems: [], maintenance: false }),
        'GET /api/v1/admin/stats/system/queue': () => json(200, { total: 2, jobs: [tick, job] }),
        'GET /api/v1/admin/stats/system/clients': () => json(200, { total: 1, accounts: [
          { account_id: 7, name: 'Annie', phone: null, username: 'annie', status: 'active', is_premium: false, user_id: 7, owner: 'bob@x.io', worker: 'host:1:w1', process: 1, lock_expires_in: 50, jobs: ['sync_chats'] },
        ] }),
      }),
    )
    renderApp(<OverviewPage />)
    expect(await screen.findByText('1 of 2 answer')).toBeTruthy() // one process is silent
    expect(screen.getByText('processes: 2')).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: /Task queue/ }))
    const queue = await screen.findByRole('dialog')
    expect(await within(queue).findByText('process 1')).toBeTruthy() // the scheduler runs in the first one
    expect(within(queue).getByText('process 2')).toBeTruthy() // the account's job in its own process
    await userEvent.keyboard('{Escape}')

    await userEvent.click(screen.getByRole('button', { name: /Connected accounts/ }))
    const clients = await screen.findByRole('dialog')
    expect(await within(clients).findByText('process 2')).toBeTruthy()
  })

  it('asks for the chosen period', async () => {
    const calls = mockApi(routes())
    renderApp(<OverviewPage />)
    await screen.findByText('120')
    await act(async () => {
      const select = screen.getByLabelText('Period') as HTMLSelectElement
      select.value = '7'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await screen.findByText('Last 7 d.', { selector: 'option' })
    expect(calls.some((c) => c.url.includes('/stats/users') && c.url.includes('days=7'))).toBe(true)
    expect(calls.some((c) => c.url.includes('/stats/ai') && c.url.includes('days=7'))).toBe(true)
  })

  it('keeps the other blocks when one fails and shows the worker as down', async () => {
    mockApi(
      routes({
        'GET /api/v1/admin/stats/finance': () => failure(500, 'INTERNAL_ERROR'),
        'GET /api/v1/admin/stats/system': () => json(200, { worker_alive: false, worker_processes: 1, worker_processes_alive: 0, queue_length: null, connected_clients: null, overdue_sends: 4, service_errors_24h: 1, open_problems: [], maintenance: true }),
      }),
    )
    renderApp(<OverviewPage />)
    expect(await screen.findByText('not responding')).toBeTruthy()
    expect(screen.getByText('Maintenance mode')).toBeTruthy()
    expect(await screen.findByText('120')).toBeTruthy()
    expect(await screen.findByText('92.5%')).toBeTruthy()
    expect(document.querySelectorAll('[role="alert"]').length).toBeGreaterThanOrEqual(1)
  })
})
