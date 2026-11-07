import type { TFunction } from 'i18next'

import { formatDateTime } from '@/lib/format'

import { splitInterval } from './state'

export type ScheduleLike = {
  schedule_type?: 'once' | 'interval' | 'cron' | null
  run_at?: string | null
  interval_minutes?: number | null
  cron?: string | null
  timezone?: string | null
  starts_at?: string | null
  ends_at?: string | null
}

/** "Every 2 hours, from … to …" — the schedule in words, in the interface language. */
export function describeSchedule(s: ScheduleLike, t: TFunction): string {
  let main: string
  if (s.schedule_type === 'interval') {
    const { value, unit } = splitInterval(s.interval_minutes ?? null)
    main = t(`campaignView.every.${unit}`, { count: Number(value) })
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
