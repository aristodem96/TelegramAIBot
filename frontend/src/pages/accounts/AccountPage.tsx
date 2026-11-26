import { ArrowLeft, Ban, CirclePlay, Gauge, Loader2, PlayCircle, RefreshCw, ShieldCheck, Trash2, Users } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import type { components } from '@/api/schema'
import { JobProgress } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { formatDateTime, formatRelative } from '@/lib/format'
import { useJobs } from '@/lib/jobs'
import { ChatsList } from '@/pages/chats/ChatsList'
import { countryFlag, countryName } from '@/lib/country'
import { AccountPersonaCard } from '@/pages/interaction/AccountPersonaCard'
import { AccountProfileCard } from '@/pages/profiles/AccountProfileCard'

import { apiFrom, ConnectionFields, emptyConnection, proxyFrom, type ConnectionValue } from './ConnectionFields'
import { countryMismatch, loginPlace } from './CountryMark'
import { DeleteDialog } from './DeleteDialog'
import { LimitsDialog } from './LimitsDialog'
import { PremiumTerm } from './PremiumTerm'
import { useAccount, useAction, useEvents, useUpdateConnection, type ActionKind } from './queries'
import { FrozenNotice, PremiumMark, SpamBadge, StatusBadge } from './StatusBadges'
import { accountTitle, canResume, type AccountDetail } from './state'
import { BackupSessionCard } from './BackupSessionCard'
import { HealthCard } from './Health'
import { NoteCard } from './NoteCard'
import { PrivacyCard } from './PrivacyCard'
import { ProfileSummaryCard } from './ProfileSummaryCard'
import { TelegramAccessCard } from './TelegramAccessCard'

type EventType = components['schemas']['AccountEventType']
const EVENT_TYPES: EventType[] = [
  'connected',
  'disconnected',
  'status_changed',
  'premium_changed',
  'flood_wait',
  'chats_synced',
  'backup_created',
  'backup_lost',
  'backup_removed',
  'session_failover',
  'photos_cleared',
  'privacy_changed',
  'profile_changed',
  'chat_left',
  'spam_check',
  'activity',
  'interaction',
  'error',
]
const EVENTS_PAGE = 20

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-right break-words">{children}</dd>
    </div>
  )
}

function connectionFrom(a: AccountDetail): ConnectionValue {
  return {
    ...emptyConnection,
    apiId: a.api_id ? String(a.api_id) : '',
    proxyOn: a.proxy !== null,
    proxyType: (a.proxy?.type as ConnectionValue['proxyType']) ?? 'socks5',
    host: a.proxy?.host ?? '',
    port: a.proxy ? String(a.proxy.port) : '',
    // Stored secrets are never returned; an empty password / secret field keeps them.
  }
}

/** An action button of the account: while its work runs the icon becomes a spinner and the others wait. */
function Act({
  kind,
  icon,
  busy,
  working,
  disabled,
  primary,
  title,
  onClick,
}: {
  kind: ActionKind
  icon: ReactNode
  busy: ActionKind | null
  working: boolean
  disabled?: boolean
  primary?: boolean
  title?: string
  onClick: (kind: ActionKind) => void
}) {
  const { t } = useTranslation()
  return (
    <Button variant={primary ? 'default' : 'secondary'} size="sm" disabled={disabled || working} title={title} onClick={() => onClick(kind)}>
      {working && busy === kind ? <Loader2 className="animate-spin" /> : icon}
      {t(`actions.${kind}`)}
    </Button>
  )
}

function ConnectionCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const [value, setValue] = useState(() => connectionFrom(account))
  const update = useUpdateConnection(account.id)
  const [saved, setSaved] = useState(false)

  function submit(e: FormEvent) {
    e.preventDefault()
    setSaved(false)
    const api = apiFrom(value)
    const clearApi = value.apiId.trim() === ''
    update.mutate(
      {
        // Own api: id + hash together, or both cleared. An unchanged id with an empty hash leaves the stored pair.
        ...(api.api_id ? api : clearApi ? { api_id: null, api_hash: null } : {}),
        proxy: proxyFrom(value),
      },
      { onSuccess: () => setSaved(true) },
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('account.connection')}</CardTitle>
        <CardDescription>{t('account.connectionHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex flex-col gap-4">
          {update.error && <Alert>{errorMessage(t, update.error)}</Alert>}
          <ConnectionFields value={value} onChange={setValue} hasStoredSecrets accountId={account.id} />
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={update.isPending}>
              {update.isPending && <Loader2 className="animate-spin" />}
              {t('common.save')}
            </Button>
            {saved && (
              <span role="status" className="text-sm text-primary">
                {t('common.saved')}
              </span>
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  )
}

function EventsCard({ id }: { id: number }) {
  const { t } = useTranslation()
  const [type, setType] = useState('')
  const [page, setPage] = useState(0)
  const events = useEvents(id, type ? [type as EventType] : [], EVENTS_PAGE, page * EVENTS_PAGE)
  const total = events.data?.total ?? 0
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
        <CardTitle>{t('account.events')}</CardTitle>
        <Select
          aria-label={t('account.eventType')}
          className="w-48"
          value={type}
          onChange={(e) => {
            setType(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('account.allEvents')}</option>
          {EVENT_TYPES.map((e) => (
            <option key={e} value={e}>
              {t(`events.${e}`)}
            </option>
          ))}
        </Select>
      </CardHeader>
      <CardContent>
        {events.error && <Alert>{errorMessage(t, events.error)}</Alert>}
        {events.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : events.data && events.data.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('account.noEvents')}</p>
        ) : (
          <ul className="divide-y">
            {events.data?.items.map((event) => (
              <li key={event.id} className="flex flex-col gap-0.5 py-2 text-sm sm:flex-row sm:gap-4">
                <span className="w-44 shrink-0 text-xs text-muted-foreground">{formatDateTime(event.created_at)}</span>
                <span className="font-medium">{t(`events.${event.type}`)}</span>
                {event.data && (
                  <span className="min-w-0 text-xs break-words text-muted-foreground">
                    {Object.entries(event.data)
                      .filter(([, v]) => v !== null && v !== '')
                      .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
                      .join(' · ')}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {total > EVENTS_PAGE && (
          <div className="mt-3 flex justify-end gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {t('common.back')}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={(page + 1) * EVENTS_PAGE >= total}
              onClick={() => setPage(page + 1)}
            >
              {t('common.next')}
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function AccountPage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const id = Number(useParams().id)
  const account = useAccount(id)
  const action = useAction()
  const client = useQueryClient()
  // A queued action is followed until it is over: the button spins, a bar runs, then the result is said (and the page's
  // data refreshes by itself): the user never has to wait in the dark or reload.
  const jobs = useJobs(() => void client.invalidateQueries({ queryKey: ['accounts'] }))
  const [busy, setBusy] = useState<ActionKind | null>(null)
  const [dialog, setDialog] = useState<'limits' | 'delete' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  useEffect(() => {
    setNotice(null)
    jobs.reset()
    setBusy(null)
  }, [id]) // eslint-disable-line react-hooks/exhaustive-deps

  if (account.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }
  if (account.error || !account.data) {
    return (
      <div className="flex flex-col items-start gap-4">
        <Alert>{errorMessage(t, account.error)}</Alert>
        <Button asChild variant="outline">
          <Link to="/accounts">{t('account.backToList')}</Link>
        </Button>
      </div>
    )
  }
  const a = account.data

  function run(kind: ActionKind) {
    setNotice(null)
    jobs.reset()
    setBusy(kind)
    action.mutate(
      { action: kind, ids: [id], log_out: false, replace: false },
      {
        onSuccess: (r) => {
          if (r.skipped.length) {
            setBusy(null)
            setNotice(r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })).join('; '))
          } else if (r.jobs.length > 0) {
            jobs.start(r.jobs) // runs in the background: followed below
          } else {
            setBusy(null)
            setNotice(t(`actions.done.${kind}`, { count: r.done.length }))
          }
        },
        onError: () => setBusy(null),
      },
    )
  }
  const working = action.isPending || jobs.running

  const usable = a.status !== 'dead' && a.status !== 'disconnected'
  const fmt = (v: number | null) => (v === null ? t('limits.defaultValue') : v === 0 ? t('limits.noLimit') : String(v))

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <Link to="/accounts" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {t('account.backToList')}
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{accountTitle(a)}</h1>
          <PremiumMark account={a} />
          <StatusBadge account={a} />
          <SpamBadge account={a} />
        </div>
        <FrozenNotice account={a} />
        <div className="flex flex-wrap gap-2">
          <Act kind="sync" icon={<RefreshCw />} busy={busy} working={working} disabled={!usable} onClick={run} />
          <Act kind="spamcheck" icon={<ShieldCheck />} busy={busy} working={working} disabled={!usable} onClick={run} />
          <Act kind="refresh" icon={<Users />} busy={busy} working={working} onClick={run} />
          {canResume(a) && (
            <Act kind="resume" icon={<PlayCircle />} busy={busy} working={working} primary title={t('actions.resumeHint')} onClick={run} />
          )}
          {a.status === 'disconnected' ? (
            <Act kind="reactivate" icon={<CirclePlay />} busy={busy} working={working} onClick={run} />
          ) : (
            <Act kind="deactivate" icon={<Ban />} busy={busy} working={working} disabled={a.status === 'dead'} onClick={run} />
          )}
          <Button variant="destructive" size="sm" disabled={working} onClick={() => setDialog('delete')}>
            <Trash2 />
            {t('actions.delete')}
          </Button>
        </div>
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
      </div>

      <HealthCard accountId={a.id} />

      <NoteCard account={a} />

      <ProfileSummaryCard
        account={a}
        working={working}
        refreshing={working && busy === 'refresh'}
        onRefresh={() => run('refresh')}
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{t('account.info')}</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="divide-y">
              <Row label={t('account.phone')}>{a.phone ?? '—'}</Row>
              <Row label={t('account.username')}>{a.username ? `@${a.username}` : '—'}</Row>
              <Row label="Premium">
                <PremiumTerm account={a} />
              </Row>
              <Row label={t('country.phone')}>
                {a.phone_country ? `${countryFlag(a.phone_country)} ${countryName(a.phone_country, i18n.language)}` : t('country.unknown')}
              </Row>
              <Row label={t('country.login')}>
                <span title={t('country.loginHint')}>
                  {loginPlace(a, i18n.language) ? `${countryFlag(a.login_country_code)} ${loginPlace(a, i18n.language)}`.trim() : t('country.notChecked')}
                </span>
                {countryMismatch(a) && (
                  <p className="mt-1 text-xs text-amber-600 dark:text-amber-400">{t('country.mismatch', { country: loginPlace(a, i18n.language) })}</p>
                )}
              </Row>
              <Row label="Telegram ID">{a.tg_user_id}</Row>
              <Row label={t('account.language')}>{a.lang_code ?? '—'}</Row>
              <Row label={t('accounts.chats')}>{a.chats_count}</Row>
              <Row label={t('account.lastConnected')}>{formatRelative(a.last_connected_at)}</Row>
              <Row label={t('accounts.lastSync')}>{formatRelative(a.chats_synced_at)}</Row>
              <Row label={t('account.spamChecked')}>{a.spam_checked_at ? formatDateTime(a.spam_checked_at) : '—'}</Row>
              <Row label={t('account.added')}>{formatDateTime(a.created_at)}</Row>
              <Row label={t('account.apiOwn')}>{a.has_own_api ? t('common.yes') : t('account.apiDefault')}</Row>
            </dl>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div className="flex flex-col gap-1.5">
              <CardTitle>{t('account.limits')}</CardTitle>
              <CardDescription>{t('account.limitsHint')}</CardDescription>
            </div>
            <Button variant="outline" size="sm" onClick={() => setDialog('limits')}>
              <Gauge />
              {t('common.edit')}
            </Button>
          </CardHeader>
          <CardContent>
            <dl className="divide-y">
              <Row label={t('limits.send_interval_seconds')}>
                {a.send_interval_seconds === null
                  ? t('limits.defaultValue')
                  : `${a.send_interval_seconds} ${t('limits.sec')}`}
              </Row>
              <Row label={t('limits.max_messages_per_hour')}>{fmt(a.max_messages_per_hour)}</Row>
              <Row label={t('limits.max_messages_per_day')}>{fmt(a.max_messages_per_day)}</Row>
              <Row label={t('limits.max_comments_per_hour')}>{fmt(a.max_comments_per_hour)}</Row>
              <Row label={t('limits.max_comments_per_day')}>{fmt(a.max_comments_per_day)}</Row>
            </dl>
          </CardContent>
        </Card>
      </div>

      <ConnectionCard key={`${a.id}-${a.api_id}-${a.proxy?.host}-${a.proxy?.port}-${a.proxy?.type}`} account={a} />
      <Card>
        <CardHeader>
          <CardTitle>{t('account.chats')}</CardTitle>
          <CardDescription>{t('account.chatsHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <ChatsList accountId={a.id} />
        </CardContent>
      </Card>
      <BackupSessionCard account={a} />
      <TelegramAccessCard accountId={a.id} />
      <AccountProfileCard accountId={a.id} />
      <PrivacyCard account={a} />
      <AccountPersonaCard accountId={a.id} />
      <EventsCard id={a.id} />

      {dialog === 'limits' && (
        <LimitsDialog
          ids={[a.id]}
          open
          onOpenChange={(o) => !o && setDialog(null)}
          initial={{
            send_interval_seconds: a.send_interval_seconds,
            max_messages_per_hour: a.max_messages_per_hour,
            max_messages_per_day: a.max_messages_per_day,
            max_comments_per_hour: a.max_comments_per_hour,
            max_comments_per_day: a.max_comments_per_day,
          }}
        />
      )}
      {dialog === 'delete' && (
        <DeleteDialog ids={[a.id]} open onOpenChange={(o) => !o && setDialog(null)} onDone={() => navigate('/accounts')} />
      )}
    </div>
  )
}
