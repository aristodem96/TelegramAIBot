import { ArrowLeft, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { TelegramAccessCard } from '@/pages/accounts/TelegramAccessCard'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { formatDateTime } from '@/lib/format'

import { STATUS_BADGE } from './AccountsPage'
import { AuditList } from './AuditList'
import { ReasonDialog } from './ReasonDialog'
import { SessionExportCard } from './SessionExport'
import { useAccountActions, useAdminAccount, type AdminAccount } from './queries'

type Asking = 'pause' | 'deactivate' | 'disconnect' | null

function Actions({ card }: { card: AdminAccount }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const actions = useAccountActions(card.id)
  const [asking, setAsking] = useState<Asking>(null)
  const [hours, setHours] = useState('24')
  const byAdminPause = card.status === 'paused' && card.last_error === 'ADMIN_PAUSE'
  const byAdminOff = card.status === 'disconnected' && card.last_error === 'ADMIN_DISABLED'
  const dead = card.status === 'dead'
  const error = [actions.resume, actions.reactivate, actions.includeChat].find((m) => m.error)?.error
  const close = () => setAsking(null)
  const current = asking === 'pause' ? actions.pause : asking === 'deactivate' ? actions.deactivate : actions.disconnect

  function confirm(reason: string) {
    if (!asking) return
    const done = { onSuccess: close }
    if (asking === 'pause') actions.pause.mutate({ reason, hours: Math.min(720, Math.max(1, Number(hours) || 24)) }, done)
    else if (asking === 'deactivate') actions.deactivate.mutate(reason, done)
    else actions.disconnect.mutate(reason, { onSuccess: () => navigate('/admin/moderation/accounts') })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.actions')}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        <div className="flex flex-wrap gap-2">
          {byAdminPause ? (
            <Button variant="outline" disabled={actions.resume.isPending} onClick={() => actions.resume.mutate()}>
              {t('admin.accounts.resume')}
            </Button>
          ) : (
            <Button variant="outline" disabled={card.status !== 'active' && card.status !== 'paused'} onClick={() => setAsking('pause')}>
              {t('admin.accounts.pause')}
            </Button>
          )}
          {byAdminOff ? (
            <Button variant="outline" disabled={actions.reactivate.isPending} onClick={() => actions.reactivate.mutate()}>
              {t('admin.accounts.reactivate')}
            </Button>
          ) : (
            <Button variant="outline" disabled={dead} onClick={() => setAsking('deactivate')}>
              {t('admin.accounts.deactivate')}
            </Button>
          )}
          <Button variant="destructive" onClick={() => setAsking('disconnect')}>
            {t('admin.accounts.disconnect')}
          </Button>
        </div>
      </CardContent>
      {asking && (
        <ReasonDialog
          key={asking}
          open
          onOpenChange={(open) => !open && close()}
          title={t(`admin.accounts.${asking}Title`)}
          hint={t(`admin.accounts.${asking}Hint`)}
          confirmLabel={t(`admin.accounts.${asking}`)}
          onConfirm={confirm}
          busy={current.isPending}
          error={current.error}
        >
          {asking === 'pause' && (
            <div className="flex flex-col gap-1">
              <Label htmlFor="pause-hours">{t('admin.accounts.hours')}</Label>
              <Input id="pause-hours" type="number" min={1} max={720} value={hours} onChange={(e) => setHours(e.target.value)} />
            </div>
          )}
        </ReasonDialog>
      )}
    </Card>
  )
}

function Groups({ card }: { card: AdminAccount }) {
  const { t } = useTranslation()
  const actions = useAccountActions(card.id)
  const [asking, setAsking] = useState<{ chatId: number; title: string } | null>(null)
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.accounts.groupsTitle', { count: card.chat_list.length })}</CardTitle>
      </CardHeader>
      <CardContent>
        {card.chat_list.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('admin.accounts.noGroups')}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <tbody className="divide-y">
                {card.chat_list.map((c) => (
                  <tr key={c.chat_id}>
                    <td className="py-2 pr-3">
                      <span className="font-medium">{c.title}</span>
                      {c.username && <span className="text-muted-foreground"> @{c.username}</span>}
                      <div className="mt-0.5 flex flex-wrap gap-1">
                        {!c.is_member && <Badge variant="muted">{t('admin.accounts.notMember')}</Badge>}
                        {c.is_excluded && <Badge variant="warning">{t('admin.accounts.excluded')}</Badge>}
                        {c.consecutive_errors > 0 && <Badge variant="danger">{t('admin.accounts.errorsInRow', { count: c.consecutive_errors })}</Badge>}
                      </div>
                      {c.excluded_reason && <div className="text-xs text-muted-foreground">{c.excluded_reason}</div>}
                    </td>
                    <td className="py-2 text-right whitespace-nowrap">
                      {c.is_excluded ? (
                        <Button size="sm" variant="outline" disabled={actions.includeChat.isPending} onClick={() => actions.includeChat.mutate(c.chat_id)}>
                          {t('admin.accounts.includeChat')}
                        </Button>
                      ) : (
                        <Button size="sm" variant="outline" disabled={!c.is_member} onClick={() => setAsking({ chatId: c.chat_id, title: c.title })}>
                          {t('admin.accounts.excludeChat')}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {actions.includeChat.error != null && <Alert className="mt-3">{errorMessage(t, actions.includeChat.error)}</Alert>}
      </CardContent>
      {asking && (
        <ReasonDialog
          open
          onOpenChange={(open) => !open && setAsking(null)}
          title={t('admin.accounts.excludeTitle')}
          hint={t('admin.accounts.excludeHint')}
          confirmLabel={t('admin.accounts.excludeChat')}
          onConfirm={(reason) => actions.excludeChat.mutate({ reason, chat_id: asking.chatId }, { onSuccess: () => setAsking(null) })}
          busy={actions.excludeChat.isPending}
          error={actions.excludeChat.error}
        >
          <p className="text-sm font-medium">{asking.title}</p>
        </ReasonDialog>
      )}
    </Card>
  )
}

function Events({ card }: { card: AdminAccount }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.accounts.events')}</CardTitle>
      </CardHeader>
      <CardContent>
        {card.events.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('admin.accounts.noEvents')}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {card.events.map((e) => (
              <li key={e.id} className="flex flex-wrap gap-x-3 py-1.5">
                <span className="w-40 text-muted-foreground">{formatDateTime(e.created_at)}</span>
                <span>{t(`events.${e.type}`)}</span>
                {e.data && <span className="truncate font-mono text-xs text-muted-foreground">{JSON.stringify(e.data).slice(0, 160)}</span>}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function AdminAccountPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const account = useAdminAccount(id)
  const card = account.data
  const { user: me } = useAuth()
  return (
    <div className="flex flex-col gap-4">
      <Link to="/admin/moderation/accounts" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> {t('admin.accounts.back')}
      </Link>
      {account.error && <Alert>{errorMessage(t, account.error)}</Alert>}
      {account.isPending && <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />}
      {card && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-semibold">{card.name}</h2>
            <Badge variant={STATUS_BADGE[card.status]}>{t(`status.${card.status}`)}</Badge>
            {card.is_premium && <Badge variant="default">Premium</Badge>}
            {(card.spam_status === 'limited' || card.spam_status === 'blocked') && <Badge variant="warning">{t(`spam.${card.spam_status}`)}</Badge>}
          </div>
          <Card>
            <CardContent className="grid gap-x-6 gap-y-1 pt-4 text-sm sm:grid-cols-2">
              <div>
                {t('admin.moderation.owner')}:{' '}
                <Link to={`/admin/users/${card.user_id}`} className="font-medium hover:underline">
                  {card.owner_email ?? `#${card.user_id}`}
                </Link>
              </div>
              <div>Telegram: {[card.username && `@${card.username}`, card.phone, card.tg_user_id].filter(Boolean).join(' · ')}</div>
              <div>
                {t('admin.accounts.proxy')}: {card.has_proxy ? t('admin.moderation.yes') : t('admin.moderation.no')} · API:{' '}
                {card.has_own_api ? t('admin.accounts.ownApi') : t('admin.accounts.defaultApi')}
              </div>
              <div>{t('admin.accounts.lastConnected')}: {card.last_connected_at ? formatDateTime(card.last_connected_at) : '—'}</div>
              <div>{t('admin.accounts.sends7')}: {card.sent_7d} / <span className={card.failed_7d ? 'text-destructive' : ''}>{card.failed_7d}</span></div>
              <div>{t('admin.accounts.activeCampaigns')}: {card.active_campaigns}</div>
              {card.paused_until && <div>{t('status.until', { time: formatDateTime(card.paused_until) })}</div>}
              {card.last_error && <div className="sm:col-span-2 text-muted-foreground">{t('admin.accounts.lastError')}: {card.last_error}</div>}
              <div className="sm:col-span-2">
                <Link to={`/admin/moderation/publications?account=${card.id}`} className="text-primary hover:underline">
                  {t('admin.accounts.showSends')}
                </Link>
              </div>
            </CardContent>
          </Card>
          <Actions card={card} />
          {me?.role === 'owner' && <SessionExportCard accountId={card.id} />}
          {me?.role === 'owner' && <TelegramAccessCard accountId={card.id} scope="owner" />}
          <Groups card={card} />
          <Events card={card} />
          <AuditList entries={card.audit} />
        </>
      )}
    </div>
  )
}
