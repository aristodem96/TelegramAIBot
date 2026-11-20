import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { PremiumPage, timing } from './PremiumPage'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 200, offset: 0 })

const order = (over: Record<string, unknown> = {}) => ({
  id: 9, account_id: 1, account_name: 'Alice', status: 'ready', amount: 18999, currency: 'TRY', provider: 'smartglocal',
  supported: true, tokenize_url: 'https://provider.example/tokenize', public_token: 'tg_pub', verification_url: null,
  error_code: null, error_text: null, paid_until: null, created_at: '2026-11-15T10:00:00Z', updated_at: '2026-11-15T10:00:00Z',
  ...over,
})

beforeEach(async () => {
  authStore.reset()
  timing.between = 0
  timing.poll = 5
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

/** mockApi for the panel's own API; requests to the payment provider (a plain URL string) are answered here and recorded. */
function setup(routes: Parameters<typeof mockApi>[0], provider: (body: Record<string, unknown>) => Response) {
  const calls = mockApi({ 'GET /api/v1/accounts': () => page([account({ id: 1, first_name: 'Alice' }), account({ id: 2, first_name: 'Bob', is_premium: true })]), ...routes })
  const panel = globalThis.fetch
  const toProvider: { url: string; body: Record<string, unknown> }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    if (typeof input === 'string') {
      const body = JSON.parse(init?.body as string)
      toProvider.push({ url: input, body })
      return provider(body)
    }
    return panel(input as Request)
  })
  return { calls, toProvider }
}

