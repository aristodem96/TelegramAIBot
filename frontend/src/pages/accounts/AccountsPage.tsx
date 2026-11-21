import { Ban, CirclePlay, FileUp, Gauge, Loader2, Phone, PlayCircle, RefreshCw, ShieldCheck, Trash2, Users } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { countryFlag, countryName } from '@/lib/country'
import { formatRelative } from '@/lib/format'

import { CountryMark } from './CountryMark'

import { DeleteDialog } from './DeleteDialog'
import { ImportDialog } from './ImportDialog'
import { LimitsDialog } from './LimitsDialog'
import { LoginDialog } from './LoginDialog'
import { JobProgress } from '@/components/JobProgress'
import { useJobs } from '@/lib/jobs'

import { HealthBadge } from './Health'
import { useAccountCountries, useAccounts, useAction, type ActionKind } from './queries'
import { BackupMark, PremiumMark, SpamBadge, StatusBadge } from './StatusBadges'
import { accountTitle, canResume, type Account } from './state'

const PAGE_SIZE = 50

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

function AccountName({ account, working }: { account: Account; working?: boolean }) {
  return (
    <div className="min-w-0">
      <Link to={`/accounts/${account.id}`} className="flex items-center gap-1.5 font-medium hover:underline">
        <span className="truncate">{accountTitle(account)}</span>
        {working && <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-label="…" />}
        <PremiumMark account={account} />
        <BackupMark account={account} />
      </Link>
      <p className="truncate text-xs text-muted-foreground">
        {account.phone && !accountTitle(account).includes(account.phone) ? account.phone : `#${account.id}`}
      </p>
      {account.note && (
        <p className="truncate text-xs italic text-muted-foreground" title={account.note}>
          {account.note}
        </p>
      )}
    </div>
  )
}

