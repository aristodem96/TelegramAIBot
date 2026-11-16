import { LifeBuoy } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Countdown } from '@/components/Countdown'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime, formatRelative } from '@/lib/format'

import type { AccountDetail } from './state'

/** The backup session (ADR-043, ADR-055): a second login of the account that takes over when the main session dies
 * and that Premium is paid from. The service makes and keeps it by itself; this card only tells where it stands. */
export function BackupSessionCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const has = account.has_backup_session
  const usable = account.status !== 'dead' && account.status !== 'disconnected'
  const waiting = usable && !!account.backup_ready_at
  const state: 'dead' | 'confirmed' | 'unconfirmed' | 'waiting' | 'none' =
    has && account.status === 'dead'
      ? 'dead'
      : waiting
        ? 'waiting'
        : has
          ? account.backup_confirmed
            ? 'confirmed'
            : 'unconfirmed'
          : 'none'
  const badge = {
    dead: { variant: 'warning', label: t('account.backup.state.dead') },
    confirmed: { variant: 'success', label: t('account.backup.state.confirmed') },
    unconfirmed: { variant: 'warning', label: t('account.backup.state.unconfirmed') },
    waiting: { variant: 'muted', label: t('account.backup.state.waiting') },
    none: { variant: 'muted', label: t('account.backup.state.none') },
  } as const
  const failed = account.backup_error && !['MAIN_TOO_YOUNG', 'FLOOD_WAIT'].includes(account.backup_error)

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2">
            <LifeBuoy className="size-5" aria-hidden />
            {t('account.backup.title')}
          </CardTitle>
          <CardDescription>{t('account.backup.autoHint')}</CardDescription>
        </div>
        <Badge variant={badge[state].variant}>{badge[state].label}</Badge>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {waiting && account.backup_ready_at && (
          <Alert variant="info">
            {t(has ? 'account.backup.replaceIn' : 'account.backup.createdIn')} <Countdown until={account.backup_ready_at} />.
            {account.backup_error === 'MAIN_TOO_YOUNG' && <> {t('account.backup.why24h')}</>}
          </Alert>
        )}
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
        {state === 'dead' && <Alert variant="info">{t('account.backup.deadAuto')}</Alert>}
        {state === 'none' && account.status === 'dead' && (
          <Alert variant="info">
            {t('account.backup.lostHint')}{' '}
            <Link to="/accounts" className="underline">
              {t('account.backup.reconnect')}
            </Link>
          </Alert>
        )}
        {state === 'unconfirmed' && <p className="text-xs text-muted-foreground">{t('account.backup.unconfirmedHint')}</p>}
        {waiting && failed && (
          <p className="text-xs text-muted-foreground">
            {t('account.backup.lastError', {
              reason: t(`account.backup.errors.${account.backup_error}`, { defaultValue: account.backup_error ?? '' }),
            })}
          </p>
        )}
      </CardContent>
    </Card>
  )
}
