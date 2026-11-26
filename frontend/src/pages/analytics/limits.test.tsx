import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { authStore } from '@/auth/store'
import { formatDay } from '@/lib/format'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { ActivityChart } from './ActivityChart'
import { AnalyticsPage } from './AnalyticsPage'
import { IncidentsCard } from './IncidentsCard'
import type { AccountActivity, Incident, Limits } from './queries'

const periodOut = { date_from: '2026-11-01T00:00:00Z', date_to: '2026-11-04T00:00:00Z', bucket: 'day' as const, timezone: 'UTC' }
const none = { message: 0, comment: 0, direct: 0, join: 0, leave: 0, dialog: 0, reply: 0 }
const point = (t: string, over: Partial<typeof none> = {}) => ({ t, ...none, ...over })

const incident = (over: Partial<Incident> = {}): Incident => ({
  at: '2026-11-02T09:00:00Z',
  kind: 'peer_flood',
  during: 'direct',
  code: 'PEER_FLOOD',
  seconds: 86400,
  repeats: 1,
  before_10m: { ...none, direct: 3 },
  before_1h: { ...none, direct: 12 },
  before_6h: { ...none, direct: 30, message: 4 },
  before_24h: { ...none, direct: 41, message: 4 },
  before_7d: { ...none, direct: 77, message: 9 },
  peak_1h: 14,
  run_actions: 34,
  run_minutes: 95,
  hours_since_previous: null,
  account_age_days: 12,
  ...over,
})

const activity = (): AccountActivity => ({
  period: periodOut,
  series: [point('2026-11-01', { message: 5 }), point('2026-11-02', { direct: 41, message: 4 }), point('2026-11-03')],
  markers: [{ t: '2026-11-02', kind: 'peer_flood' }],
  incidents: [incident()],
  totals: { ...none, message: 9, direct: 41 },
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  await act(() => i18n.changeLanguage('uk'))
})

