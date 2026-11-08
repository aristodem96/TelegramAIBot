import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { usePremiumTerm } from './accessQueries'
import type { Account } from './state'

/** Premium of the account: whether it is on, since when, until when; the end is given here (Telegram does not tell
 * it): a number of months from when it appeared, or a date (ADR-034). */
export function PremiumTerm({ account }: { account: Account }) {
  const { t } = useTranslation()
  const term = usePremiumTerm(account.id)
  const [custom, setCustom] = useState(false)

  if (!account.is_premium) return <span className="text-muted-foreground">{t('premium.off')}</span>

  function choose(value: string) {
    if (value === 'date') return setCustom(true)
    setCustom(false)
    if (value === 'unknown') term.mutate({ until: null })
    else if (value) term.mutate({ months: Number(value) })
  }

  return (
    <div className="flex flex-col gap-1.5">
      <span>
        {account.premium_until ? t('premium.until', { date: formatDateTime(account.premium_until) }) : t('premium.untilUnknown')}
      </span>
      {account.premium_since && (
        <span className="text-xs text-muted-foreground">{t('premium.since', { date: formatDateTime(account.premium_since) })}</span>
      )}
      <div className="flex flex-wrap gap-2">
        <Select aria-label={t('premium.setTerm')} value="" onChange={(e) => choose(e.target.value)} className="h-8 w-auto text-xs" disabled={term.isPending}>
          <option value="">{t('premium.setTerm')}</option>
          {[1, 3, 6, 12].map((m) => (
            <option key={m} value={m}>
              {t('premium.months', { count: m })}
            </option>
          ))}
          <option value="date">{t('premium.pickDate')}</option>
          {account.premium_until && <option value="unknown">{t('premium.clear')}</option>}
        </Select>
        {custom && (
          <Input
            type="date"
            aria-label={t('premium.pickDate')}
            className="h-8 w-auto text-xs"
            onChange={(e) => e.target.value && term.mutate({ until: new Date(`${e.target.value}T23:59:00`).toISOString() })}
          />
        )}
      </div>
      <span className="text-xs text-muted-foreground">{account.premium_since ? t('premium.termHint') : t('premium.termHintNow')}</span>
      {term.error && <span className="text-xs text-destructive">{errorMessage(t, term.error)}</span>}
    </div>
  )
}
