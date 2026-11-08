import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { DetailLink, ExportMenu } from './level'

const plan = { code: 'start', name: 'Start', price_usdt: 15, period_days: 30, max_accounts: 3, max_chats_per_account: 50, max_publications_per_day: 300, max_ai_generations: 100, max_active_campaigns: 3, analytics: 'basic' } // fmt: skip
const subscription = (level: string) => ({ plan, state: 'active', started_at: null, active_until: null, grace_until: null, limits: [], analytics_level: level })
const query = { date_from: '2026-11-02T00:00:00', date_to: '2026-11-09T00:00:00' }

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
  URL.createObjectURL = vi.fn(() => 'blob:x')
  URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {}) // jsdom cannot navigate to a download
})
afterEach(async () => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('analytics levels', () => {
  it('replaces the detail link with a lock at the basic level', async () => {
    mockApi({ 'GET /api/v1/billing/subscription': () => json(200, subscription('basic')) })
    renderApp(<DetailLink to="/analytics/accounts/1">Alice</DetailLink>)
    const lock = await screen.findByRole('link', { name: 'Detail pages are in the Pro plan and above' })
    expect(lock.getAttribute('href')).toBe('/billing')
    expect(screen.getByText('Alice').closest('a')).toBeNull() // the name is no longer a link
  })

  it('keeps the detail link from the full level', async () => {
    mockApi({ 'GET /api/v1/billing/subscription': () => json(200, subscription('full')) })
    renderApp(<DetailLink to="/analytics/accounts/1">Alice</DetailLink>)
    await waitFor(() => expect(screen.getByRole('link', { name: 'Alice' }).getAttribute('href')).toBe('/analytics/accounts/1'))
  })

  it('shows the export locked below the Business level', async () => {
    mockApi({ 'GET /api/v1/billing/subscription': () => json(200, subscription('full')) })
    renderApp(<ExportMenu query={query} current="accounts" />)
    expect(await screen.findByText('CSV export is in the Business plan')).toBeTruthy()
    expect((screen.getByRole('button', { name: /Export CSV/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('downloads the chosen CSV with the period and says when the file is cut', async () => {
    const calls = mockApi({
      'GET /api/v1/billing/subscription': () => json(200, subscription('full_export')),
      'GET /api/v1/analytics/export/chats': () =>
        new Response('﻿id,chat\r\n1,Crypto\r\n', {
          status: 200,
          headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="chats_2026-11-02_2026-11-08.csv"', 'x-export-truncated': 'true' },
        }),
    })
    renderApp(<ExportMenu query={{ ...query, premium: true }} current="accounts" />)
    await waitFor(() => expect((screen.getByRole('button', { name: /Export CSV/ }) as HTMLButtonElement).disabled).toBe(false))
    await userEvent.selectOptions(screen.getByLabelText('What to export'), 'chats')
    await userEvent.click(screen.getByRole('button', { name: /Export CSV/ }))
    expect(await screen.findByText(/The file is cut/)).toBeTruthy()
    const call = calls.find((c) => c.url.includes('/export/chats'))
    expect(call?.url).toContain('date_from=2026-11-02T00%3A00%3A00')
    expect(call?.url).toContain('premium=true')
    expect(URL.createObjectURL).toHaveBeenCalled()
  })

  it('shows the server refusal when the plan does not allow the export', async () => {
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, subscription('full_export')),
      'GET /api/v1/analytics/export/accounts': () => failure(402, 'ANALYTICS_LEVEL', { feature: 'export', plan: 'business' }),
    })
    renderApp(<ExportMenu query={query} current="accounts" />)
    await waitFor(() => expect((screen.getByRole('button', { name: /Export CSV/ }) as HTMLButtonElement).disabled).toBe(false))
    await userEvent.click(screen.getByRole('button', { name: /Export CSV/ }))
    expect(await screen.findByText(/does not include this part of the analytics/)).toBeTruthy()
  })
})
