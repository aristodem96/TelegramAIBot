import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { AdminLayout, OwnerOnly } from './AdminLayout'
import { OwnerTaskForm } from './OwnerTaskForm'
import { OwnerTaskPage } from './OwnerTaskPage'
import { OwnerTasksPage } from './OwnerTasksPage'

const user = (role: string) => ({
  id: 1, email: 'boss@example.com', username: null, role, timezone: 'UTC', auto_leave_forbidden_chats: false,
  terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z',
}) // fmt: skip

const login = (role: string) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: user(role) }),
})

const run = { id: 7, status: 'running', started_at: '2026-11-09T10:00:00Z', finished_at: null, error: null, counts: { sent: 2, pending: 3, failed: 1 } }

const task = (over: Record<string, unknown> = {}) => ({
  id: 3, title: 'Hello everyone', status: 'active', target_kind: 'chat', target: '@coffee', auto_join: true,
  executors: { mode: 'filter', plan_codes: ['pro'], premium: true, countries: [], user_ids: [], account_ids: [] },
  content_kind: 'ai', post_id: null, ai_task: 'Say hi', ai_tone: 'friendly', ai_language: 'English', ai_length: 'short',
  schedule_kind: 'daily', start_at: null, daily_time: '09:30', interval_minutes: null, window_from: null, window_to: null,
  ends_at: null, timezone: 'UTC', delay_min: 30, delay_max: 90, next_run_at: '2026-11-10T09:30:00Z',
  last_run_at: '2026-11-09T10:00:00Z', runs_count: 1, created_at: '2026-11-09T09:00:00Z', last_run: run, runs: [run], ...over,
}) // fmt: skip

const item = (over: Record<string, unknown> = {}) => ({
  id: 1, account_id: 4, account_name: 'Anna', account_status: 'active', user_id: 2, user_email: 'anna@x.io', status: 'sent',
  scheduled_at: '2026-11-09T10:00:00Z', sent_at: '2026-11-09T10:00:05Z', attempts: 1, text: 'Hi all!', joined: true,
  message_link: 'https://t.me/coffee/501', error_code: null, error_text: null, ...over,
}) // fmt: skip

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

const routes = (
  <Routes>
    <Route path="admin" element={<AdminLayout />}>
      <Route path="tasks" element={<OwnerOnly><OwnerTasksPage /></OwnerOnly>} />
      <Route path="tasks/new" element={<OwnerOnly><OwnerTaskForm /></OwnerOnly>} />
      <Route path="tasks/:id" element={<OwnerOnly><OwnerTaskPage /></OwnerOnly>} />
    </Route>
  </Routes>
) // fmt: skip

describe('global tasks of the owner', () => {
  it('are a menu item of the owner only', async () => {
    mockApi({ ...login('admin'), 'GET /api/v1/admin/owner-tasks': () => json(403, {}) })
    await bootstrapAuth()
    renderApp(routes, '/admin/tasks')
    expect(await screen.findByText('Page not found')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Global tasks' })).toBeNull()
  })

  it('lists the tasks and stops them all after a confirmation', async () => {
    let tasks = [task()]
    const calls = mockApi({
      ...login('owner'),
      'GET /api/v1/admin/owner-tasks': () => json(200, tasks),
      'POST /api/v1/admin/owner-tasks/stop-all': () => ((tasks = [task({ status: 'stopped' })]), json(200, { tasks: 1, items: 3 })),
    })
    vi.stubGlobal('confirm', () => true)
    await bootstrapAuth()
    renderApp(routes, '/admin/tasks')
    expect(await screen.findByRole('link', { name: 'Global tasks' })).toBeTruthy()
    expect(await screen.findByText('Hello everyone')).toBeTruthy()
    expect(screen.getByText('Daily at 09:30')).toBeTruthy()
    expect(screen.getByText('2 sent')).toBeTruthy()
    expect(screen.getByText('3 queued')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /Stop all/ }))
    expect(await screen.findByText('Tasks stopped: 1, messages cancelled: 3.')).toBeTruthy()
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/stop-all'))).toBe(true)
  })

  it('creates a task from the form', async () => {
    const calls = mockApi({
      ...login('owner'),
      'GET /api/v1/admin/owner-tasks/options': () => json(200, { plans: [{ code: 'pro', name: 'Pro' }], countries: [{ code: 'UA', name: '4' }] }),
      'POST /api/v1/admin/owner-tasks/executors/preview': () => json(200, { accounts: 12, users: 4, skipped: 1 }),
      'GET /api/v1/posts': () => json(200, { items: [], total: 0, limit: 100, offset: 0 }),
      'POST /api/v1/admin/owner-tasks': () => json(201, task()),
      'GET /api/v1/admin/owner-tasks/3': () => json(200, task()),
      'GET /api/v1/admin/owner-tasks/3/runs/7/items': () => json(200, [item()]),
    })
    await bootstrapAuth()
    renderApp(routes, '/admin/tasks/new')
    expect(await screen.findByText('Now: 12 accounts of 4 users, 1 cannot write.')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Title'), 'Hello everyone')
    await userEvent.type(screen.getByLabelText('Target'), '@coffee')
    await userEvent.click(screen.getByLabelText('By conditions'))
    await userEvent.click(await screen.findByLabelText('Pro'))
    await userEvent.type(screen.getByLabelText('What about'), 'Say hi')
    await userEvent.selectOptions(screen.getByLabelText('How often'), 'daily')
    await userEvent.click(screen.getByRole('button', { name: 'Create and start' }))
    expect(await screen.findByText('Hi all!')).toBeTruthy() // the task page with the run's results
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/api/v1/admin/owner-tasks'))
    const body = await post!.json()
    expect(body).toMatchObject({
      title: 'Hello everyone', target_kind: 'chat', target: '@coffee', content_kind: 'ai', ai_task: 'Say hi',
      schedule_kind: 'daily', daily_time: '10:00', timezone: 'UTC', executors: { mode: 'filter', plan_codes: ['pro'] },
    }) // fmt: skip
  })

  it('shows what every account did and pauses the task', async () => {
    let current = task()
    const calls = mockApi({
      ...login('owner'),
      'GET /api/v1/admin/owner-tasks/3': () => json(200, current),
      'GET /api/v1/admin/owner-tasks/3/runs/7/items': () =>
        json(200, [item(), item({ id: 2, account_name: 'Bob', status: 'failed', text: 'Hey', message_link: null, joined: false, error_code: 'CHAT_WRITE_FORBIDDEN', error_text: 'Cannot write' })]),
      'POST /api/v1/admin/owner-tasks/3/pause': () => ((current = task({ status: 'paused' })), json(200, current)),
    })
    await bootstrapAuth()
    renderApp(routes, '/admin/tasks/3')
    expect(await screen.findByText('Hi all!')).toBeTruthy()
    expect(screen.getByRole('link', { name: /Open/ }).getAttribute('href')).toBe('https://t.me/coffee/501')
    expect(screen.getByText('CHAT_WRITE_FORBIDDEN')).toBeTruthy()
    expect(screen.getByText('joined the chat')).toBeTruthy()
    expect(screen.getByText('plans: pro · Premium only')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /Pause/ }))
    await waitFor(() => expect(screen.getByRole('button', { name: /Resume/ })).toBeTruthy())
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/3/pause'))).toBe(true)
  })
})
