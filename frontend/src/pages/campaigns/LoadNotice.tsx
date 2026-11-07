import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'

import { formatDuration } from './labels'
import type { ScheduleCheck } from './queries'

/** Whether the schedule leaves the busiest account enough time per run. When it does not, saving is blocked. */
export function LoadNotice({ check }: { check: ScheduleCheck | undefined }) {
  const { t } = useTranslation()
  if (!check || !check.repeating || check.sends_per_account === 0) return null
  const values = {
    account: check.account_name ?? '—',
    sends: check.sends_per_account,
    pause: formatDuration(t, check.pause_seconds),
    required: formatDuration(t, check.required_seconds),
    current: check.current_seconds === null ? '—' : formatDuration(t, check.current_seconds),
  }
  if (!check.ok) return <Alert>{t('campaignForm.loadTooDense', values)}</Alert>
  return <p className="text-xs text-muted-foreground">{t('campaignForm.loadOk', values)}</p>
}
