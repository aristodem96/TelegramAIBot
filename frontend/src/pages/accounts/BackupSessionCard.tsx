import { LifeBuoy, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'

import { errorMessage } from '@/api/errors'
import { JobProgress } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Link } from 'react-router-dom'

import { formatDateTime, formatRelative } from '@/lib/format'
import { useJobs } from '@/lib/jobs'

import { useAction, type ActionKind } from './queries'
import type { AccountDetail } from './state'

/** The backup session (ADR-043): a second login of the account that takes over when the main session dies. */
export function BackupSessionCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const action = useAction()
  const jobs = useJobs(() => void client.invalidateQueries({ queryKey: ['accounts'] }))
  const [busy, setBusy] = useState<ActionKind | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [removing, setRemoving] = useState(false)
  const usable = account.status !== 'dead' && account.status !== 'disconnected'
  const has = account.has_backup_session
  const working = action.isPending || jobs.running

  function run(kind: ActionKind, replace = false) {
    setNotice(null)
    jobs.reset()
    setBusy(kind)
    action.mutate(
      { action: kind, ids: [account.id], log_out: false, replace },
      {
        onSuccess: (r) => {
          if (r.skipped.length) {
            setBusy(null)
            setNotice(r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })).join('; '))
          } else if (r.jobs.length) {
            jobs.start(r.jobs)
          } else {
            setBusy(null)
            setNotice(t(`account.backup.started.${kind}`))
          }
        },
        onError: () => setBusy(null),
      },
    )
  }
  const spin = (kind: ActionKind) => working && busy === kind

  const state: 'dead' | 'confirmed' | 'unconfirmed' | 'none' = has
    ? account.status === 'dead'
      ? 'dead'
      : account.backup_confirmed
        ? 'confirmed'
        : 'unconfirmed'
    : 'none'
  const badge = {
    dead: { variant: 'warning', label: t('account.backup.state.dead') },
    confirmed: { variant: 'success', label: t('account.backup.state.confirmed') },
    unconfirmed: { variant: 'warning', label: t('account.backup.state.unconfirmed') },
    none: { variant: 'muted', label: t('account.backup.state.none') },
  } as const

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2">
            <LifeBuoy className="size-5" aria-hidden />
            {t('account.backup.title')}
          </CardTitle>
          <CardDescription>{t('account.backup.hint')}</CardDescription>
        </div>
        <Badge variant={badge[state].variant}>{badge[state].label}</Badge>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {has && (
          <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">{t('account.backup.created')}</dt>
              <dd>{account.backup_created_at ? formatDateTime(account.backup_created_at) : '—'}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">{t('account.backup.checked')}</dt>
              <dd>{account.backup_checked_at ? formatRelative(account.backup_checked_at) : '—'}</dd>
            </div>
          </dl>
        )}
        {state === 'dead' && <Alert variant="info">{t('account.backup.deadHint')}</Alert>}
        {state === 'none' && account.status === 'dead' && (
          <Alert variant="info">
            {t('account.backup.lostHint')}{' '}
            <Link to="/accounts" className="underline">
              {t('account.backup.reconnect')}
            </Link>
          </Alert>
        )}
        {state === 'unconfirmed' && <p className="text-xs text-muted-foreground">{t('account.backup.unconfirmedHint')}</p>}
        {!has && account.backup_error === 'MAIN_TOO_YOUNG' && <Alert variant="info">{t('account.backup.tooYoung')}</Alert>}
        {!has && account.backup_error && account.backup_error !== 'MAIN_TOO_YOUNG' && (
          <Alert>
            {t('account.backup.lastError', {
              reason: t(`account.backup.errors.${account.backup_error}`, { defaultValue: account.backup_error }),
            })}
          </Alert>
        )}
        {busy && (working || jobs.outcome) && (
          <JobProgress
            running={working}
            finished={jobs.finished}
            total={jobs.total}
            outcome={jobs.outcome}
            label={t(`actions.running.${busy}`, { defaultValue: t('jobs.working') })}
            doneText={t(`actions.finished.${busy}`, { defaultValue: t('jobs.done') })}
          />
        )}
        {notice && (
          <p role="status" className="text-sm text-primary">
            {notice}
          </p>
        )}
        {action.error && <Alert>{errorMessage(t, action.error)}</Alert>}
        {state === 'dead' && (
          <div className="flex flex-wrap gap-2">
            <Button disabled={working} onClick={() => run('backup_failover')}>
              {spin('backup_failover') && <Loader2 className="animate-spin" />}
              {t('account.backup.failover')}
            </Button>
          </div>
        )}
        {usable && (
          <div className="flex flex-wrap gap-2">
            {!has ? (
              <Button disabled={working} onClick={() => run('backup_create')}>
                {spin('backup_create') && <Loader2 className="animate-spin" />}
                {t('account.backup.create')}
              </Button>
            ) : (
              <>
                <Button variant="outline" disabled={working} onClick={() => run('backup_check')}>
                  {spin('backup_check') && <Loader2 className="animate-spin" />}
                  {t('account.backup.check')}
                </Button>
                <Button variant="outline" disabled={working} onClick={() => run('backup_create', true)}>
                  {spin('backup_create') && <Loader2 className="animate-spin" />}
                  {t('account.backup.replace')}
                </Button>
                <Button variant="ghost" disabled={working} onClick={() => setRemoving(true)}>
                  {t('account.backup.remove')}
                </Button>
              </>
            )}
          </div>
        )}
      </CardContent>
      {removing && (
        <Dialog open onOpenChange={(o) => !o && setRemoving(false)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t('account.backup.removeTitle')}</DialogTitle>
              <DialogDescription>{t('account.backup.removeText')}</DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button variant="outline" onClick={() => setRemoving(false)}>
                {t('common.cancel')}
              </Button>
              <Button
                variant="destructive"
                disabled={action.isPending}
                onClick={() => {
                  setRemoving(false)
                  run('backup_remove')
                }}
              >
                {t('account.backup.remove')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </Card>
  )
}