export function AccountsPage() {
  const { t, i18n } = useTranslation()
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [premium, setPremium] = useState('')
  const [country, setCountry] = useState('')
  const [byHealth, setByHealth] = useState(false) // the weakest health rating first (ADR-063)
  const countries = useAccountCountries().data ?? []
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const client = useQueryClient()
  const jobs = useJobs(() => void client.invalidateQueries({ queryKey: ['accounts'] }))
  const [busy, setBusy] = useState<ActionKind | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [dialog, setDialog] = useState<'import' | 'login' | 'limits' | 'delete' | null>(null)
  const q = useDebounced(search.trim())

  const filters = useMemo(
    () => ({
      status: (status || undefined) as Account['status'] | undefined,
      premium: premium === '' || premium === 'expiring' ? undefined : premium === 'yes',
      premium_expiring: premium === 'expiring' || undefined,
      q: q || undefined,
      country: country || undefined,
      sort: byHealth ? ('health' as const) : undefined,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [status, premium, q, country, page, byHealth],
  )
  const list = useAccounts(filters, false)
  // Rows get their new data as the accounts finish, not all at the end.
  useEffect(() => {
    if (jobs.running) void client.invalidateQueries({ queryKey: ['accounts'] })
  }, [jobs.finished]) // eslint-disable-line react-hooks/exhaustive-deps
  const action = useAction()

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const ids = [...selected]
  const allOnPage = items.length > 0 && items.every((a) => selected.has(a.id))

  // Filters change the list: a selection of rows that are gone would be confusing.
  useEffect(() => setSelected(new Set()), [status, premium, q, country, page])

  function toggle(id: number) {
    const next = new Set(selected)
    if (!next.delete(id)) next.add(id)
    setSelected(next)
  }

  function run(kind: ActionKind) {
    setNotice(null)
    jobs.reset()
    setBusy(kind)
    action.mutate(
      { action: kind, ids, log_out: false, replace: false },
      {
        onSuccess: (result) => {
          const skipped = result.skipped.map((s) => `#${s.id}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`)
          if (result.jobs.length > 0) {
            jobs.start(result.jobs) // followed below, row by row, until every account is done
            setNotice(skipped.length ? skipped.join('; ') : null)
          } else {
            setBusy(null)
            setNotice(
              [t(`actions.done.${kind}`, { count: result.done.length }), ...(skipped.length ? [skipped.join('; ')] : [])].join(' — '),
            )
          }
          setSelected(new Set())
        },
        onError: () => setBusy(null),
      },
    )
  }

  const bulk: { kind: ActionKind; icon: typeof RefreshCw }[] = [
    { kind: 'sync', icon: RefreshCw },
    { kind: 'spamcheck', icon: ShieldCheck },
    { kind: 'refresh', icon: Users },
    { kind: 'deactivate', icon: Ban },
    { kind: 'reactivate', icon: CirclePlay },
    { kind: 'resume', icon: PlayCircle },
  ]

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('nav.accounts')}</h1>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => setDialog('login')}>
            <Phone />
            {t('accounts.loginByPhone')}
          </Button>
          <Button onClick={() => setDialog('import')}>
            <FileUp />
            {t('accounts.importFiles')}
          </Button>
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-[1fr_auto_auto_auto]">
        <Input
          type="search"
          placeholder={t('accounts.search')}
          aria-label={t('accounts.search')}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(0)
          }}
        />
        <Select
          aria-label={t('accounts.status')}
          value={status}
          onChange={(e) => {
            setStatus(e.target.value)
            setPage(0)
          }}
          className="sm:w-44"
        >
          <option value="">{t('accounts.anyStatus')}</option>
          {(['active', 'paused', 'dead', 'disconnected'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`status.${s}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('accounts.premium')}
          value={premium}
          onChange={(e) => {
            setPremium(e.target.value)
            setPage(0)
          }}
          className="sm:w-44"
        >
          <option value="">{t('accounts.anyPremium')}</option>
          <option value="yes">{t('accounts.premiumOnly')}</option>
          <option value="no">{t('accounts.noPremium')}</option>
          <option value="expiring">{t('premium.expiringFilter')}</option>
        </Select>
        <Select
          aria-label={t('country.title')}
          value={country}
          onChange={(e) => {
            setCountry(e.target.value)
            setPage(0)
          }}
          className="sm:w-44"
        >
          <option value="">{t('country.any')}</option>
          {countries.map((c) => (
            <option key={c.code ?? 'none'} value={c.code ?? 'none'}>
              {c.code ? `${countryFlag(c.code)} ${countryName(c.code, i18n.language)}` : t('country.unknown')} ({c.accounts})
            </option>
          ))}
        </Select>
      </div>

      {selected.size > 0 && (
        <div className="sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2 shadow-sm">
          <span className="px-2 text-sm font-medium">{t('accounts.selected', { count: selected.size })}</span>
          {bulk.filter(({ kind }) => kind !== 'resume' || items.some((a) => selected.has(a.id) && canResume(a))).map(({ kind, icon: Icon }) => (
            <Button key={kind} variant="secondary" size="sm" disabled={action.isPending || jobs.running} onClick={() => run(kind)}>
              {(action.isPending || jobs.running) && busy === kind ? <Loader2 className="animate-spin" /> : <Icon />}
              {t(`actions.${kind}`)}
            </Button>
          ))}
          <Button variant="secondary" size="sm" onClick={() => setDialog('limits')}>
            <Gauge />
            {t('actions.limits')}
          </Button>
          <Button variant="destructive" size="sm" onClick={() => setDialog('delete')}>
            <Trash2 />
            {t('actions.delete')}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
            {t('accounts.clearSelection')}
          </Button>
        </div>
      )}

      {busy && (action.isPending || jobs.running || jobs.outcome) && (
        <JobProgress
          running={action.isPending || jobs.running}
          finished={jobs.finished}
          total={Math.max(jobs.total, 1)}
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
      {(action.error || list.error) && <Alert>{errorMessage(t, action.error ?? list.error)}</Alert>}

      {list.isPending ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center gap-3 p-10 text-center">
          <Users className="size-8 text-muted-foreground" aria-hidden />
          <p className="font-medium">{q || status || premium || country ? t('accounts.nothingFound') : t('accounts.empty')}</p>
          {!(q || status || premium || country) && <p className="text-sm text-muted-foreground">{t('accounts.emptyHint')}</p>}
        </Card>
      ) : (
        <>
          <Card className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground uppercase">
                <tr>
                  <th className="w-10 p-3">
                    <Checkbox
                      aria-label={t('accounts.selectAll')}
                      checked={allOnPage}
                      onChange={(e) => setSelected(e.target.checked ? new Set(items.map((a) => a.id)) : new Set())}
                    />
                  </th>
                  <th className="p-3">{t('accounts.account')}</th>
                  <th className="p-3">{t('country.title')}</th>
                  <th className="p-3">{t('accounts.status')}</th>
                  <th className="p-3">{t('accounts.spamBot')}</th>
                  <th className="p-3">
                    <button
                      type="button"
                      className="inline-flex items-center gap-1 uppercase hover:text-foreground"
                      aria-pressed={byHealth}
                      title={t('health.sortHint')}
                      onClick={() => {
                        setByHealth((v) => !v)
                        setPage(0)
                      }}
                    >
                      {t('health.column')}
                      {byHealth && <span aria-hidden>↑</span>}
                    </button>
                  </th>
                  <th className="p-3 text-right">{t('accounts.chats')}</th>
                  <th className="p-3">{t('accounts.lastSync')}</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((a) => (
                  <tr key={a.id} className={selected.has(a.id) ? 'bg-accent/50' : undefined}>
                    <td className="p-3">
                      <Checkbox
                        aria-label={accountTitle(a)}
                        checked={selected.has(a.id)}
                        onChange={() => toggle(a.id)}
                      />
                    </td>
                    <td className="max-w-64 p-3">
                      <AccountName account={a} working={jobs.stateOf(a.id) !== null} />
                    </td>
                    <td className="p-3">
                      <CountryMark place={a} />
                    </td>
                    <td className="p-3">
                      <StatusBadge account={a} />
                    </td>
                    <td className="p-3">
                      <SpamBadge account={a} />
                    </td>
                    <td className="p-3">
                      <HealthBadge rating={a.health_rating} trend={a.health_trend} />
                    </td>
                    <td className="p-3 text-right tabular-nums">{a.chats_count}</td>
                    <td className="p-3 text-xs text-muted-foreground">{formatRelative(a.chats_synced_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <div className="flex flex-col gap-2 md:hidden">
            {items.map((a) => (
              <Card key={a.id} className={`flex gap-3 p-3 ${selected.has(a.id) ? 'bg-accent/50' : ''}`}>
                <Checkbox aria-label={accountTitle(a)} checked={selected.has(a.id)} onChange={() => toggle(a.id)} />
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <AccountName account={a} working={jobs.stateOf(a.id) !== null} />
                  <div className="flex flex-wrap items-center gap-2">
                    <CountryMark place={a} compact />
                    <StatusBadge account={a} />
                    <SpamBadge account={a} />
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {t('accounts.chatsCount', { count: a.chats_count })} · {formatRelative(a.chats_synced_at)}
                  </p>
                </div>
              </Card>
            ))}
          </div>

          {total > PAGE_SIZE && (
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground">
                {t('accounts.range', { from: page * PAGE_SIZE + 1, to: page * PAGE_SIZE + items.length, total })}
              </span>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                  {t('common.back')}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={(page + 1) * PAGE_SIZE >= total}
                  onClick={() => setPage(page + 1)}
                >
                  {t('common.next')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      {dialog === 'import' && <ImportDialog open onOpenChange={(o) => !o && setDialog(null)} />}
      {dialog === 'login' && <LoginDialog open onOpenChange={(o) => !o && setDialog(null)} />}
      {dialog === 'limits' && <LimitsDialog ids={ids} open onOpenChange={(o) => !o && setDialog(null)} />}
      {dialog === 'delete' && (
        <DeleteDialog
          ids={ids}
          open
          onOpenChange={(o) => !o && setDialog(null)}
          onDone={() => {
            setSelected(new Set())
            setNotice(t('actions.done.delete', { count: ids.length }))
          }}
        />
      )}
    </div>
  )
}
