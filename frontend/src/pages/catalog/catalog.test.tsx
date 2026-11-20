import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { CatalogAdminPage } from '@/pages/admin/CatalogAdminPage'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { CatalogPage } from './CatalogPage'

const subscription = (catalog: boolean) => ({
  plan: { code: catalog ? 'business' : 'pro', name: 'X', price_usdt: 1, period_days: 30, max_accounts: null, max_chats_per_account: null,
          max_publications_per_day: null, max_ai_generations: null, max_active_campaigns: null, analytics: 'full', catalog },
  state: 'active', started_at: null, active_until: null, grace_until: null, limits: [], analytics_level: 'full', catalog,
}) // fmt: skip

const entry = (over: Record<string, unknown> = {}) => ({
  id: 1, kind: 'group', title: 'Coffee lovers', description: 'About coffee', topic: 'Food', tags: ['coffee'], members_count: 500,
  request_needed: false, chats: [], accounts_in: 1, ...over,
}) // fmt: skip

const accounts = { items: [account({ id: 4, first_name: 'Anna' }), account({ id: 5, first_name: 'Bob' })], total: 2, limit: 200, offset: 0 }

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('catalog for users', () => {
  it('shows a lock without the Business plan', async () => {
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, subscription(false)),
      'GET /api/v1/catalog': () => failure(402, 'CATALOG_LOCKED'),
      'GET /api/v1/accounts': () => json(200, accounts),
    })
    renderApp(<CatalogPage />)
    expect(await screen.findByText('The catalog is in the Business plan')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'See plans' }).getAttribute('href')).toBe('/billing')
  })

  it('lists entries, filters and joins with the chosen accounts', async () => {
    const calls = mockApi({
      'GET /api/v1/billing/subscription': () => json(200, subscription(true)),
      'GET /api/v1/catalog': () => json(200, { items: [entry()], topics: ['Food', 'Crypto'], accounts_total: 2 }),
      'GET /api/v1/accounts': () => json(200, accounts),
      'POST /api/v1/catalog/join': () => json(201, { id: 9 }),
      'GET /api/v1/joining/tasks': () => json(200, { items: [], total: 0, limit: 20, offset: 0 }),
    })
    renderApp(
      <Routes>
        <Route path="/" element={<CatalogPage />} />
        <Route path="/joining" element={<p>joining page</p>} />
      </Routes>,
    )
    expect(await screen.findByText('Coffee lovers')).toBeTruthy()
    expect(screen.getByText('1 of 2 accounts already in')).toBeTruthy()
    expect(screen.getByText('#coffee')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Topic'), 'Food')
    await userEvent.click(screen.getByRole('button', { name: 'Folders' }))
    await waitFor(() => {
      const url = new URL(calls.filter((c) => c.url.includes('/api/v1/catalog?')).at(-1)!.url)
      expect(url.searchParams.get('tab')).toBe('folders')
      expect(url.searchParams.get('topic')).toBe('Food')
    })
    await userEvent.click(screen.getByRole('button', { name: 'Groups' }))
    await userEvent.click(await screen.findByLabelText('Coffee lovers'))
    await userEvent.click(screen.getByLabelText(/(^|· )Bob$/))
    await userEvent.click(screen.getByRole('button', { name: /Join \(1 × 1\)/ }))
    expect(await screen.findByText('joining page')).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ entry_ids: [1], account_ids: [5] })
  })
})

describe('catalog in the admin area', () => {
  it('adds links and publishes an entry', async () => {
    let rows = [
      { id: 1, kind: 'group', link: '@coffee', title: 'Coffee lovers', description: null, topic: 'Food', tags: [], members_count: 500,
        request_needed: false, chats: [], published: false, needs_check: false, check_error: null, checked_at: '2026-11-09T10:00:00Z',
        created_at: '2026-11-09T09:00:00Z' },
    ] // fmt: skip
    const calls = mockApi({
      'GET /api/v1/admin/catalog': () => json(200, rows),
      'GET /api/v1/admin/catalog/topics': () => json(200, ['Food']),
      'POST /api/v1/admin/catalog': () => json(201, { added: [], skipped: [{ raw: '@coffee', reason: 'EXISTS' }] }),
      'PATCH /api/v1/admin/catalog/1': () => ((rows = [{ ...rows[0], published: true }]), json(200, rows[0])),
    })
    renderApp(<CatalogAdminPage />)
    expect(await screen.findByText('Coffee lovers')).toBeTruthy()
    expect(screen.getByText('hidden')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Links'), '@coffee')
    await userEvent.click(screen.getByRole('button', { name: 'Add and check' }))
    expect(await screen.findByText(/Skipped: @coffee \(already there\)/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('published')).toBeTruthy()
    const patch = calls.find((c) => c.method === 'PATCH')!
    expect(await patch.json()).toEqual({ published: true })
  })
})
