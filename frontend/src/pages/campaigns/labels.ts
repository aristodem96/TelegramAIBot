import type { TFunction } from 'i18next'

import { formatDateTime } from '@/lib/format'

import { splitInterval } from './state'

export type ScheduleLike = {
  schedule_type?: 'once' | 'interval' | 'cron' | 'continuous' | null
  run_at?: string | null
  interval_seconds?: number | null
  cron?: string | null
  timezone?: string | null
  starts_at?: string | null
  ends_at?: string | null
  pause_min_seconds?: number | null
  pause_max_seconds?: number | null
}

/** "Every 2 hours, from … to …" — the schedule in words, in the interface language. */
export function describeSchedule(s: ScheduleLike, t: TFunction): string {
  let main: string
  if (s.schedule_type === 'interval') {
    const { value, unit } = splitInterval(s.interval_seconds ?? null)
    main = t(`campaignView.every.${unit}`, { count: Number(value) })
  } else if (s.schedule_type === 'continuous') {
    const lo = s.pause_min_seconds ?? s.pause_max_seconds
    const hi = s.pause_max_seconds ?? s.pause_min_seconds
    const pace = lo && hi && lo !== hi ? `${formatDuration(t, lo)}–${formatDuration(t, hi)}` : lo ? formatDuration(t, lo) : null
    main = t('campaignView.continuous', {
      gap: formatDuration(t, s.interval_seconds ?? 0),
      pace: pace ?? t('campaignView.paceDefault'),
    })
  } else if (s.schedule_type === 'cron') {
    main = t('campaignView.cronAt', { cron: s.cron ?? '', timezone: s.timezone ?? 'UTC' })
  } else {
    main = s.run_at ? t('campaignView.onceAt', { time: formatDateTime(s.run_at) }) : t('campaignView.onceNow')
  }
  const range =
    s.schedule_type !== 'once' && (s.starts_at || s.ends_at)
      ? ` · ${[s.starts_at && t('campaignView.from', { time: formatDateTime(s.starts_at) }), s.ends_at && t('campaignView.until', { time: formatDateTime(s.ends_at) })].filter(Boolean).join(' ')}`
      : ''
  return main + range
}

export const statusVariant = { draft: 'muted', active: 'success', paused: 'warning', finished: 'default' } as const

/** "2 h 5 min", "45 s": a number of seconds in words of the interface language. */
export function formatDuration(t: TFunction, total: number): string {
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const parts = [
    hours > 0 && t('campaignForm.dur.hours', { count: hours }),
    minutes > 0 && t('campaignForm.dur.minutes', { count: minutes }),
    (seconds > 0 || total === 0) && t('campaignForm.dur.seconds', { count: seconds }),
  ].filter(Boolean)
  return parts.join(' ')
}
