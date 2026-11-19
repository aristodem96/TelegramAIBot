import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import { AppShell } from '@/components/AppShell'
import { SubscriptionBanner } from '@/components/SubscriptionBanner'
import i18n from '@/i18n'
import { ProblemsCard } from '@/pages/analytics/ProblemsCard'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { BillingPage } from './BillingPage'

const DAY = 86_400_000
const inDays = (n: number) => new Date(Date.now() + n * DAY).toISOString()

const plan = (over: Record<string, unknown> = {}) => ({
  code: 'start', name: 'Start', price_usdt: 15, period_days: 30, max_accounts: 3, max_chats_per_account: 50,
  max_publications_per_day: 300, max_ai_generations: 100, max_active_campaigns: 3, analytics: 'basic', ...over,
}) // fmt: skip

const PLANS = [
  plan(),
  plan({ code: 'pro', name: 'Pro', price_usdt: 39, max_accounts: 15, max_active_campaigns: 20, analytics: 'full' }),
  plan({ code: 'business', name: 'Business', price_usdt: 99, max_accounts: 50, max_active_campaigns: null, analytics: 'full_export', catalog: true }),
]

const sub = (over: Record<string, unknown> = {}) => ({
  plan: PLANS[0], state: 'active', started_at: inDays(-10), active_until: inDays(20), grace_until: inDays(23),
  limits: [
    { kind: 'accounts', limit: 3, used: 4, over: true },
    { kind: 'chats_per_account', limit: 50, used: 10, over: false },
    { kind: 'publications_per_day', limit: 300, used: 300, over: false },
    { kind: 'ai_generations', limit: 100, used: 5, over: false },
    { kind: 'active_campaigns', limit: null, used: 2, over: false },
  ],
  ...over,
}) // fmt: skip

