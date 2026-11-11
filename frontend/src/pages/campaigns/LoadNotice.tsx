import { useTranslation } from 'react-i18next'

import { formatDuration } from './labels'
import type { ScheduleCheck } from './queries'

/** How long one round over all chats takes for the busiest account (pause and hourly / daily limits). Only shown:
 *  runs that come more often skip the chats still waiting for their previous post (ADR-040). */
export function LoadNotice({ check, continuous = false }: { check: ScheduleCheck | undefined; continuous?: boolean }) {
  const { t } = useTranslation()
  if (!check || !check.repeating || check.sends_per_account === 0) return null
  const values = {
    account: check.account_name ?? '—',
    sends: check.sends_per_account,
    pause: formatDuration(t, check.pause_seconds),
    required: formatDuration(t, check.required_seconds),
    gap: check.current_seconds === null ? '—' : formatDuration(t, check.current_seconds),
  }
  return <p className="text-xs text-muted-foreground">{t(continuous ? 'campaignForm.loadContinuous' : 'campaignForm.loadOk', values)}</p>
}
