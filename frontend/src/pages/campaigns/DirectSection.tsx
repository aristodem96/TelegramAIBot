import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'

import { Check } from './fields'
import type { StepProps } from './steps1'

/** Private messages to a list of people next to (or instead of) groups and channels (ADR-044). */
export function DirectSection({ form, set }: StepProps) {
  const { t } = useTranslation()
  return (
    <div className="mb-4 flex flex-col gap-3 rounded-lg border p-4">
      <Check
        checked={form.directEnabled}
        onChange={(v) => set({ directEnabled: v })}
        label={t('direct.enable')}
        hint={t('direct.enableHint')}
      />
      {form.directEnabled && (
        <>
          {form.contentMode === 'ai' && <Alert>{t('campaignForm.problems.DIRECT_NEEDS_POSTS')}</Alert>}
          <label className="flex flex-col gap-2 text-sm font-medium" htmlFor="c-people">
            {t('direct.listLabel')}
            <textarea
              id="c-people"
              rows={6}
              className="rounded-md border bg-background p-2 font-mono text-sm font-normal"
              placeholder={t('direct.placeholder')}
              value={form.recipientsText}
              onChange={(e) => set({ recipientsText: e.target.value })}
            />
          </label>
          <p className="text-xs text-muted-foreground">
            {form.recipientsTotal > 0 && `${t('direct.already', { count: form.recipientsTotal })} `}
            {t('direct.listHint')}
          </p>
          <p className="text-xs text-muted-foreground">{t('direct.risk')}</p>
        </>
      )}
    </div>
  )
}