const payment = (over: Record<string, unknown> = {}) => ({
  id: 7, plan_code: 'pro', plan_name: 'Pro', amount: 39, currency: 'USDT', status: 'pending',
  pay_url: 'https://t.me/CryptoBot?start=IV7', expires_at: inDays(0.04), paid_at: null, applied_until: null,
  credited_days: null, created_at: new Date().toISOString(), ...over,
}) // fmt: skip

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('billing page', () => {
  it('shows the plan, the usage and the plans to choose from', async () => {
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub()),
      'GET /api/v1/billing/plans': () => json(200, PLANS),
      'GET /api/v1/billing/payments': () => json(200, []),
    })
    renderApp(<BillingPage />)
    expect(await screen.findByText('Start plan')).toBeTruthy()
    expect(screen.getByText('Active')).toBeTruthy()
    expect(screen.getByText('4 / 3')).toBeTruthy() // over the limit
    expect(screen.getByText('More than the plan allows: what exists keeps working, nothing new can be added.')).toBeTruthy()
    expect(screen.getByText('2 / unlimited')).toBeTruthy()
    expect(await screen.findByText('Your plan')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Extend' })).toBeTruthy() // the current plan
    expect(screen.getAllByRole('button', { name: 'Switch to this plan' })).toHaveLength(2)
    expect(screen.getByText('No payments yet.')).toBeTruthy()
    expect(screen.getAllByText('Catalog of groups and folders')).toHaveLength(3) // a row on every plan card
    expect(screen.getAllByText('No')).toHaveLength(2) // only Business opens it
  })

  it('creates an invoice, opens it and follows the payment until it is paid', async () => {
    const open = vi.fn()
    vi.stubGlobal('open', open)
    let status = 'pending'
    const calls = mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub({ state: 'trial', plan: PLANS[0] })),
      'GET /api/v1/billing/plans': () => json(200, PLANS),
      'GET /api/v1/billing/payments': () => json(200, []),
      'POST /api/v1/billing/checkout': () => json(201, payment()),
      'GET /api/v1/billing/payments/7': () =>
        json(200, payment({ status, applied_until: status === 'paid' ? inDays(30) : null })),
    })
    renderApp(<BillingPage />)
    const pro = (await screen.findByText('Pro')).closest('div[class*="rounded-xl"]') as HTMLElement
    await userEvent.click(within(pro).getByRole('button', { name: 'Pay' }))
    expect(await screen.findByText(/Waiting for the payment in @CryptoBot/)).toBeTruthy()
    const checkout = calls.find((c) => c.url.endsWith('/billing/checkout'))
    expect(await checkout?.json()).toEqual({ plan_code: 'pro', method: 'cryptobot', days: 30 }) // no card prices: no choice
    expect(open).toHaveBeenCalledWith('https://t.me/CryptoBot?start=IV7', '_blank', 'noopener')
    expect(screen.getByRole('link', { name: /Open @CryptoBot/ }).getAttribute('href')).toBe('https://t.me/CryptoBot?start=IV7')
  })

  it('offers card payment through Payou and opens its page without telling Payou where the user came from', async () => {
    const open = vi.fn()
    vi.stubGlobal('open', open)
    const card = { provider: 'payou', method: 'Insi_MoneyUAH', amount: 1899, currency: 'UAH', pay_url: 'https://payou.pro/sci/v1/?order_id=TB9' }
    const withCard = PLANS.map((p) =>
      p.code === 'pro'
        ? { ...p, card_methods: [{ code: 'Insi_MoneyUAH', currency: 'UAH', amount: 1899 }, { code: 'card_ru_rand_card', currency: 'RUB', amount: 3890 }] }
        : p,
    )
    const calls = mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub({ state: 'trial' })),
      'GET /api/v1/billing/plans': () => json(200, withCard),
      'GET /api/v1/billing/payments': () => json(200, []),
      'POST /api/v1/billing/checkout': () => json(201, payment({ id: 9, ...card })),
      'GET /api/v1/billing/payments/9': () => json(200, payment({ id: 9, ...card })),
    })
    renderApp(<BillingPage />)
    expect(await screen.findByText(/or by card: 1.899 ₴ · 3.890 ₽/)).toBeTruthy()
    const pro = (await screen.findByText('Pro')).closest('div[class*="rounded-xl"]') as HTMLElement
    await userEvent.click(within(pro).getByRole('button', { name: 'Pay' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Payments are not refunded once the subscription is activated.')).toBeTruthy()
    await userEvent.click(within(dialog).getByRole('button', { name: /Ukrainian bank card/ }))
    expect(await screen.findByText(/Waiting for the transfer to be confirmed/)).toBeTruthy()
    const checkout = calls.find((c) => c.url.endsWith('/billing/checkout'))
    expect(await checkout?.json()).toEqual({ plan_code: 'pro', method: 'Insi_MoneyUAH', days: 30 })
    // Payou turns away a request that says it came from our site: no Referer, as from a rel="noreferrer" link
    expect(open).toHaveBeenCalledWith(card.pay_url, '_blank', 'noopener,noreferrer')
    const link = screen.getByRole('link', { name: /Open the payment page/ }) // in case the browser blocked the tab
    expect([link.getAttribute('href'), link.getAttribute('rel')]).toEqual([card.pay_url, 'noreferrer'])
    expect(screen.getByText(/but only once/)).toBeTruthy()
  })

  it('coming back from Payou shows the open card order', async () => {
    const card = { provider: 'payou', method: 'Insi_MoneyUAH', amount: 1899, currency: 'UAH', pay_url: 'https://payou.pro/sci/v1/?order_id=TB9' }
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub()),
      'GET /api/v1/billing/plans': () => json(200, PLANS),
      'GET /api/v1/billing/payments': () => json(200, [payment({ id: 9, ...card })]),
      'GET /api/v1/billing/payments/9': () => json(200, payment({ id: 9, ...card, status: 'paid', applied_until: inDays(30) })),
    })
    renderApp(<BillingPage />, '/?payment=success')
    expect(await screen.findByText(/The plan switches on as soon as the payment is confirmed/)).toBeTruthy()
    expect(await screen.findByText(/Paid\. The subscription is valid until/)).toBeTruthy()
  })

  it('sells a plan for a year: the term picker changes prices and the checkout', async () => {
    vi.stubGlobal('open', vi.fn())
    const terms = (month: number, year: number, week?: number) => [
      ...(week ? [{ days: 7, price_usdt: week, card_methods: [] }] : []),
      { days: 30, price_usdt: month, card_methods: [] },
      { days: 365, price_usdt: year, card_methods: [] },
    ]
    const withTerms = PLANS.map((p) =>
      p.code === 'start' ? { ...p, terms: terms(15, 120) } : p.code === 'pro' ? { ...p, terms: terms(39, 290, 15) } : { ...p, terms: terms(99, 690, 35) },
    )
    const calls = mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub({ state: 'trial' })),
      'GET /api/v1/billing/plans': () => json(200, withTerms),
      'GET /api/v1/billing/payments': () => json(200, []),
      'POST /api/v1/billing/checkout': () => json(201, payment({ amount: 290, days: 365 })),
      'GET /api/v1/billing/payments/7': () => json(200, payment({ amount: 290, days: 365 })),
    })
    renderApp(<BillingPage />)
    await userEvent.click(await screen.findByRole('radio', { name: /Year/ }))
    const pro = screen.getByText('Pro').closest('div[class*="rounded-xl"]') as HTMLElement
    expect(within(pro).getByText('$290 / 365 days')).toBeTruthy()
    expect(within(pro).getByText('≈ $24.17 a month')).toBeTruthy()
    await userEvent.click(within(pro).getByRole('button', { name: 'Pay' }))
    const checkout = calls.find((c) => c.url.endsWith('/billing/checkout'))
    await waitFor(async () => expect(await checkout?.clone().json()).toEqual({ plan_code: 'pro', method: 'cryptobot', days: 365 }))
    await userEvent.click(screen.getByRole('radio', { name: /7 days/ }))
    const start = screen.getAllByText('Start').at(-1)?.closest('div[class*="rounded-xl"]') as HTMLElement // the plan card
    expect(within(start).getByText('Not sold for 7 days.')).toBeTruthy() // a week of Start is not sold
    expect((within(start).getByRole('button', { name: /Pay|Extend|Switch/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows a paid payment and an expired invoice', async () => {
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub()),
      'GET /api/v1/billing/plans': () => json(200, PLANS),
      'GET /api/v1/billing/payments': () =>
        json(200, [payment({ id: 8, status: 'paid', applied_until: inDays(30) }), payment({ id: 7, status: 'expired' })]),
    })
    renderApp(<BillingPage />)
    expect(await screen.findByText('Payment history')).toBeTruthy()
    expect(await screen.findByText('Paid')).toBeTruthy()
    expect(screen.getByText('Expired')).toBeTruthy()
  })

  it('says why paying is impossible', async () => {
    mockApi({
      'GET /api/v1/billing/subscription': () => json(200, sub({ state: 'expired' })),
      'GET /api/v1/billing/plans': () => json(200, PLANS),
      'GET /api/v1/billing/payments': () => json(200, []),
      'POST /api/v1/billing/checkout': () => failure(409, 'PAYMENTS_UNAVAILABLE'),
    })
    renderApp(<BillingPage />)
    expect(await screen.findByText(/Campaigns and interaction groups are paused/)).toBeTruthy()
    await userEvent.click((await screen.findAllByRole('button', { name: 'Pay' }))[0])
    expect(await screen.findByText('Payments are temporarily unavailable. Try again later.')).toBeTruthy()
  })
})

