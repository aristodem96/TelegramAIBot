import { Crown, LifeBuoy } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { formatDateTime } from '@/lib/format'

import { spamView, statusView, type Account } from './state'

const KNOWN_REASONS = new Set(['SPAM_SUSPECTED', 'SPAM_BLOCK', 'TG_BLOCKED', 'PEER_FLOOD', 'FLOOD_WAIT', 'ACCOUNT_RESTRICTED', 'ADMIN_DISABLED', 'ADMIN_PAUSE', 'NO_CONNECTION', 'FROZEN'])

export function StatusBadge({ account }: { account: Account }) {
  const { t } = useTranslation()
  const view = statusView(account)
  const reason = account.last_error
  return (
    <div className="flex flex-col items-start gap-0.5">
      <Badge variant={view.variant}>
        {t(`status.${view.key}`)}
        {view.until && ` · ${t('status.until', { time: formatDateTime(view.until) })}`}
      </Badge>
      {reason && view.key !== 'active' && (
        <span className="max-w-56 truncate text-xs text-muted-foreground" title={reason}>
          {KNOWN_REASONS.has(reason) ? t(`reason.${reason}`) : reason}
        </span>
      )}
    </div>
  )
}

export function SpamBadge({ account }: { account: Account }) {
  const { t } = useTranslation()
  const view = spamView(account)
  const until = view.key === 'limited' && account.spam_until ? ` · ${t('status.until', { time: formatDateTime(account.spam_until) })}` : ''
  return (
    <Badge variant={view.variant} title={account.spam_checked_at ? formatDateTime(account.spam_checked_at) : undefined}>
      {t(`spam.${view.key}`)}
      {until}
    </Badge>
  )
}

export function PremiumMark({ account }: { account: Account }) {
  const { t, i18n } = useTranslation()
  if (!account.is_premium) return null
  const until = account.premium_until
  const title = until ? t('premium.until', { date: formatDateTime(until) }) : t('accounts.premium')
  const soon = until && new Date(until).getTime() - Date.now() < 3 * 86_400_000
  return (
    <span title={title} className="inline-flex items-center gap-1 text-amber-500">
      <Crown className="size-4" aria-label={t('accounts.premium')} />
      {until && (
        <span className={`text-xs font-normal ${soon ? 'text-destructive' : 'text-muted-foreground'}`}>
          {t('premium.short', { date: new Intl.DateTimeFormat(i18n.language, { day: '2-digit', month: '2-digit' }).format(new Date(until)) })}
        </span>
      )}
    </span>
  )
}

/** A small mark: the account has a backup session (ADR-043). */
export function BackupMark({ account }: { account: Account }) {
  const { t } = useTranslation()
  if (!account.has_backup_session) return null
  return (
    <span
      title={t(account.backup_confirmed ? 'account.backup.markConfirmed' : 'account.backup.markUnconfirmed')}
      className={account.backup_confirmed ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-500'}
    >
      <LifeBuoy className="size-4" aria-label={t('account.backup.title')} />
    </span>
  )
}

/** Telegram froze the account (ADR-065): since when, when it is deleted unless appealed, the appeal link, and what to
 *  press once the appeal is won (nothing is checked by itself: a freeze is final until then). */
export function FrozenNotice({ account }: { account: Account }) {
  const { t } = useTranslation()
  if (account.status !== 'paused' || account.last_error !== 'FROZEN') return null
  return (
    <div role="alert" className="flex flex-col gap-2 rounded-md border border-destructive/50 bg-destructive/5 p-3 text-sm">
      <p className="font-medium text-destructive">{t('frozen.title')}</p>
      <p>
        {account.frozen_since ? t('frozen.since', { time: formatDateTime(account.frozen_since) }) : t('frozen.sinceUnknown')}{' '}
        {account.frozen_until ? t('frozen.until', { time: formatDateTime(account.frozen_until) }) : null}
      </p>
      <p className="text-muted-foreground">{t('frozen.what')}</p>
      {account.freeze_appeal_url && (
        <a
          href={account.freeze_appeal_url}
          target="_blank"
          rel="noopener noreferrer"
          className="self-start rounded-md bg-destructive px-3 py-1.5 text-sm font-medium text-white hover:bg-destructive/90"
        >
          {t('frozen.appeal')}
        </a>
      )}
      <p className="text-xs text-muted-foreground">{t('frozen.afterAppeal')}</p>
    </div>
  )
}
