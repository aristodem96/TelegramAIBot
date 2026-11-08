import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'

import { BASIC_DAYS, useAnalyticsLevel } from './level'
import { addDays, PRESETS, type PremiumFilter, type usePeriod } from './period'

/** One row above everything it scopes: period presets (+ custom days) and the Premium / regular accounts filter. */
export function FilterBar({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const { state, update } = period
  const basic = useAnalyticsLevel() === 'basic'
  // The basic level looks at most 30 days at a time: the pickers stop there (the server refuses a longer period).
  const maxTo = basic && state.from ? addDays(state.from, BASIC_DAYS - 1) : undefined
  const minFrom = basic && state.to ? addDays(state.to, -(BASIC_DAYS - 1)) : undefined
  return (
    <div className="flex flex-wrap items-end gap-3" role="group" aria-label={t('analytics.filters')}>
      <div className="flex flex-wrap gap-2" role="group" aria-label={t('analytics.period.label')}>
        {PRESETS.map((p) => (
          <Button
            key={p}
            size="sm"
            variant={state.preset === p ? 'default' : 'outline'}
            aria-pressed={state.preset === p}
            onClick={() => update({ preset: p })}
          >
            {t(`analytics.period.${p}`)}
          </Button>
        ))}
      </div>
      {state.preset === 'custom' && (
        <div className="flex flex-wrap items-center gap-2">
          <Input
            type="date"
            className="h-9 w-40"
            aria-label={t('analytics.period.from')}
            min={minFrom}
            value={state.from}
            onChange={(e) => update({ from: e.target.value })}
          />
          <span aria-hidden>—</span>
          <Input
            type="date"
            className="h-9 w-40"
            aria-label={t('analytics.period.to')}
            max={maxTo}
            value={state.to}
            onChange={(e) => update({ to: e.target.value })}
          />
          {basic && (
            <Link to="/billing" className="text-xs text-muted-foreground hover:text-foreground hover:underline">
              {t('analytics.locked.period', { days: BASIC_DAYS })}
            </Link>
          )}
        </div>
      )}
      <Select
        className="h-9 w-auto"
        aria-label={t('analytics.premium.label')}
        value={state.premium}
        onChange={(e) => update({ premium: e.target.value as PremiumFilter })}
      >
        <option value="">{t('analytics.premium.all')}</option>
        <option value="true">{t('analytics.premium.premium')}</option>
        <option value="false">{t('analytics.premium.regular')}</option>
      </Select>
    </div>
  )
}
