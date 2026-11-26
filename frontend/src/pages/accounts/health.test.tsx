import { act, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { HealthCard } from './Health'
import { FrozenNotice } from './StatusBadges'
import type { Account } from './state'

const counts = (all: number, reply = 0) => ({ message: all - reply, comment: 0, direct: 0, reply, all })

const health = (line: Record<string, unknown>) => ({
  rating: 64,
  trend: null,
  risk: 0.36,
  zone: 'risk',
  reasons: [],
  history: [],
  updated_at: '2026-11-26T09:40:00Z',
  pace: {},
  pace_moves: {},
  today: {},
  advice: [],
  model: { version: 'expert-1', learned: false, incidents_learned: 0, incidents_needed: 30, snapshots_labelled: 0 },
  sent: { '1h': counts(8, 2), '24h': counts(31), '7d': counts(120) },
  line,
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  await act(() => i18n.changeLanguage('uk'))
})

describe('the sends counter on the health card (ADR-064)', () => {
  it('shows the last hour, day and week next to the service line for accounts of this age', async () => {
    mockApi({
      'GET /api/v1/accounts/7/health': () =>
        json(200, health({ '24h': { status: 'found', line: 20, age: '30-90' }, '1h': { status: 'not_reached', line: 10, age: '30-90' } })),
    })
    renderApp(<HealthCard accountId={7} />)
    const total = (await screen.findByText('Total')).closest('tr')!
    expect(within(total).getByText('/ 20').closest('td')!.className).toContain('text-destructive') // 31 a day is over 20
    expect(within(total).getByText('/ 10').closest('td')!.className).not.toContain('text-destructive') // 8 an hour is not
    expect(within(screen.getByText('Auto-replies').closest('tr')!).getByText('2')).toBeTruthy()
    expect(screen.getByText(/accounts aged “30–90 days”: 10 per hour, 20 per day/)).toBeTruthy()
  })

  it('says when there is no line yet', async () => {
    mockApi({ 'GET /api/v1/accounts/7/health': () => json(200, health({ '24h': { status: 'few_data', line: null, age: '0-7' } })) })
    renderApp(<HealthCard accountId={7} />)
    expect(await screen.findByText(/No service line for accounts of this age yet/)).toBeTruthy()
  })
})

describe('a frozen account (ADR-065)', () => {
  it('says when it is deleted and links the appeal, on the card and in the advice', async () => {
    const account = {
      status: 'paused',
      last_error: 'FROZEN',
      frozen_since: '2026-11-26T07:00:00Z',
      frozen_until: '2026-12-26T07:00:00Z',
      freeze_appeal_url: 'https://t.me/spambot?start=appeal',
    } as unknown as Account
    renderApp(<FrozenNotice account={account} />)
    expect(screen.getByText('The account is frozen by Telegram')).toBeTruthy()
    expect(screen.getByText(/It will be deleted .* unless the appeal is won\./)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Appeal in Telegram' }).getAttribute('href')).toBe('https://t.me/spambot?start=appeal')
    expect(screen.getByText(/press “Refresh data”/)).toBeTruthy()
  })

  it('shows nothing for an account that is not frozen', () => {
    const { container } = renderApp(<FrozenNotice account={{ status: 'paused', last_error: 'PEER_FLOOD' } as unknown as Account} />)
    expect(container.textContent).toBe('')
  })

  it('gives the freeze as the first advice of the health card', async () => {
    mockApi({
      'GET /api/v1/accounts/7/health': () =>
        json(200, {
          ...health({}),
          advice: [{ code: 'frozen', until: '2026-12-26T07:00:00Z', appeal_url: 'https://t.me/sb' }],
        }),
    })
    renderApp(<HealthCard accountId={7} />)
    expect(await screen.findByText(/Telegram froze the account: nothing will be sent from it\. It will be deleted/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Appeal in Telegram' }).getAttribute('href')).toBe('https://t.me/sb')
  })
})
