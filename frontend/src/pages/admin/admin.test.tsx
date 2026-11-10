import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import { AppShell } from '@/components/AppShell'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { AdminLayout } from './AdminLayout'
import { AuditPage } from './AuditPage'

const user = (role: string) => ({
  id: 1, email: 'boss@example.com', username: null, role, timezone: 'UTC', auto_leave_forbidden_chats: false,
  terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z',
}) // fmt: skip

const session = (role: string) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: user(role) }),
  'GET /api/v1/problems/summary': () => json(200, { critical: 0, serious: 0, warning: 0, total: 0 }),
  'GET /api/v1/billing/subscription': () => json(200, { plan: {}, state: 'active', started_at: null, active_until: null, grace_until: null, limits: [] }),
})

const entry = (over: Record<string, unknown>) => ({
  id: 1, created_at: '2026-11-07T10:00:00Z', actor_id: 2, actor_email: 'admin@x.io', action: 'admin.user.block',
  target_type: 'user', target_id: 5, data: { reason: 'spam' }, ip: '10.0.0.1', ...over,
}) // fmt: skip

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('admin area', () => {
  it('shows the menu item and the audit tab to an admin', async () => {
    mockApi({
      ...session('admin'),
      'GET /api/v1/admin/audit': () =>
        json(200, {
          items: [entry({}), entry({ id: 2, action: 'admin.settings.limits', target_type: 'setting', target_id: null, data: { changes: { x: [5, 8] } } })],
          total: 2, limit: 50, offset: 0,
        }), // fmt: skip
      'GET /api/v1/admin/audit/actions': () => json(200, ['admin.user.block']),
      'GET /api/v1/admin/audit/actors': () => json(200, []),
    })
    await bootstrapAuth()
    renderApp(
      <Routes>
        <Route element={<AppShell />}>
          <Route path="admin" element={<AdminLayout />}>
            <Route path="audit" element={<AuditPage />} />
          </Route>
        </Route>
      </Routes>,
      '/admin/audit',
    )
    expect((await screen.findAllByRole('link', { name: 'Admin' }))[0].getAttribute('href')).toBe('/admin')
    expect(await screen.findByRole('link', { name: 'Audit log' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Overview' }).getAttribute('href')).toBe('/admin/overview')
    expect(screen.queryByText('soon')).toBeNull() // every tab of the admin area is ready
    expect((await screen.findAllByText('admin@x.io')).length).toBe(2) // two entries by the same admin
    expect(screen.getByText('admin.user.block', { selector: 'td' })).toBeTruthy()
    expect(screen.getByText('user #5')).toBeTruthy()
    expect(screen.getByText('reason: spam')).toBeTruthy()
    expect(screen.getAllByText('10.0.0.1')).toHaveLength(2)
    expect(screen.getByText('setting')).toBeTruthy() // no object id: no dangling "#"
    expect(screen.getByText('changes: {"x":[5,8]}').getAttribute('title')).toBe('changes: {"x":[5,8]}') // full text on hover
    expect(screen.getAllByRole('link', { name: 'admin@x.io' })[0].getAttribute('title')).toBe('admin@x.io')
  })

  it('hides the admin area from an ordinary user', async () => {
    mockApi(session('user'))
    await bootstrapAuth()
    renderApp(
      <Routes>
        <Route element={<AppShell />}>
          <Route path="admin" element={<AdminLayout />} />
        </Route>
      </Routes>,
      '/admin',
    )
    expect(await screen.findByText('Page not found')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Admin' })).toBeNull()
  })
})

describe('audit page', () => {
  it('sends the filters to the server and says when nothing matches', async () => {
    const calls = mockApi({
      'GET /api/v1/admin/audit': () => json(200, { items: [], total: 0, limit: 50, offset: 0 }),
      'GET /api/v1/admin/audit/actions': () => json(200, ['admin.user.block', 'payment.paid']),
      'GET /api/v1/admin/audit/actors': () => json(200, []),
    })
    renderApp(<AuditPage />)
    expect(await screen.findByText('No entries.')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Action'), 'payment.paid')
    await userEvent.click(screen.getByLabelText('Admin actions only'))
    await userEvent.type(screen.getByLabelText('Search'), 'owner')
    await waitFor(() => {
      const url = new URL(calls[calls.length - 1].url)
      expect(url.searchParams.get('action')).toBe('payment.paid')
      expect(url.searchParams.get('admin_only')).toBe('true')
      expect(url.searchParams.get('q')).toBe('owner')
    })
  })

  it('names a user without e-mail by the Telegram username and filters by user', async () => {
    const calls = mockApi({
      'GET /api/v1/admin/audit': () =>
        json(200, { items: [entry({ actor_id: 7, actor_email: null, actor_username: 'tg_anna', action: 'ai.create_template' })], total: 1, limit: 50, offset: 0 }),
      'GET /api/v1/admin/audit/actions': () => json(200, ['ai.create_template']),
      'GET /api/v1/admin/audit/actors': () =>
        json(200, [
          { id: 7, email: null, username: 'tg_anna', entries: 3, last_at: '2026-11-07T10:00:00Z' },
          { id: 2, email: 'admin@x.io', username: null, entries: 1, last_at: '2026-11-06T10:00:00Z' },
        ]),
    })
    renderApp(<AuditPage />)
    const who = await screen.findByRole('link', { name: '@tg_anna' }) // not "system": the user has no e-mail
    expect(who.getAttribute('href')).toBe('/admin/users/7')
    await screen.findByRole('option', { name: '@tg_anna (3)' })
    await userEvent.selectOptions(screen.getByLabelText('User'), '7')
    await waitFor(() => expect(new URL(calls[calls.length - 1].url).searchParams.get('actor_id')).toBe('7'))
  })

  it('opens filtered by the user of the link from the user card', async () => {
    const calls = mockApi({
      'GET /api/v1/admin/audit': () => json(200, { items: [], total: 0, limit: 50, offset: 0 }),
      'GET /api/v1/admin/audit/actions': () => json(200, []),
      'GET /api/v1/admin/audit/actors': () => json(200, []),
    })
    renderApp(<AuditPage />, '/admin/audit?actor=9')
    expect(await screen.findByText('No entries.')).toBeTruthy()
    expect(new URL(calls.find((c) => c.url.includes('/admin/audit?'))!.url).searchParams.get('actor_id')).toBe('9')
    expect((screen.getByLabelText('User') as HTMLSelectElement).value).toBe('9')
  })
})
