import type { TFunction } from 'i18next'

import i18n from '@/i18n'

import type { PublicationRow, PublicationStatus } from './queries'

export const STATUSES: PublicationStatus[] = ['sent', 'failed', 'skipped', 'retry', 'pending']

export const statusVariant: Record<PublicationStatus, 'success' | 'danger' | 'muted' | 'warning' | 'default'> = {
  sent: 'success',
  failed: 'danger',
  skipped: 'muted',
  retry: 'warning',
  pending: 'default',
}

export type PeriodKey = 'all' | 'day' | 'week' | 'month'
export const PERIODS: PeriodKey[] = ['all', 'day', 'week', 'month']
const PERIOD_HOURS: Record<Exclude<PeriodKey, 'all'>, number> = { day: 24, week: 24 * 7, month: 24 * 30 }

/** Start of the chosen period as an ISO instant (the API filters on the planned / retry time). */
export function periodStart(period: PeriodKey, now: Date = new Date()): string | undefined {
  if (period === 'all') return undefined
  return new Date(now.getTime() - PERIOD_HOURS[period] * 3600_000).toISOString()
}

/** Plain-language reason for a failed / skipped / delayed send. Codes we do not know show the raw Telegram text. */
export function explainError(t: TFunction, code: string, text: string | null): string {
  const key = `pubError.${code}`
  if (i18n.exists(key)) return t(key)
  return text ? t('history.unknownError', { code, text }) : t('history.unknownErrorShort', { code })
}

/** The time that matters for a row: when it was sent, else when it is (was) planned or will be retried. */
export const rowTime = (r: Pick<PublicationRow, 'sent_at' | 'scheduled_at'>) => r.sent_at ?? r.scheduled_at

export const postName = (r: Pick<PublicationRow, 'post_title' | 'post_preview'>) =>
  r.post_title || r.post_preview.split('\n')[0].slice(0, 60)

/** A short name of the reason for the filter list: the first sentence of its explanation, else the bare code. */
export function errorLabel(t: TFunction, code: string): string {
  const key = `pubError.${code}`
  return i18n.exists(key) ? t(key).split(/[.!]\s/)[0].replace(/\.$/, '').slice(0, 80) : code
}
