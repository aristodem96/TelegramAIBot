import { useTranslation } from 'react-i18next'

import { formatDuration } from './labels'
import type { ScheduleCheck } from './queries'

/** The busiest account sends slower than asked because of its hourly limit (ADR-040). */
export const limitedByHour = (check: ScheduleCheck | undefined): check is ScheduleCheck =>
  !!check && check.limit_per_hour > 0 && check.pause_seconds > check.wanted_seconds

/** How long one round over all chats takes for the busiest account (pause and hourly / daily limits), and what slows
 *  it down. Only shown: runs never pile sends up, chats still waiting are not added again (ADR-040). */
export function LoadNotice({ check, continuous = false }: { check: ScheduleCheck | undefined; continuous?: boolean }) {
  const { t } = useTranslation()
  if (!check || !check.repeating || check.sends_per_account === 0) return null
  const values = {
    account: check.account_name ?? '—',
    sends: check.sends_per_account,
    pause: formatDuration(t, check.pause_seconds),
    wanted: formatDuration(t, check.wanted_seconds),
    required: formatDuration(t, check.required_seconds),
    gap: check.current_seconds === null ? '—' : formatDuration(t, check.current_seconds),
    period: formatDuration(t, Math.max(check.required_seconds, check.current_seconds ?? 0)),
    perHour: check.limit_per_hour,
    perDay: check.limit_per_day,
  }
  const overDay = check.limit_per_day > 0 && check.sends_per_account > check.limit_per_day
  return (
    <div className="flex flex-col gap-1 text-xs text-muted-foreground">
      <p>{t(continuous ? 'campaignForm.loadContinuous' : 'campaignForm.loadOk', values)}</p>
      {limitedByHour(check) && <p>{t('campaignForm.loadLimitedHour', values)}</p>}
      {overDay && <p>{t('campaignForm.loadOverDay', values)}</p>}
    </div>
  )
}