describe('buying Premium from the panel', () => {
  it('asks the price, takes the card in the browser and sends the server only the token', async () => {
    let state: 'none' | 'ready' | 'paid' = 'none'
    const { calls, toProvider } = setup(
      {
        'GET /api/v1/premium/orders': () => json(200, state === 'none' ? [] : [order({ status: state === 'paid' ? 'paid' : 'ready', paid_until: '2026-12-14T11:53:09Z' })]),
        'POST /api/v1/premium/orders': () => {
          state = 'ready'
          return json(201, { orders: [order()], skipped: [], max_batch: 10 })
        },
        'POST /api/v1/premium/orders/9/pay': () => {
          state = 'paid'
          return json(200, order({ status: 'paying' }))
        },
      },
      () => new Response(JSON.stringify({ data: { token: 'tok_abcdef12' } }), { status: 200 }),
    )
    renderApp(<PremiumPage />)
    expect(await screen.findByText(/This is a subscription/)).toBeTruthy() // said before anything else
    expect(((await screen.findByLabelText(/(^|· )Bob$/)) as HTMLInputElement).disabled).toBe(true) // already has Premium
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice$/))
    await userEvent.click(screen.getByRole('button', { name: 'Get the price (1)' }))
    expect(await screen.findByText('Pay by card (1)')).toBeTruthy()
    expect(screen.getAllByText(/189[.,]99/).length).toBeGreaterThan(0)
    const pay = screen.getByRole('button', { name: /^Pay / }) as HTMLButtonElement
    expect(pay.disabled).toBe(true) // no card, no consent
    await userEvent.type(screen.getByLabelText('Card number'), '4242424242424242')
    await userEvent.type(screen.getByLabelText('Expiry'), '1299')
    await userEvent.type(screen.getByLabelText('CVC'), '123')
    await userEvent.click(screen.getByRole('checkbox', { name: /I understand this is a subscription/ }))
    expect(pay.disabled).toBe(false)
    await userEvent.click(pay)
    expect(await screen.findByText('Paid')).toBeTruthy()
    expect(toProvider).toHaveLength(1)
    expect(toProvider[0].url).toBe('https://provider.example/tokenize')
    expect(toProvider[0].body).toMatchObject({ card: { number: '4242424242424242', security_code: '123' } })
    const toPanel = calls.filter((r) => r.method === 'POST')
    for (const request of toPanel) expect(await request.clone().text()).not.toContain('4242') // the card never goes to our server
    const payRequest = toPanel.find((r) => r.url.endsWith('/9/pay'))!
    expect(await payRequest.json()).toEqual({ token: 'tok_abcdef12' })
    await waitFor(() => expect(screen.queryByLabelText('Card number')).toBeNull()) // the card is dropped after the payment
  })

  it('stops with a clear message and charges nothing when the provider refuses the card', async () => {
    const { calls } = setup(
      {
        'GET /api/v1/premium/orders': () => json(200, [order()]),
      },
      () => new Response(JSON.stringify({ error: 'declined' }), { status: 400 }),
    )
    renderApp(<PremiumPage />)
    await userEvent.type(await screen.findByLabelText('Card number'), '4242424242424242')
    await userEvent.type(screen.getByLabelText('Expiry'), '1299')
    await userEvent.type(screen.getByLabelText('CVC'), '123')
    await userEvent.click(screen.getByRole('checkbox', { name: /I understand this is a subscription/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Pay / }))
    expect(await screen.findByText(/did not accept the card/)).toBeTruthy()
    expect(calls.some((r) => r.method === 'POST')).toBe(false) // nothing reached the server
  })

  it('shows the bank link for 3-D Secure and checks again after the user confirmed', async () => {
    let checked = false
    const { calls } = setup(
      {
        'GET /api/v1/premium/orders': () =>
          json(200, [order({ status: checked ? 'checking' : 'verification', verification_url: 'https://bank.example/3ds', tokenize_url: null, public_token: null })]),
        'POST /api/v1/premium/orders/9/check': () => {
          checked = true
          return json(200, order({ status: 'checking' }))
        },
      },
      () => new Response('{}'),
    )
    renderApp(<PremiumPage />)
    const link = await screen.findByRole('link', { name: 'Open the payment page' })
    expect(link.getAttribute('href')).toBe('https://bank.example/3ds')
    await userEvent.click(screen.getByRole('button', { name: 'I confirmed' }))
    await waitFor(() => expect(calls.some((r) => r.url.endsWith('/9/check'))).toBe(true))
    expect(await screen.findByText('Checking Premium')).toBeTruthy()
  })

  it('explains an account the card form does not support and a failed purchase', async () => {
    setup(
      {
        'GET /api/v1/premium/orders': () =>
          json(200, [order({ id: 4, status: 'failed', error_code: 'UNSUPPORTED_PROVIDER', error_text: 'stripe', supported: false, tokenize_url: null, public_token: null })]),
      },
      () => new Response('{}'),
    )
    renderApp(<PremiumPage />)
    expect(await screen.findByText(/not available for this account yet/)).toBeTruthy()
    expect(screen.queryByLabelText('Card number')).toBeNull() // nothing to pay
  })

  it('reports the server refusing to start', async () => {
    setup(
      {
        'GET /api/v1/premium/orders': () => json(200, []),
        'POST /api/v1/premium/orders': () => failure(422, 'TOO_MANY_ACCOUNTS', { max: 10 }),
      },
      () => new Response('{}'),
    )
    renderApp(<PremiumPage />)
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice$/))
    await userEvent.click(screen.getByRole('button', { name: 'Get the price (1)' }))
    expect(await screen.findByText(/Up to 10 accounts at a time/)).toBeTruthy()
  })
})

describe('the monthly renewal (ADR-056)', () => {
  it('offers to switch it off for a paid order that still renews, and says when it is off', async () => {
    const calls = mockApi({
      'GET /api/v1/premium/orders': () =>
        json(200, [
          order({ id: 7, status: 'paid', paid_until: '2026-12-16T10:00:00Z', renewal: null }),
          order({ id: 8, account_id: 2, status: 'paid', paid_until: '2026-12-16T10:00:00Z', renewal: 'stopped' }),
        ]),
      'POST /api/v1/premium/orders/7/stop-renewal': () => json(200, order({ id: 7, status: 'paid', renewal: 'stopping' })),
      'GET /api/v1/accounts': () => json(200, { items: [], total: 0, limit: 200, offset: 0 }),
    })
    renderApp(<PremiumPage />)
    expect(await screen.findByText(/Auto-renewal is on/)).toBeTruthy()
    expect(screen.getByText(/Auto-renewal is off/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Switch auto-renewal off' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/premium/orders/7/stop-renewal'))).toBe(true))
  })
})
