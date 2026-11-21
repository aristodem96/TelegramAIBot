import { useQueryClient } from '@tanstack/react-query'
import { Ban, DoorOpen, EyeOff, Info, Loader2, OctagonAlert, TriangleAlert, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { formatRelative, formatDateTime } from '@/lib/format'
import { useJobs } from '@/lib/jobs'
import { LeaveDialog } from '@/pages/chats/LeaveDialog'
import { useChatAction } from '@/pages/chats/queries'

import { Section } from './common'
import { useDismissProblem, useProblems, type Problem, type ProblemSeverity } from './problems'

const BILLING_TYPES = new Set<string>(['subscription_expired', 'subscription_expiring', 'plan_limit'])

const SEVERITY = {
  critical: { variant: 'danger', Icon: OctagonAlert },
  serious: { variant: 'warning', Icon: TriangleAlert },
  warning: { variant: 'muted', Icon: Info },
} as const satisfies Record<ProblemSeverity, { variant: 'danger' | 'warning' | 'muted'; Icon: typeof Info }>

/** Where to look at the cause: the page of the account / campaign / group the problem is about. */
function target(p: Problem, keep: (path: string) => string): { to: string; label: string } | null {
  if (p.campaign_id && p.campaign_name) return { to: keep(`/analytics/campaigns/${p.campaign_id}`), label: p.campaign_name }
  if (p.account_id && p.account_name) return { to: keep(`/analytics/accounts/${p.account_id}`), label: p.account_name }
  if (BILLING_TYPES.has(p.type)) return { to: '/billing', label: '' }
  return null
}

/** "Subscription ends" reads differently for a trial, a paid plan and the grace period. */
const textKey = (p: Problem) =>
  p.type === 'subscription_expiring' ? `subscription_expiring_${details(p).trial ? 'trial' : details(p).state}` : p.type

const details = (p: Problem) => (p.details ?? {}) as Record<string, unknown>

/** The "Problems" block: everything that needs attention, the most critical first. Problems close by themselves. */
export function ProblemsCard({ keep }: { keep: (path: string) => string }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const problems = useProblems()
  const action = useChatAction()
  const dismiss = useDismissProblem()
  const [leaving, setLeaving] = useState<{ account_id: number; chat_id: number }[] | null>(null)
  // Leaving runs in the background: the problem says so until the job is over, then the list is read again (the
  // server closes the problem when the account has left, or excluded the group if Telegram refused).
  const [inProgress, setInProgress] = useState<Set<number>>(new Set())
  const [leavingProblem, setLeavingProblem] = useState<number | null>(null)
  const items = problems.data ?? []

  const refresh = () => client.invalidateQueries({ queryKey: ['problems'] })
  const jobs = useJobs(() => {
    void refresh().then(() => setInProgress(new Set()))
  })
  const pairOf = (p: Problem) => ({ account_id: p.account_id as number, chat_id: p.chat_id as number })
  const canAct = (p: Problem) => (p.type === 'chat_access_lost' || p.type === 'chat_media_forbidden') && p.account_id && p.chat_id

  return (
    <Section title={t('problems.title')} hint={t('problems.hint')}>
      {problems.error && <Alert>{errorMessage(t, problems.error)}</Alert>}
      {action.error && <Alert>{errorMessage(t, action.error)}</Alert>}
      {dismiss.error && <Alert>{errorMessage(t, dismiss.error)}</Alert>}
      {items.length > 1 && (
        <div className="flex justify-end">
          <Button size="sm" variant="ghost" disabled={dismiss.isPending} onClick={() => dismiss.mutate('all')}>
            <EyeOff />
            {t('problems.hideAll')}
          </Button>
        </div>
      )}
      {problems.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('problems.none')}</p>
      ) : (
        <ul className="flex flex-col divide-y">
          {items.map((p) => {
            const { variant, Icon } = SEVERITY[p.severity]
            const link = target(p, keep)
            return (
              <li key={p.id} className="flex flex-col gap-2 py-3">
                <div className="flex flex-wrap items-start gap-2">
                  <Badge variant={variant}>
                    <Icon className="size-3.5" aria-hidden />
                    {t(`problems.severity.${p.severity}`)}
                  </Badge>
                  <div className="min-w-0 flex-1 text-sm">
                    <p className="font-medium">
                      {t(`problems.type.${textKey(p)}`, {
                        account: p.account_name ?? '',
                        chat: p.chat_title ?? '',
                        campaign: p.campaign_name ?? '',
                        count: Number(details(p).count ?? 0),
                        days: Number(details(p).days ?? 0),
                        until: details(p).until ? formatDateTime(String(details(p).until)) : '',
                        used: Number(details(p).used ?? 0),
                        limit: Number(details(p).limit ?? 0),
                        kind: details(p).kind ? t(`billing.limit.${details(p).kind}`) : '',
                      })}
                    </p>
                    <p className="text-muted-foreground">{t(`problems.advice.${textKey(p)}`)}</p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t('problems.since', { time: formatRelative(p.opened_at) })}
                      {link && (
                        <>
                          {' · '}
                          <Link to={link.to} className="text-primary hover:underline">
                            {link.label || t('nav.billing')}
                          </Link>
                        </>
                      )}
                    </p>
                  </div>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="size-7 shrink-0 text-muted-foreground"
                    disabled={dismiss.isPending}
                    onClick={() => dismiss.mutate(p.id)}
                    title={t('problems.hideHint')}
                    aria-label={t('problems.hide')}
                  >
                    <X />
                  </Button>
                </div>
                {inProgress.has(p.id) && (
                  <p role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Loader2 className="size-3.5 animate-spin" />
                    {t('problems.leaving')}
                  </p>
                )}
                {canAct(p) && !inProgress.has(p.id) && (
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" variant="outline" disabled={action.isPending}
                      onClick={() => action.mutate({ action: 'exclude', items: [pairOf(p)], reason: t('problems.excludeReason') }, { onSuccess: refresh })}>
                      <Ban />
                      {t('analytics.errors.exclude')}
                    </Button>
                    {p.type === 'chat_access_lost' && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setLeaving([pairOf(p)])
                          setLeavingProblem(p.id)
                        }}
                      >
                        <DoorOpen />
                        {t('analytics.errors.leave')}
                      </Button>
                    )}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {leaving && (
        <LeaveDialog
          open
          items={leaving}
          onOpenChange={(o) => !o && setLeaving(null)}
          onDone={(result) => {
            if (leavingProblem !== null && result.jobs.length > 0) {
              setInProgress((s) => new Set(s).add(leavingProblem))
              jobs.start(result.jobs)
            } else {
              void refresh()
            }
          }}
        />
      )}
    </Section>
  )
}
