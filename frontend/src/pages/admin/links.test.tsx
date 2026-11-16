import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { LinkPage } from './LinkPage'
import { LinksPage } from './LinksPage'

const link = (over: Record<string, unknown> = {}) => ({
  id: 4, code: 'abcd2345', name: 'Channel X, post 12 Nov', target: '/register', is_active: true, created_at: '2026-11-15T10:00:00Z',
  totals: { clicks: 120, unique: 80, bots: 7, last_visit: '2026-11-15T11:00:00Z', registrations: 8, paid: 2 }, ...over,
})

const detail = () => ({
  link: link(),
  returning: 12,
  series: Array.from({ length: 30 }, (_, i) => ({ date: `2026-10-${String(17 + (i % 14)).padStart(2, '0')}`, clicks: i === 29 ? 20 : 0, unique: i === 29 ? 15 : 0 })),
  referrers: [{ value: 't.me', count: 90 }, { value: null, count: 30 }],
  devices: [{ value: 'mobile', count: 100 }, { value: 'desktop', count: 20 }],
  browsers: [{ value: 'Safari', count: 70 }],
  systems: [{ value: 'iOS', count: 70 }],
  languages: [{ value: 'uk', count: 80 }],
  countries: [],
  recent: [
    { visited_at: '2026-11-15T11:00:00Z', is_bot: false, device: 'mobile', browser: 'Safari', os: 'iOS', language: 'uk', country: null, referrer: 't.me', new_visitor: true },
    { visited_at: '2026-11-15T10:59:00Z', is_bot: true, device: 'other', browser: 'other', os: 'other', language: null, country: null, referrer: null, new_visitor: true },
  ],
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('tracked links in the admin area', () => {
  it('lists the links with their numbers and creates one with a shareable address', async () => {
    let made = false
    const calls = mockApi({
      'GET /api/v1/admin/links': () => json(200, made ? [link(), link({ id: 5, code: 'zzzz9999', name: 'Chat Y' })] : [link()]),
      'POST /api/v1/admin/links': () => {
        made = true
        return json(201, link({ id: 5, code: 'zzzz9999', name: 'Chat Y', totals: { clicks: 0, unique: 0, bots: 0, last_visit: null, registrations: 0, paid: 0 } }))
      },
    })
    renderApp(<LinksPage />)
    const row = (await screen.findByText('Channel X, post 12 Nov')).closest('tr')!
    expect(within(row).getByText('120')).toBeTruthy() // visits
    expect(within(row).getByText('8')).toBeTruthy() // sign-ups
    expect(within(row).getByText(/\/r\/abcd2345/)).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Name'), 'Chat Y')
    await userEvent.selectOptions(screen.getByLabelText('Leads to'), '/#pricing')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByText(new RegExp(`${window.location.origin}/r/zzzz9999`))).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ name: 'Chat Y', target: '/#pricing', cost: null, cost_currency: 'UAH' })
  })

  it('shows the reason when the server refuses a path', async () => {
    mockApi({ 'GET /api/v1/admin/links': () => json(200, []), 'POST /api/v1/admin/links': () => failure(422, 'LINK_TARGET_INVALID') })
    renderApp(<LinksPage />)
    expect(await screen.findByText('No links yet.')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Name'), 'Bad')
    await userEvent.selectOptions(screen.getByLabelText('Leads to'), 'other')
    await userEvent.type(screen.getByLabelText('Path on the site'), 'https://evil.example')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
  })

  it('shows the statistics of a link: numbers, sources, devices and the latest visits with previews marked', async () => {
    mockApi({ 'GET /api/v1/admin/links/4': () => json(200, detail()) })
    renderApp(
      <Routes>
        <Route path="/admin/links/:id" element={<LinkPage />} />
      </Routes>,
      '/admin/links/4',
    )
    expect(await screen.findByText('Channel X, post 12 Nov')).toBeTruthy()
    expect(screen.getByText('120')).toBeTruthy()
    expect(screen.getByText('of unique: 10.0%')).toBeTruthy() // 8 of 80
    expect(screen.getByText('Returned: 12')).toBeTruthy()
    expect(screen.getAllByText('t.me').length).toBeGreaterThan(0)
    expect(screen.getAllByText('no source (messenger or opened directly)').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Phone').length).toBeGreaterThan(0)
    expect(screen.getByText('bot / preview')).toBeTruthy() // a preview is marked, not hidden
  })

  it('switches a link off and deletes it after a confirmation', async () => {
    let active = true
    const calls = mockApi({
      'GET /api/v1/admin/links/4': () => json(200, { ...detail(), link: link({ is_active: active }) }),
      'PATCH /api/v1/admin/links/4': () => {
        active = false
        return json(200, link({ is_active: false }))
      },
      'DELETE /api/v1/admin/links/4': () => new Response(null, { status: 204 }),
      'GET /api/v1/admin/links': () => json(200, []),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(
      <Routes>
        <Route path="/admin/links/:id" element={<LinkPage />} />
        <Route path="/admin/links" element={<LinksPage />} />
      </Routes>,
      '/admin/links/4',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Switch off' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await (calls.find((c) => c.method === 'PATCH')!).json()).toEqual({ is_active: false, clear_cost: false })
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })
})
