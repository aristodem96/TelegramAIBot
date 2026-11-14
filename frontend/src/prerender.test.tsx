import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, screen } from '@testing-library/react'
import { hydrateRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '@/App'
import { authStore } from '@/auth/store'
import { applyLanguage } from '@/i18n'
import en from '@/i18n/locales/en.json'
import ru from '@/i18n/locales/ru.json'
import { PLANS_KEY } from '@/pages/billing/queries'
import { json, mockApi } from '@/test-utils'

import { PUBLIC_PAGES, SEO_LANGS, pagePath, renderPage } from './entry-server'

const plan = (over: Record<string, unknown> = {}) => ({
  code: 'start', name: 'Start', price_usdt: 15, period_days: 30, max_accounts: 3, max_chats_per_account: 50,
  max_publications_per_day: 300, max_ai_generations: 100, max_active_campaigns: null, analytics: 'basic', ...over,
}) // fmt: skip
const PLANS = [plan(), plan({ code: 'pro', name: 'Pro', price_usdt: 39 })]

afterEach(async () => {
  cleanup()
  window.history.pushState({}, '', '/')
  await act(() => applyLanguage('en'))
})

describe('the prerendered pages', () => {
  it('make 15 pages (5 pages x 3 languages), each with an h1, its language and the full text', async () => {
    for (const lang of SEO_LANGS) {
      for (const page of PUBLIC_PAGES) {
        const url = pagePath(lang, page)
        const out = await renderPage(lang, page, url, PLANS)
        expect(out.body.match(/<h1[\s>]/g), url).toHaveLength(1)
        expect(out.head, url).toContain(`<title data-seo>`)
        expect(out.key).toBe(`${page}:${lang}`)
        expect(out.body.length, url).toBeGreaterThan(1500)
      }
    }
  })

  it('speak the language of the address and carry the tariffs in the markup', async () => {
    const home = await renderPage('ru', 'home', '/ru/', PLANS)
    expect(home.body).toContain(ru.landing.hero.accent)
    expect(home.body).not.toContain(en.landing.hero.accent)
    expect(home.body).toMatch(/\$<!-- -->39/) // a price that came from the API, in the HTML a crawler reads
    const terms = await renderPage('en', 'terms', '/en/terms', PLANS)
    expect(terms.body).toContain('Terms of Service')
    expect(terms.head).toContain('hreflang="x-default"')
  })

  it('refuse an address that is not the page they were asked for', async () => {
    await expect(renderPage('ru', 'home', '/en/', PLANS)).rejects.toThrow()
  })

  it('are hydrated without a mismatch, and the prices are then fetched again from the API', async () => {
    const served = await renderPage('en', 'home', '/en/', PLANS) // the tariffs of the build
    const mismatches: unknown[] = []
    vi.spyOn(console, 'error').mockImplementation((...args) => mismatches.push(args))
    // The API now answers with another price: the page must show it after hydration, quietly.
    const calls = mockApi({ 'GET /api/v1/billing/plans': () => json(200, [plan(), plan({ code: 'pro', name: 'Pro', price_usdt: 45 })]) })
    window.history.pushState({}, '', '/en/')
    authStore.reset()
    const container = document.createElement('div')
    container.innerHTML = served.body
    document.body.append(container)

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(PLANS_KEY, PLANS) // what main.tsx reads out of the page
    await act(async () => {
      hydrateRoot(
        container,
        <QueryClientProvider client={client}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </QueryClientProvider>,
        { onRecoverableError: (error) => mismatches.push(error) },
      )
    })
    expect(await screen.findByText('$45')).toBeTruthy() // the fresh price
    expect(screen.queryByText('$39')).toBeNull()
    expect(calls.some((c) => c.url.endsWith('/api/v1/billing/plans'))).toBe(true)
    expect(mismatches).toEqual([])
    vi.restoreAllMocks()
    container.remove()
  })
})
