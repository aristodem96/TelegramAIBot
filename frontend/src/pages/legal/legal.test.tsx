import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import App from '@/App'
import { json, mockApi } from '@/test-utils'
import { CONTACT_EMAIL, LEGAL } from './texts'

// A visitor who is not logged in: the documents must open without a sign-in.
vi.mock('@/auth/store', async (original) => ({
  ...(await original<object>()),
  useAuth: () => ({ status: 'anonymous', user: null }),
}))

function at(route: string) {
  mockApi({ 'GET /api/v1/billing/plans': () => json(200, []), 'GET /api/v1/auth/telegram/config': () => json(200, { enabled: false }) })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('legal pages', () => {
  it('opens the terms for a visitor, with the contact address', async () => {
    at('/en/terms')
    expect(await screen.findByRole('heading', { level: 1, name: 'Terms of Service' })).toBeTruthy()
    expect(screen.getAllByRole('link', { name: CONTACT_EMAIL })[0].getAttribute('href')).toBe(`mailto:${CONTACT_EMAIL}`)
    expect(screen.queryByText('Sign in to your workspace')).toBeNull()
  })

  it('opens the privacy policy for a visitor', async () => {
    at('/en/privacy')
    expect(await screen.findByRole('heading', { level: 1, name: 'Privacy Policy' })).toBeTruthy()
  })

  it('links the documents from the landing page', async () => {
    at('/en/')
    expect((await screen.findAllByRole('link', { name: 'Terms of Service' }))[0].getAttribute('href')).toBe('/en/terms')
    expect(screen.getAllByRole('link', { name: 'Privacy Policy' })[0].getAttribute('href')).toBe('/en/privacy')
  })

  it('links the documents from the terms checkbox of the registration form', async () => {
    at('/en/register')
    expect((await screen.findByRole('link', { name: 'terms of service' })).getAttribute('href')).toBe('/en/terms')
    expect(screen.getByRole('link', { name: 'privacy policy' }).getAttribute('href')).toBe('/en/privacy')
  })

  it('has the same sections in every language', () => {
    const shape = (lang: keyof typeof LEGAL) =>
      Object.values(LEGAL[lang]).map((doc) => doc.sections.map((s) => s.p.length))
    expect(shape('en')).toEqual(shape('uk'))
    expect(shape('ru')).toEqual(shape('uk'))
  })
})
