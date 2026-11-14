import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'

import type { StepProps } from './steps1'

/** The "Private messages" mode of a campaign: the list of people instead of chats (ADR-044). */
export function DirectSection({ form, set }: StepProps) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">{t('direct.modeHint')}</p>
      {form.contentMode === 'ai' && <Alert>{t('campaignForm.problems.DIRECT_NEEDS_POSTS')}</Alert>}
      <label className="flex flex-col gap-2 text-sm font-medium" htmlFor="c-people">
        {t('direct.listLabel')}
        <textarea
          id="c-people"
          rows={8}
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
    </div>
  )
}
