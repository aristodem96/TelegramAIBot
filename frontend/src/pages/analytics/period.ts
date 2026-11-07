import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'

import { useAuth } from '@/auth/store'

export type Preset = 'today' | '7d' | '30d' | 'custom'
export const PRESETS: Preset[] = ['today', '7d', '30d', 'custom']
export type PremiumFilter = '' | 'true' | 'false'

export type PeriodState = { preset: Preset; from: string; to: string; premium: PremiumFilter }

const DAY = /^\d{4}-\d{2}-\d{2}$/

/** Today's date (`YYYY-MM-DD`) in the user's time zone: the statistics are cut by the days of that zone, not the browser's. */
export function todayIn(timeZone: string, now: Date = new Date()): string {
  try {
    return new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)
  } catch {
    return now.toISOString().slice(0, 10)
  }
}

export function addDays(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

/** The API reads a time without a zone in the user's zone, so a plain local midnight is exactly what we need. */
export function rangeFor(state: PeriodState, timeZone: string, now: Date = new Date()): { date_from: string; date_to: string } {
  const today = todayIn(timeZone, now)
  let from = today
  let to = today
  if (state.preset === '7d') from = addDays(today, -6)
  else if (state.preset === '30d') from = addDays(today, -29)
  else if (state.preset === 'custom') {
    from = DAY.test(state.from) ? state.from : today
    to = DAY.test(state.to) ? state.to : from
    if (to < from) to = from
  }
  return { date_from: `${from}T00:00:00`, date_to: `${addDays(to, 1)}T00:00:00` }
}

function readState(params: URLSearchParams): PeriodState {
  const preset = params.get('period')
  const premium = params.get('premium')
  return {
    preset: PRESETS.includes(preset as Preset) ? (preset as Preset) : '7d',
    from: params.get('from') ?? '',
    to: params.get('to') ?? '',
    premium: premium === 'true' || premium === 'false' ? premium : '',
  }
}

export type StatsQuery = { date_from: string; date_to: string; premium?: boolean }

/** The period and Premium filter live in the URL, so they follow the user from tab to tab and survive a reload. */
export function usePeriod() {
  const { user } = useAuth()
  const timeZone = user?.timezone ?? 'UTC'
  const [params, setParams] = useSearchParams()
  const state = readState(params)
  const range = rangeFor(state, timeZone)
  const query: StatsQuery = useMemo(
    () => ({ ...range, premium: state.premium === '' ? undefined : state.premium === 'true' }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [range.date_from, range.date_to, state.premium],
  )

  function update(patch: Partial<PeriodState>) {
    const next = { ...state, ...patch }
    const out = new URLSearchParams(params)
    out.set('period', next.preset)
    for (const [key, value] of [['from', next.from], ['to', next.to], ['premium', next.premium]] as const) {
      if (value) out.set(key, value)
      else out.delete(key)
    }
    if (next.preset !== 'custom') {
      out.delete('from')
      out.delete('to')
    }
    setParams(out, { replace: true })
  }

  /** A link to another analytics page that keeps the chosen period and filter. */
  const keep = (path: string) => {
    const keys = ['period', 'from', 'to', 'premium']
    const out = new URLSearchParams()
    keys.forEach((k) => params.get(k) && out.set(k, params.get(k) as string))
    const qs = out.toString()
    return qs ? `${path}?${qs}` : path
  }

  return { state, query, update, keep, timeZone }
}