describe('subscription banner', () => {
  const banner = async (s: Record<string, unknown>, route = '/campaigns') => {
    mockApi({ 'GET /api/v1/billing/subscription': () => json(200, sub(s)) })
    renderApp(<SubscriptionBanner />, route)
  }

  it('counts down a trial', async () => {
    await banner({ state: 'trial', active_until: inDays(1.5) })
    expect(await screen.findByText('Trial: 2 days left.')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Choose a plan' }).getAttribute('href')).toBe('/billing')
  })

  it('warns when a paid plan is about to end, in grace and after the end', async () => {
    await banner({ state: 'active', active_until: inDays(2) })
    expect(await screen.findByText('The subscription ends soon: 2 days left.')).toBeTruthy()
  })

  it('is loud in grace and when ended', async () => {
    await banner({ state: 'grace', active_until: inDays(-1) })
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText(/The subscription has ended\. Pay for it/)).toBeTruthy()
  })

  it('stays quiet for a healthy subscription and on the billing page', async () => {
    await banner({ state: 'active', active_until: inDays(20) })
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
    expect(screen.queryByRole('link', { name: 'Choose a plan' })).toBeNull()
  })

  it('does not repeat itself on /billing', async () => {
    const calls = mockApi({ 'GET /api/v1/billing/subscription': () => json(200, sub({ state: 'expired', active_until: inDays(-9) })) })
    renderApp(<SubscriptionBanner />, '/billing')
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    await act(async () => {})
    expect(screen.queryByRole('link', { name: 'Choose a plan' })).toBeNull()
  })
})

