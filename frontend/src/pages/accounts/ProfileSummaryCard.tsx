import { Loader2, RefreshCw, User } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { formatRelative } from '@/lib/format'

import type { AccountDetail } from './state'

/** The account as people see it in Telegram: photo, name, @username, bio. Read from Telegram on "Refresh". */
export function ProfileSummaryCard({
  account,
  working,
  refreshing,
  onRefresh,
}: {
  account: AccountDetail
  working: boolean
  refreshing: boolean
  onRefresh: () => void
}) {
  const { t } = useTranslation()
  const name = [account.first_name, account.last_name].filter(Boolean).join(' ')
  const read = account.profile_read_at !== null

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
        <CardTitle>{t('account.profileCard.title')}</CardTitle>
        <Button variant="outline" size="sm" disabled={working} onClick={onRefresh}>
          {refreshing ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          {t('account.profileCard.refresh')}
        </Button>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-start gap-4">
          {account.avatar ? (
            <img
              src={account.avatar}
              alt={name || t('account.profileCard.photos')}
              className="size-20 shrink-0 rounded-full border object-cover"
            />
          ) : (
            <div
              className="flex size-20 shrink-0 flex-col items-center justify-center gap-0.5 rounded-full border bg-muted text-center text-[10px] text-muted-foreground"
              title={t('account.profileCard.noPhoto')}
            >
              <User className="size-6" aria-hidden />
              {read && t('account.profileCard.noPhoto')}
            </div>
          )}
          <dl className="grid min-w-0 flex-1 grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-muted-foreground">{t('account.profileCard.name')}</dt>
            <dd className="min-w-0 font-medium break-words">{name || <span className="font-normal text-muted-foreground">{t('account.profileCard.noName')}</span>}</dd>
            <dt className="text-muted-foreground">{t('account.username')}</dt>
            <dd>{account.username ? `@${account.username}` : '—'}</dd>
            <dt className="text-muted-foreground">{t('account.profileCard.bio')}</dt>
            <dd className="min-w-0 break-words whitespace-pre-line">
              {read ? account.bio || <span className="text-muted-foreground">{t('account.profileCard.noBio')}</span> : '—'}
            </dd>
            <dt className="text-muted-foreground">{t('account.profileCard.photos')}</dt>
            <dd>{account.photo_count === null ? '—' : t('account.profileCard.photosCount', { n: account.photo_count })}</dd>
          </dl>
        </div>
        <p className="text-xs text-muted-foreground">
          {read ? t('account.profileCard.read', { time: formatRelative(account.profile_read_at) }) : t('account.profileCard.notRead')}
        </p>
      </CardContent>
    </Card>
  )
}
