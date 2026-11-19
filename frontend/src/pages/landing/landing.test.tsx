import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import App from '@/App'
import en from '@/i18n/locales/en.json'
import ru from '@/i18n/locales/ru.json'
import uk from '@/i18n/locales/uk.json'
import { json, mockApi, renderApp } from '@/test-utils'
import { LandingPage } from './LandingPage'

// The visitor is not logged in: `/` is the landing page, other pages send them to the login page.
vi.mock('@/auth/store', async (original) => ({
  ...(await original<object>()),
  useAuth: () => ({ status: 'anonymous', user: null }),
}))

const plan = (over: Record<string, unknown> = {}) => ({
  code: 'start', name: 'Start', price_usdt: 15, period_days: 30, max_accounts: 3, max_chats_per_account: 50,
  max_publications_per_day: 300, max_ai_generations: 100, max_active_campaigns: null, analytics: 'basic', ...over,
}) // fmt: skip
const PLANS = [
  plan(),
  plan({ code: 'pro', name: 'Pro', price_usdt: 39, max_accounts: 15, analytics: 'full' }),
  plan({ code: 'business', name: 'Business', price_usdt: 99, max_accounts: 50, analytics: 'full_export', catalog: true }),
]

describe('landing page', () => {
  it('sells the service and shows the tariffs from the public API', async () => {
    mockApi({ 'GET /api/v1/billing/plans': () => json(200, PLANS) })
    renderApp(<LandingPage />)
    expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
    expect(await screen.findByText('$39')).toBeTruthy()
    expect(screen.getByText('Accounts: 15')).toBeTruthy()
    expect(screen.getAllByText('Active campaigns: unlimited')).toHaveLength(3)
    expect(within(document.getElementById('pricing')!).getAllByText('Catalog of groups and folders')).toHaveLength(1) // only Business
    expect(screen.getByText('Popular')).toBeTruthy() // the Pro plan is highlighted
    expect(screen.getAllByRole('link', { name: /Try it free/ }).length).toBeGreaterThanOrEqual(1)
    expect(document.querySelectorAll('details')).toHaveLength(13)
    // the cloud is the main difference from desktop software: its own section with the comparison, and the first questions
    const cloud = document.getElementById('cloud')!
    expect(within(cloud).getByText('Runs in the cloud — manage it from any device')).toBeTruthy()
    expect(within(cloud).getAllByRole('listitem')).toHaveLength(5)
    expect(within(cloud).getByText('Everything keeps working')).toBeTruthy()
    expect(document.querySelector('details summary')!.textContent).toMatch(/install anything or keep my computer on/)
    expect(document.getElementById('premium')).toBeTruthy() // Telegram Premium from the panel
    expect(screen.getByText('We never see or store the card')).toBeTruthy()
    expect(document.getElementById('why')!.querySelectorAll('h3')).toHaveLength(8) // the advantages
  })

  it('hides the tariffs when they cannot be loaded', async () => {
    mockApi({ 'GET /api/v1/billing/plans': () => json(500, { code: 'X', message: 'x', params: {} }) })
    renderApp(<LandingPage />)
    await waitFor(() => expect(document.getElementById('pricing')).toBeNull())
  })

  it('has the same texts in every language', () => {
    const keys = (node: unknown, prefix = ''): string[] =>
      typeof node === 'object' && node !== null
        ? Object.entries(node).flatMap(([k, v]) => keys(v, `${prefix}${k}.`))
        : [prefix]
    expect(keys(en.landing)).toEqual(keys(uk.landing))
    expect(keys(ru.landing)).toEqual(keys(uk.landing))
  })
})

describe('route "/" for a visitor', () => {
  function at(route: string) {
    mockApi({ 'GET /api/v1/billing/plans': () => json(200, PLANS), 'GET /api/v1/auth/telegram/config': () => json(200, { enabled: false }) })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('shows the landing page in the language of the address', async () => {
    at('/en/')
    expect(await screen.findByText(en.landing.hero.accent)).toBeTruthy()
  })

  it('shows the Ukrainian landing page at `/` and the Russian one at `/ru/`, whatever the browser says', async () => {
    at('/')
    expect(await screen.findByText(uk.landing.hero.accent)).toBeTruthy()
    cleanup()
    at('/ru/')
    expect(await screen.findByText(ru.landing.hero.accent)).toBeTruthy()
  })

  it('still sends other pages to the login page', async () => {
    at('/campaigns')
    expect(await screen.findByText('Sign in to your workspace')).toBeTruthy()
    expect(screen.queryByText(en.landing.hero.accent)).toBeNull()
  })
})