describe('activity chart', () => {
  it('names every kind of action and incident in its legend, not by colour alone', () => {
    renderApp(<ActivityChart data={activity()} />)
    const actions = screen.getByRole('list', { name: 'Legend' })
    for (const name of ['Group posts', 'Comments', 'Private messages', 'Joins', 'Leaves', 'Account dialogs']) {
      expect(within(actions).getByText(name)).toBeTruthy()
    }
    expect(within(screen.getByRole('list', { name: 'Telegram restrictions' })).getByText('PeerFlood (spam limit)')).toBeTruthy()
  })

  it('has the same numbers in a table, with the incident at its day', async () => {
    renderApp(<ActivityChart data={activity()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Table' }))
    const row = screen.getByText(formatDay('2026-11-02')).closest('tr')!
    expect(within(row).getByText('41')).toBeTruthy()
    expect(within(row).getByText('PeerFlood (spam limit)')).toBeTruthy()
  })

  it('says so when there is nothing in the period', () => {
    renderApp(<ActivityChart data={{ ...activity(), series: [point('2026-11-01')], markers: [], incidents: [] }} />)
    expect(screen.getByText('No actions or restrictions in this period')).toBeTruthy()
  })
})

describe('incidents', () => {
  it('shows what was done before each restriction and how long it ran', () => {
    renderApp(<IncidentsCard incidents={[incident()]} />)
    expect(screen.getByText('while: private messages · wait 24 h · 1 more within half an hour')).toBeTruthy()
    expect(screen.getByText('34 actions in 1 h 35 min')).toBeTruthy()
    expect(screen.getByText('first in a month')).toBeTruthy()
    const cell = screen.getByText('41').closest('td')!
    expect(within(cell).getByText('Private messages')).toBeTruthy()
  })

  it('says there were none', () => {
    renderApp(<IncidentsCard incidents={[]} />)
    expect(screen.getByText('No restrictions in this period.')).toBeTruthy()
  })
})

describe('limits tab', () => {
  const spread = (median: number, max: number) => ({ min: 1, p25: 2, median, p75: max - 1, max })
  const limits = (over: Partial<Limits> = {}): Limits => ({
    period: periodOut,
    accounts: 4,
    incidents: 7,
    kinds: [{ kind: 'peer_flood', incidents: 7, accounts: 3, before_24h: { direct: spread(40, 60), message: spread(8, 15) } }],
    days: [
      { action: 'direct', ok: { days: 30, spread: spread(18, 25) }, trouble: { days: 7, spread: spread(40, 60) } },
      { action: 'join', ok: { days: 5, spread: spread(10, 20) }, trouble: { days: 0, spread: null } },
    ],
    lines: [],
    ...over,
  })

  function setup(body: Limits) {
    mockApi({ 'GET /api/v1/analytics/limits': () => json(200, body) })
    renderApp(
      <Routes>
        <Route path="analytics/:tab" element={<AnalyticsPage />} />
      </Routes>,
      '/analytics/limits',
    )
  }

  it('shows the typical amounts before each kind of restriction and a day with trouble against a quiet one', async () => {
    setup(limits())
    expect(await screen.findByText('7 cases on 3 accounts')).toBeTruthy()
    expect(screen.queryByText('Few cases: this is not a pattern yet.')).toBeNull()
    expect(screen.getByText('Day with a restriction (7)')).toBeTruthy()
    expect(screen.getByText('Day without restrictions (30)')).toBeTruthy()
    expect(screen.getByText('Day with a restriction (0)')).toBeTruthy()
  })

  it('warns that a few cases are not a pattern', async () => {
    setup(limits({ incidents: 2, kinds: [{ kind: 'flood_wait', incidents: 2, accounts: 1, before_24h: {} }] }))
    expect(await screen.findByText('Few cases: this is not a pattern yet.')).toBeTruthy()
    expect(screen.getByText(/did nothing before these cases/)).toBeTruthy()
  })

  it('does not invent a pattern when there were no restrictions', async () => {
    setup(limits({ incidents: 0, kinds: [], days: [] }))
    expect(await screen.findByText(/No restrictions in this period \(4 accounts\)/)).toBeTruthy()
    expect(screen.getByText('The accounts did nothing in this period.')).toBeTruthy()
  })

  const bucket = (low: number, high: number | null, windows: number, incidents: number, risk: number) => ({
    low,
    high,
    windows,
    incidents,
    risk,
    enough: windows >= 48,
  })
  const line = (over: Partial<Limits['lines'][number]> = {}): Limits['lines'][number] => ({
    kind: 'all',
    window: '24h',
    age: 'all',
    incident: 'all',
    status: 'found',
    line: 20,
    base_risk: 0.01,
    accounts: 12,
    incidents: 9,
    buckets: [bucket(0, 0, 900, 1, 0.001), bucket(1, 5, 400, 1, 0.01), bucket(6, 10, 300, 1, 0.012), bucket(11, 20, 200, 2, 0.015), bucket(21, 30, 120, 5, 0.09)],
    ...over,
  })

  it('shows the line before a block and lets one pick the window', async () => {
    setup(
      limits({
        lines: [
          line(),
          line({ window: '1h', status: 'few_data', line: null, base_risk: null, incidents: 3 }),
          line({ incident: 'frozen', line: 10, base_risk: 0.002, buckets: [bucket(1, 5, 400, 0, 0.002), bucket(6, 10, 300, 1, 0.003), bucket(11, 20, 200, 4, 0.04)] }),
        ],
      }),
    )
    expect(await screen.findByText('Up to 20 sends per day the risk stayed near 1%; above it, it rises to 9%.')).toBeTruthy()
    expect(screen.getByLabelText('21–30: 9%, above the line')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('What counts as a block'), 'frozen')
    expect(screen.getByText('Up to 10 sends per day the risk stayed near 0.2%; above it, it rises to 4%.')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('What counts as a block'), 'all')
    await userEvent.selectOptions(screen.getByLabelText('Window'), '1h')
    expect(screen.getByText('Too few blocks to see a line yet (3 of the 5 needed).')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Account age'), '0-7')
    expect(screen.getByText('No accounts of this kind in the period.')).toBeTruthy()
  })
})