describe('menu and problems', () => {
  it('has an active "Subscription" item in the menu', async () => {
    mockApi({
      'POST /api/v1/auth/refresh': () =>
        json(200, {
          access_token: 't', token_type: 'bearer', expires_in: 900,
          user: { id: 1, email: 'a@x.io', username: null, role: 'user', timezone: 'UTC', auto_leave_forbidden_chats: false, terms_accepted_at: null, last_login_at: null, created_at: '2026-10-01T09:00:00Z' },
        }), // fmt: skip
      'GET /api/v1/problems/summary': () => json(200, { critical: 0, serious: 0, warning: 0, total: 0 }),
      'GET /api/v1/billing/subscription': () => json(200, sub()),
    })
    await bootstrapAuth()
    renderApp(<AppShell />)
    const link = await screen.findAllByRole('link', { name: 'Subscription' })
    expect(link[0].getAttribute('href')).toBe('/billing')
  })

  it('lists subscription problems with their own texts and a link to the page', async () => {
    const problem = (over: Record<string, unknown>) => ({
      id: 1, type: 'subscription_expired', severity: 'critical', account_id: null, account_name: null, chat_id: null,
      chat_title: null, campaign_id: null, campaign_name: null, details: null, opened_at: new Date().toISOString(), ...over,
    }) // fmt: skip
    mockApi({
      'GET /api/v1/problems': () =>
        json(200, [
          problem({}),
          problem({ id: 2, type: 'subscription_expiring', severity: 'warning', details: { state: 'active', trial: false, days: 2 } }),
          problem({ id: 3, type: 'subscription_expiring', severity: 'warning', details: { state: 'active', trial: true, days: 1 } }),
          problem({ id: 4, type: 'plan_limit', severity: 'warning', details: { kind: 'ai_generations', limit: 100, used: 100 } }),
        ]),
    })
    renderApp(<ProblemsCard keep={(path) => path} />)
    expect(await screen.findByText('The subscription has ended: campaigns and interaction groups are paused')).toBeTruthy()
    expect(screen.getByText('The subscription ends soon (days left: 2)')).toBeTruthy()
    expect(screen.getByText('The trial ends soon (days left: 1)')).toBeTruthy()
    expect(screen.getByText('Plan limit used up: AI requests in 30 days (100 of 100)')).toBeTruthy()
    expect(screen.getAllByRole('link', { name: 'Subscription' })[0].getAttribute('href')).toBe('/billing')
  })
})
