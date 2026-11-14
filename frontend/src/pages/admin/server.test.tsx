import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { ServerPage } from './ServerPage'

const GB = 1024 ** 3
const status = (over: Record<string, unknown> = {}) => ({
  taken_at: '2026-11-15T12:00:00Z', verdict: 'ok', reasons: [],
  disk: { total: 100 * GB, used: 40 * GB, percent: 40 }, memory: { total: 8 * GB, used: 3 * GB, percent: 37.5 },
  swap: { total: 2 * GB, used: 0, percent: 0 }, load: { load1: 0.3, load5: 0.4, load15: 0.5, cpus: 2, per_cpu: 0.25 },
  uptime_seconds: 10 * 86400, database_bytes: 2 * GB, database_tables: [{ name: 'publications', bytes: GB }], redis_bytes: 50 * 1024 ** 2,
  accounts_total: 12, accounts_active: 9, forecast: { bytes_per_day: 0.5 * GB, days_left: 120 }, samples_since: '2026-11-10T12:00:00Z',
  series: [
    { at: '2026-11-14T12:00:00Z', disk_percent: 39, mem_percent: 35, load_per_cpu: 0.2, db_bytes: GB, accounts_active: 9 },
    { at: '2026-11-15T12:00:00Z', disk_percent: 40, mem_percent: 37.5, load_per_cpu: 0.25, db_bytes: 2 * GB, accounts_active: 9 },
  ],
  thresholds: { disk_warn: 80, disk_critical: 90, memory_warn: 80, memory_critical: 92, load_warn: 1, load_critical: 2, forecast_warn_days: 30, forecast_critical_days: 10 },
  alerts_enabled: true, ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('the server tab', () => {
  it('shows free disk, memory and load, a healthy verdict and that alerts are on', async () => {
    mockApi({ 'GET /api/v1/admin/server': () => json(200, status()) })
    renderApp(<ServerPage />)
    expect(await screen.findByText('The server has headroom')).toBeTruthy()
    expect(screen.getByText('60 GB free of 100 GB (40% used)')).toBeTruthy()
    expect(screen.getByText('3 GB used of 8 GB (38%)')).toBeTruthy()
    expect(screen.getByText('0.25 per core (2 cores)')).toBeTruthy()
    expect(screen.getByText(/fills up in about 120 days/)).toBeTruthy()
    expect(screen.getByText('Serves accounts: 9 of 12')).toBeTruthy()
    expect(screen.getByText('Telegram alerts are on')).toBeTruthy()
    expect(screen.getByRole('progressbar', { name: 'Disk' }).getAttribute('aria-valuenow')).toBe('40')
  })

  it('says it is time to expand, why, and what to add', async () => {
    mockApi({
      'GET /api/v1/admin/server': () =>
        json(200, status({
          verdict: 'warn',
          disk: { total: 100 * GB, used: 85 * GB, percent: 85 },
          reasons: [{ metric: 'disk', level: 'warn', value: 85, limit: 80 }, { metric: 'forecast', level: 'warn', value: 20, limit: 30 }],
          forecast: { bytes_per_day: GB, days_left: 20 },
          alerts_enabled: false,
        })),
    })
    renderApp(<ServerPage />)
    expect(await screen.findByText('Time to plan a bigger server')).toBeTruthy()
    expect(screen.getByText(/The disk is 85% full \(threshold 80%\)/)).toBeTruthy()
    expect(screen.getByText(/The disk fills up in about 20 days/)).toBeTruthy()
    expect(screen.getByText(/Add disk space or clear what is not needed/)).toBeTruthy()
    expect(screen.getByText('Telegram alerts are not set up')).toBeTruthy()
    expect(screen.getByText(/ALERT_BOT_TOKEN/)).toBeTruthy() // how to turn the notifications on
  })

  it('reads a longer period of the trend on request and copes with a host that cannot be read', async () => {
    const calls = mockApi({ 'GET /api/v1/admin/server': () => json(200, status({ memory: null, swap: null, load: null, forecast: null, series: [], samples_since: null })) })
    renderApp(<ServerPage />)
    expect(await screen.findByText('A forecast appears once a few hours of history have gathered.')).toBeTruthy()
    expect(screen.getAllByText('Not available: the server is not Linux.')).toHaveLength(2)
    const group = screen.getByRole('group', { name: 'Period' })
    await userEvent.click(within(group).getByRole('button', { name: '30 d' }))
    await screen.findAllByText(/No snapshots yet/)
    expect(calls.some((c) => c.url.includes('days=30'))).toBe(true)
  })
})
