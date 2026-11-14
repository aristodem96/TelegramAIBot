import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '@/App'
import { authStore, bootstrapAuth } from '@/auth/store'
import { applyLanguage } from '@/i18n'
import en from '@/i18n/locales/en.json'
import ru from '@/i18n/locales/ru.json'
import uk from '@/i18n/locales/uk.json'
import { json, mockApi } from '@/test-utils'

function at(route: string) {
  mockApi({
    'GET /api/v1/billing/plans': () => json(200, []),
    'GET /api/v1/auth/telegram/config': () => json(200, { enabled: false }),
    'POST /api/v1/auth/refresh': () => json(401, { code: 'UNAUTHORIZED', message: 'x', params: {} }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const browser = (languages: string[]) => vi.stubGlobal('navigator', { language: languages[0], languages })

beforeEach(async () => {
  authStore.reset()
  localStorage.clear()
  vi.stubGlobal('scrollTo', () => {})
  await act(() => applyLanguage('uk'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  localStorage.clear()
  await act(() => applyLanguage('en'))
})

describe('language links on the public pages', () => {
  it('are ordinary links to the same page in every language, with the current one marked', async () => {
    at('/ru/terms')
    const nav = await screen.findByRole('navigation', { name: 'Язык' })
    const links = [...nav.querySelectorAll('a')]
    expect(links.map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('hreflang')])).toEqual([
      ['uk', '/terms', 'uk'],
      ['en', '/en/terms', 'en'],
      ['ru', '/ru/terms', 'ru'],
    ])
    expect(links.filter((a) => a.getAttribute('aria-current') === 'page').map((a) => a.textContent)).toEqual(['ru'])
  })

  it('move to the other language, show its texts and remember the choice', async () => {
    at('/')
    await userEvent.click(await screen.findByRole('link', { name: 'en' }))
    expect(await screen.findByText(en.landing.hero.accent)).toBeTruthy()
    expect(localStorage.getItem('language')).toBe('en')
    expect(document.documentElement.lang).toBe('en')
  })

  it('keep the links of a page in its own language', async () => {
    at('/en/')
    expect((await screen.findAllByRole('link', { name: 'Terms of Service' }))[0].getAttribute('href')).toBe('/en/terms')
    expect(screen.getAllByRole('link', { name: 'Try it free' })[0].getAttribute('href')).toBe('/en/register')
  })
})

describe('the language hint', () => {
  it('offers the page in the browser language, in that language, and does not redirect', async () => {
    browser(['en-US'])
    at('/')
    const hint = await screen.findByRole('region', { name: 'This page is available in English' })
    expect(hint.querySelector('a')!.getAttribute('href')).toBe('/en/')
    expect(screen.getByText(uk.landing.hero.accent)).toBeTruthy() // still the Ukrainian page
  })

  it('is not shown when the browser language is the page language, or one the site does not have', async () => {
    browser(['uk-UA'])
    at('/')
    await screen.findByText(uk.landing.hero.accent)
    expect(screen.queryByRole('region')).toBeNull()
    cleanup()
    browser(['de-DE'])
    at('/ru/')
    await screen.findByText(ru.landing.hero.accent)
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('stays closed once it was closed', async () => {
    browser(['ru-RU'])
    const first = at('/en/terms')
    await userEvent.click(await screen.findByRole('button', { name: 'Закрыть' }))
    expect(screen.queryByRole('region')).toBeNull()
    expect(localStorage.getItem('language-hint-dismissed')).toBe('1')
    first.unmount()
    at('/en/privacy')
    await screen.findByRole('heading', { level: 1, name: 'Privacy Policy' })
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('is not part of the HTML a crawler gets (it appears only in the browser)', async () => {
    const { renderPage } = await import('@/entry-server')
    const out = await renderPage('ru', 'home', '/ru/', [])
    expect(out.body).not.toContain('role="region"')
    expect(out.body).not.toContain('language-hint')
  })
})

describe('the home page and a language the visitor chose', () => {
  it('sends only a visitor who chose a language themselves, only from `/`', async () => {
    localStorage.setItem('language', 'ru')
    at('/')
    await act(() => bootstrapAuth()) // the session turns out to be none
    expect(await screen.findByText(ru.landing.hero.accent)).toBeTruthy()
  })

  it('does not send a visitor who has not chosen, whatever the browser says', async () => {
    browser(['ru-RU', 'en'])
    at('/')
    expect(await screen.findByText(uk.landing.hero.accent)).toBeTruthy()
  })

  it('never moves a page that has a prefix', async () => {
    localStorage.setItem('language', 'ru')
    at('/en/')
    await screen.findByText(en.landing.hero.accent)
    await waitFor(() => expect(document.documentElement.lang).toBe('en'))
  })

  it('shows a browser that had a session the splash, not the landing page, while the session is restored', async () => {
    localStorage.setItem('session-hint', '1')
    mockApi({ 'POST /api/v1/auth/refresh': () => new Promise<Response>(() => {}) }) // never answers
    const client = new QueryClient()
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('status')).toBeTruthy()
    expect(screen.queryByText(uk.landing.hero.accent)).toBeNull()
  })
})
