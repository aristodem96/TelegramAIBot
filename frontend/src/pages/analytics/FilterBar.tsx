import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'

import { PRESETS, type PremiumFilter, type usePeriod } from './period'

/** One row above everything it scopes: period presets (+ custom days) and the Premium / regular accounts filter. */
export function FilterBar({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const { state, update } = period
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
            value={state.from}
            onChange={(e) => update({ from: e.target.value })}
          />
          <span aria-hidden>—</span>
          <Input
            type="date"
            className="h-9 w-40"
            aria-label={t('analytics.period.to')}
            value={state.to}
            onChange={(e) => update({ to: e.target.value })}
          />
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
