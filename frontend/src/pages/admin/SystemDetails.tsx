import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatDateTime } from '@/lib/format'

import { type QueueJob, useConnectedAccounts, useQueueJobs } from './queries'

const STATE_BADGE = { running: 'success', waiting: 'warning', scheduled: 'muted' } as const

/** The worker function as people say it: "Sending a message", "Chats sync" ... (unknown ones as they are). */
function useJobName() {
  const { t } = useTranslation()
  return (name: string) => t(`admin.system.fn.${name}`, { defaultValue: name })
}

function Owner({ userId, owner }: { userId: number | null; owner: string | null }) {
  const { t } = useTranslation()
  if (userId == null) return null
  return (
    <Link to={`/admin/users/${userId}`} className="text-muted-foreground hover:underline">
      {owner ?? t('admin.system.user', { id: userId })}
    </Link>
  )
}

function Status({ pending, error, empty, emptyText }: { pending: boolean; error: boolean; empty: boolean; emptyText: string }) {
  const { t } = useTranslation()
  if (pending) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  if (error) return <Alert>{t('admin.system.redisDown')}</Alert>
  return empty ? <p className="text-sm text-muted-foreground">{emptyText}</p> : null
}

/** The worker process of a job / an account, when the accounts are spread over several (ADR-068). */
function ProcessBadge({ process, processes }: { process: number; processes: number }) {
  const { t } = useTranslation()
  if (processes < 2) return null
  return <Badge variant="muted">{t('admin.system.process', { n: process + 1 })}</Badge>
}

function JobRow({ job, processes }: { job: QueueJob; processes: number }) {
  const { t } = useTranslation()
  const jobName = useJobName()
  const when =
    job.state === 'scheduled'
      ? t('admin.system.at', { time: formatDateTime(job.run_at) })
      : t('admin.system.since', { time: formatDateTime(job.enqueued_at ?? job.run_at) })
  return (
    <li className="flex flex-col gap-1 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{jobName(job.function)}</span>
        <Badge variant={STATE_BADGE[job.state]}>{t(`admin.system.state.${job.state}`)}</Badge>
        <ProcessBadge process={job.process} processes={processes} />
        {job.tries != null && job.tries > 1 && (
          <span className="text-xs text-muted-foreground">{t('admin.system.try', { n: job.tries })}</span>
        )}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
        {job.account_id != null && (
          <Link to={`/admin/moderation/accounts/${job.account_id}`} className="hover:underline">
            {job.account_name ?? t('admin.system.accountGone', { id: job.account_id })}
          </Link>
        )}
        <Owner userId={job.user_id} owner={job.owner} />
        <span className="text-muted-foreground">{when}</span>
      </div>
      <p className="font-mono text-xs break-all text-muted-foreground">
        {job.function}({job.args.join(', ')})
      </p>
    </li>
  )
}

type DialogProps = { open: boolean; onOpenChange: (open: boolean) => void; processes?: number }

export function QueueDialog({ open, onOpenChange, processes = 1 }: DialogProps) {
  const { t } = useTranslation()
  const q = useQueueJobs(open)
  const data = q.data
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('admin.system.queueTitle')}</DialogTitle>
          <DialogDescription>{t('admin.system.queueHint')}</DialogDescription>
        </DialogHeader>
        <Status
          pending={q.isPending}
          error={q.isError || (data != null && data.total == null)}
          empty={data?.jobs.length === 0}
          emptyText={t('admin.system.queueEmpty')}
        />
        {data && data.jobs.length > 0 && (
          <>
            <ul className="flex flex-col divide-y">
              {data.jobs.map((job) => (
                <JobRow key={job.id} job={job} processes={processes} />
              ))}
            </ul>
            {data.total != null && data.total > data.jobs.length && (
              <p className="text-xs text-muted-foreground">
                {t('admin.system.shown', { count: data.jobs.length, total: data.total })}
              </p>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

export function ClientsDialog({ open, onOpenChange, processes = 1 }: DialogProps) {
  const { t } = useTranslation()
  const jobName = useJobName()
  const q = useConnectedAccounts(open)
  const data = q.data
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('admin.system.clientsTitle')}</DialogTitle>
          <DialogDescription>{t('admin.system.clientsHint')}</DialogDescription>
        </DialogHeader>
        <Status
          pending={q.isPending}
          error={q.isError || (data != null && data.total == null)}
          empty={data?.accounts.length === 0}
          emptyText={t('admin.system.clientsEmpty')}
        />
        {data && data.accounts.length > 0 && (
          <ul className="flex flex-col divide-y">
            {data.accounts.map((a) => (
              <li key={a.account_id} className="flex flex-col gap-1 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  {a.name != null ? (
                    <Link to={`/admin/moderation/accounts/${a.account_id}`} className="font-medium hover:underline">
                      {a.name}
                    </Link>
                  ) : (
                    <span className="font-medium">{t('admin.system.accountGone', { id: a.account_id })}</span>
                  )}
                  {a.is_premium && <Badge>Premium</Badge>}
                  <ProcessBadge process={a.process} processes={processes} />
                  {a.status && a.status !== 'active' && (
                    <Badge variant="warning">{t(`status.${a.status}`, { defaultValue: a.status })}</Badge>
                  )}
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
                  {(a.phone || a.username) && (
                    <span className="text-muted-foreground">{[a.phone, a.username && `@${a.username}`].filter(Boolean).join(' · ')}</span>
                  )}
                  <Owner userId={a.user_id} owner={a.owner} />
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-sm">
                  {a.jobs.length > 0 ? (
                    a.jobs.map((name, i) => (
                      <Badge key={`${name}-${i}`} variant="muted">
                        {jobName(name)}
                      </Badge>
                    ))
                  ) : (
                    <span className="text-muted-foreground">{t('admin.system.idle')}</span>
                  )}
                </div>
                {a.worker && <p className="font-mono text-xs text-muted-foreground">{t('admin.system.worker', { worker: a.worker })}</p>}
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  )
}
