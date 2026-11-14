import { ArrowLeft, Check, Loader2, Play, Save } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { DirectSection } from './DirectSection'
import { Problems } from './fields'
import { useAddRecipients, useCampaign, useControl, useSaveCampaign, useScheduleCheck, type CampaignDetail } from './queries'
import { ReviewStep } from './ReviewStep'
import { emptyForm, firstBadStep, fromCampaign, STEPS, stepProblems, toPayload, toScheduleCheck, type FormState, type StepKey } from './state'
import { AccountsStep, BasicsStep, ContentStep } from './steps1'
import { OptionsStep, ScheduleStep } from './steps2'
import { TargetsStep } from './TargetsStep'

function Wizard({ campaign }: { campaign: CampaignDetail | undefined }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { user } = useAuth()
  const [form, setForm] = useState<FormState>(() => (campaign ? fromCampaign(campaign) : emptyForm(user?.timezone ?? 'UTC')))
  const [step, setStep] = useState<StepKey>('basics')
  const [startError, setStartError] = useState<{ id: number; error: unknown } | null>(null)
  const save = useSaveCampaign(campaign?.id ?? null)
  const control = useControl()
  const addPeople = useAddRecipients()

  const set = (patch: Partial<FormState>) => setForm((current) => ({ ...current, ...patch }))
  // The server knows which accounts sit in which chats: it says how long one round over all chats takes.
  const load = useScheduleCheck(toScheduleCheck(form)).data
  const problems = stepProblems(form)
  const index = STEPS.indexOf(step)
  const last = step === 'review'
  const firstBad = firstBadStep(problems)
  const busy = save.isPending || control.isPending || addPeople.isPending

  function submit(start: boolean) {
    setStartError(null)
    save.mutate(toPayload(form), {
      onSuccess: async (saved) => {
        // The pasted people go to the list of the saved campaign; what could not be read is shown on its page.
        if (form.directEnabled && form.recipientsText.trim() !== '') {
          try {
            await addPeople.mutateAsync({ id: saved.id, text: form.recipientsText })
          } catch (error) {
            return setStartError({ id: saved.id, error })
          }
        }
        if (!start) return navigate(`/campaigns/${saved.id}`)
        control.mutate(
          { id: saved.id, action: 'start' },
          { onSuccess: () => navigate(`/campaigns/${saved.id}`), onError: (error) => setStartError({ id: saved.id, error }) },
        )
      },
    })
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <Link to={campaign ? `/campaigns/${campaign.id}` : '/campaigns'} className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {campaign ? t('campaignForm.backToCampaign') : t('campaignForm.backToList')}
        </Link>
        <h1 className="text-2xl font-semibold">{campaign ? t('campaignForm.editTitle', { name: campaign.name }) : t('campaignForm.newTitle')}</h1>
        {campaign?.status === 'active' && <p className="text-sm text-muted-foreground">{t('campaignForm.runningNote')}</p>}
      </div>

      <nav aria-label={t('campaignForm.stepsLabel')} className="flex flex-wrap gap-1">
        {STEPS.map((s, i) => {
          const done = problems[s].length === 0
          return (
            <Button key={s} type="button" size="sm" variant={s === step ? 'default' : 'outline'} aria-current={s === step ? 'step' : undefined} onClick={() => setStep(s)}>
              <span className="flex size-5 items-center justify-center rounded-full bg-background/20 text-xs">{done && s !== step && s !== 'review' ? <Check className="size-3" /> : i + 1}</span>
              {t(`campaignForm.steps.${s}`)}
            </Button>
          )
        })}
      </nav>

      <Card>
        <CardContent className="flex flex-col gap-4 pt-6">
          <h2 className="text-lg font-semibold">{t(`campaignForm.steps.${step}`)}</h2>
          {step === 'basics' && <BasicsStep form={form} set={set} />}
          {step === 'content' && <ContentStep form={form} set={set} />}
          {step === 'accounts' && <AccountsStep form={form} set={set} />}
          {step === 'targets' && (
            <>
              <DirectSection form={form} set={set} />
              <TargetsStep form={form} set={set} />
            </>
          )}
          {step === 'schedule' && <ScheduleStep form={form} set={set} load={load} />}
          {step === 'options' && <OptionsStep form={form} set={set} load={load} />}
          {step === 'review' && <ReviewStep form={form} problems={problems} goTo={setStep} />}
          {!last && <Problems codes={problems[step]} prefix="campaignForm.problems" />}
        </CardContent>
      </Card>

      {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
      {startError && (
        <Alert>
          {t('campaignForm.savedNotStarted')} {errorMessage(t, startError.error)}{' '}
          <Link to={`/campaigns/${startError.id}`} className="underline">
            {t('campaignForm.openCampaign')}
          </Link>
        </Alert>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button type="button" variant="outline" disabled={index === 0} onClick={() => setStep(STEPS[index - 1])}>
          {t('common.back')}
        </Button>
        {last ? (
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="secondary" disabled={busy || firstBad !== null} onClick={() => submit(false)}>
              {save.isPending && !control.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              {campaign ? t('common.save') : t('campaignForm.saveDraft')}
            </Button>
            {campaign?.status !== 'active' && (
              <Button type="button" disabled={busy || firstBad !== null} onClick={() => submit(true)}>
                {busy ? <Loader2 className="animate-spin" /> : <Play />}
                {t('campaignForm.saveAndStart')}
              </Button>
            )}
          </div>
        ) : (
          <Button type="button" onClick={() => setStep(STEPS[index + 1])}>
            {t('common.next')}
          </Button>
        )}
      </div>
    </div>
  )
}

export function CampaignFormPage() {
  const { t } = useTranslation()
  const raw = useParams().id
  const id = raw === undefined ? null : Number(raw)
  const campaign = useCampaign(id)
  if (id === null) return <Wizard campaign={undefined} />
  if (campaign.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }
  if (campaign.error || !campaign.data) {
    return (
      <div className="flex flex-col items-start gap-4">
        <Alert>{errorMessage(t, campaign.error)}</Alert>
        <Button asChild variant="outline">
          <Link to="/campaigns">{t('campaignForm.backToList')}</Link>
        </Button>
      </div>
    )
  }
  return <Wizard key={campaign.data.id} campaign={campaign.data} />
}
