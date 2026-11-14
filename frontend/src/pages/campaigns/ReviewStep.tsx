import { CircleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'
import { useTemplates } from '@/pages/ai/queries'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { describeSchedule } from './labels'
import { STEPS, toPayload, type FormState, type StepKey } from './state'

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 py-2 sm:flex-row sm:gap-4">
      <dt className="text-sm text-muted-foreground sm:w-48 sm:shrink-0">{label}</dt>
      <dd className="min-w-0 text-sm break-words">{children}</dd>
    </div>
  )
}

export function ReviewStep({ form, problems, goTo }: { form: FormState; problems: Record<StepKey, string[]>; goTo: (s: StepKey) => void }) {
  const { t } = useTranslation()
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const templates = useTemplates()
  const enabled = form.targets.filter((x) => x.enabled)
  const names = (accounts.data?.items ?? []).filter((a) => form.accountIds.includes(a.id)).map(accountTitle)
  const template = templates.data?.find((x) => x.id === form.aiTemplateId)
  const bad = STEPS.filter((s) => problems[s].length > 0)
  const payload = toPayload(form)

  return (
    <div className="flex flex-col gap-4">
      {bad.length > 0 && (
        <Alert className="flex flex-col gap-1">
          <p className="flex items-center gap-1.5 font-medium">
            <CircleAlert className="size-4" />
            {t('campaignForm.fixFirst')}
          </p>
          <ul className="list-disc pl-5">
            {bad.map((s) => (
              <li key={s}>
                <button type="button" className="underline" onClick={() => goTo(s)}>
                  {t(`campaignForm.steps.${s}`)}
                </button>
                : {problems[s].map((c) => t(`campaignForm.problems.${c}`)).join('; ')}
              </li>
            ))}
          </ul>
        </Alert>
      )}
      <dl className="divide-y rounded-md border px-3">
        <Row label={t('campaignForm.name')}>{form.name || '—'}</Row>
        <Row label={t('campaignForm.targetMode')}>{t(`campaignForm.modes.${form.targetMode}`)}</Row>
        <Row label={t('campaignForm.steps.content')}>
          {form.contentMode === 'posts'
            ? t('campaignForm.reviewPosts', { count: form.posts.length })
            : `${t('campaignForm.contentAi')}: ${template?.name ?? '—'} · ${t(form.aiMode === 'auto' ? 'campaignForm.aiAuto' : 'campaignForm.aiApproval')}`}
        </Row>
        <Row label={t('campaignForm.steps.accounts')}>{names.join(', ') || '—'}</Row>
        <Row label={t('campaignForm.steps.targets')}>
          {form.targetMode === 'direct'
            ? t('campaignForm.reviewPeople', { count: form.recipientsTotal + (form.recipientsText.trim() ? form.recipientsText.split(/[\s,;]+/).filter(Boolean).length : 0) })
            : t('campaignForm.reviewTargets', { count: enabled.length, off: form.targets.length - enabled.length })}
        </Row>
        <Row label={t('campaignForm.senderTitle')}>{t(`campaignForm.senders.${form.senderMode}`)}</Row>
        <Row label={t('campaignForm.steps.schedule')}>
          {describeSchedule({ ...payload, schedule_type: form.scheduleType }, t)}
          <span className="text-muted-foreground"> · {form.timezone}</span>
        </Row>
        <Row label={t('campaignForm.pauseTitle')}>
          {form.pauseMin || form.pauseMax ? `${form.pauseMin || '…'}–${form.pauseMax || '…'} ${t('limits.sec')}` : t('campaignForm.byDefault')}
        </Row>
        <Row label={t('campaignForm.messageTitle')}>
          {[form.pin && t('campaignForm.pin'), form.silent && t('campaignForm.silent'), form.deletePrevious && t('campaignForm.deletePrevious'), form.idleActivity && t('campaignForm.activity')]
            .filter(Boolean)
            .join(', ') || '—'}
        </Row>
      </dl>
    </div>
  )
}
