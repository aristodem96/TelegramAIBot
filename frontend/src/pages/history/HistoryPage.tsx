import { ExternalLink, History, Loader2, RotateCw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatDateTime, formatNumber, formatRelative } from '@/lib/format'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { useCampaigns } from '@/pages/campaigns/queries'

import { RetryDialog } from './RetryDialog'
import {
  usePublications,
  usePublicationSummary,
  type PublicationRow,
  type PublicationStatus,
  type RetryResult,
} from './queries'
import { errorLabel, explainError, PERIODS, periodStart, postName, rowTime, STATUSES, statusVariant, type PeriodKey } from './state'

const PAGE_SIZE = 50
const FAST_POLL_MS = 60_000 // after a retry the worker picks the sends up within a minute

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

/** Status, what it means, and for problems the reason in plain words with what to do about it. */
function Result({ row }: { row: PublicationRow }) {
  const { t } = useTranslation()
  const reason = row.error_code ? explainError(t, row.error_code, row.error_text) : null
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      <Badge variant={statusVariant[row.status]} title={t(`history.statusHint.${row.status}`)}>
        {t(`history.statusLabel.${row.status}`)}
      </Badge>
      {reason && <p className="max-w-80 text-xs text-muted-foreground">{reason}</p>}
      {row.status === 'retry' && (
        <p className="text-xs text-muted-foreground">{t('history.retryAt', { time: formatRelative(row.scheduled_at) })}</p>
      )}
      {row.status === 'failed' && row.attempts > 1 && (
        <p className="text-xs text-muted-foreground">{t('history.attempts', { count: row.attempts })}</p>
      )}
    </div>
  )
}

function When({ row }: { row: PublicationRow }) {
  const { t } = useTranslation()
  const time = rowTime(row)
  return (
    <div className="text-sm">
      <p title={row.sent_at ? t('history.sentAt', { time: formatDateTime(time) }) : t('history.planned', { time: formatDateTime(time) })}>
        {formatDateTime(time)}
      </p>
      <p className="text-xs text-muted-foreground">{formatRelative(time)}</p>
    </div>
  )
}

function Target({ row }: { row: PublicationRow }) {
  const { t } = useTranslation()
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1.5 font-medium">
        <span className="truncate">{row.chat_title}</span>
        {row.is_comment && <Badge variant="muted">{t('history.comment')}</Badge>}
        {row.message_url && (
          <a
            href={row.message_url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary"
            aria-label={t('history.openMessage')}
            title={t('history.openMessage')}
          >
            <ExternalLink className="size-3.5" />
          </a>
        )}
      </p>
      <p className="truncate text-xs text-muted-foreground">
        {row.chat_username ? `@${row.chat_username}` : t(`chatType.${row.chat_type}`)}
      </p>
    </div>
  )
}

function PostCell({ row }: { row: PublicationRow }) {
  const { t } = useTranslation()
  return (
    <Link to={`/posts/${row.post_id}`} className="block max-w-56 truncate hover:underline">
      {postName(row) || t('history.noPost')}
    </Link>
  )
}

function Sender({ row }: { row: PublicationRow }) {
  return (
    <div className="min-w-0 text-sm">
      <Link to={`/accounts/${row.account_id}`} className="hover:underline">
        {row.account_name}
      </Link>
      {row.campaign_id && (
        <p className="truncate text-xs text-muted-foreground">
          <Link to={`/campaigns/${row.campaign_id}`} className="hover:underline">
            {row.campaign_name}
          </Link>
        </p>
      )}
    </div>
  )
}

export function HistoryPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const [search, setSearch] = useState('')
  const [campaign, setCampaign] = useState(params.get('campaign_id') ?? '')
  const [account, setAccount] = useState(params.get('account_id') ?? '')
  const [status, setStatus] = useState<PublicationStatus | ''>('')
  const [errorCode, setErrorCode] = useState('')
  const [period, setPeriod] = useState<PeriodKey>('all')
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Map<number, PublicationRow>>(new Map())
  const [retrying, setRetrying] = useState<number[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [fast, setFast] = useState(false)
  const q = useDebounced(search.trim())

  // The period start is computed once per choice (not per render), or the query key would change every second.
  const dateFrom = useMemo(() => periodStart(period), [period])
  const base = useMemo(
    () => ({
      campaign_id: campaign ? [Number(campaign)] : undefined,
      account_id: account ? [Number(account)] : undefined,
      date_from: dateFrom,
      q: q || undefined,
    }),
    [campaign, account, dateFrom, q],
  )
  const filters = useMemo(
    () => ({
      ...base,
      status: status ? [status] : undefined,
      error_code: errorCode || undefined,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [base, status, errorCode, page],
  )

  const campaigns = useCampaigns({ limit: 200, offset: 0 })
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const summary = usePublicationSummary(base)
  const list = usePublications(filters, fast)

  useEffect(() => {
    if (!fast) return
    const id = setTimeout(() => setFast(false), FAST_POLL_MS)
    return () => clearTimeout(id)
  }, [fast])
  // Another list means another selection.
  useEffect(() => setSelected(new Map()), [base, status, errorCode, page])

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const counts = new Map((summary.data?.by_status ?? []).map((s) => [s.status, s.count]))
  const all = [...counts.values()].reduce((a, b) => a + b, 0)
  const anyFilter = Boolean(q || campaign || account || status || errorCode || period !== 'all')
  const retryable = items.filter((r) => r.can_retry)
  const allOnPage = retryable.length > 0 && retryable.every((r) => selected.has(r.id))

  function toggle(row: PublicationRow) {
    const next = new Map(selected)
    if (!next.delete(row.id)) next.set(row.id, row)
    setSelected(next)
  }

  function afterRetry(result: RetryResult) {
    const lines = [t('history.retryDone', { count: result.done.length })]
    if (result.skipped.length) {
      const names = result.skipped.map((s) => `#${s.id}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`)
      lines.push(t('history.retrySkipped', { items: names.join('; ') }))
    }
    setNotice(lines.join(' '))
    setSelected(new Map())
    setFast(true)
  }

  function resetFilters() {
    setSearch('')
    setCampaign('')
    setAccount('')
    setStatus('')
    setErrorCode('')
    setPeriod('all')
    setPage(0)
  }

  const checkbox = (row: PublicationRow) =>
    row.can_retry ? (
      <Checkbox aria-label={`#${row.id} ${row.chat_title}`} checked={selected.has(row.id)} onChange={() => toggle(row)} />
    ) : (
      <span className="block size-4" aria-hidden />
    )
  const retryButton = (row: PublicationRow) =>
    row.can_retry && (
      <Button variant="outline" size="sm" onClick={() => setRetrying([row.id])}>
        <RotateCw />
        {t('history.retry')}
      </Button>
    )

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('history.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('history.subtitle')}</p>
      </div>

      <div className="flex flex-wrap gap-2" role="group" aria-label={t('history.status')}>
        <Button
          variant={status === '' ? 'default' : 'outline'}
          size="sm"
          aria-pressed={status === ''}
          onClick={() => {
            setStatus('')
            setErrorCode('')
            setPage(0)
          }}
        >
          {t('history.all')} · {formatNumber(all)}
        </Button>
        {STATUSES.map((s) => (
          <Button
            key={s}
            variant={status === s ? 'default' : 'outline'}
            size="sm"
            aria-pressed={status === s}
            title={t(`history.statusHint.${s}`)}
            onClick={() => {
              setStatus(status === s ? '' : s)
              setErrorCode('')
              setPage(0)
            }}
          >
            {t(`history.statusLabel.${s}`)} · {formatNumber(counts.get(s) ?? 0)}
          </Button>
        ))}
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Input
          type="search"
          className="lg:col-span-2"
          placeholder={t('history.search')}
          aria-label={t('history.search')}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(0)
          }}
        />
        <Select
          aria-label={t('history.period')}
          value={period}
          onChange={(e) => {
            setPeriod(e.target.value as PeriodKey)
            setPage(0)
          }}
        >
          {PERIODS.map((p) => (
            <option key={p} value={p}>
              {t(`history.period${p[0].toUpperCase()}${p.slice(1)}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('history.error')}
          value={errorCode}
          onChange={(e) => {
            setErrorCode(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('history.anyError')}</option>
          {summary.data?.errors.map((e) => (
            <option key={e.code} value={e.code}>
              {errorLabel(t, e.code)} ({e.count})
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('history.campaign')}
          value={campaign}
          onChange={(e) => {
            setCampaign(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('history.anyCampaign')}</option>
          {campaigns.data?.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('history.account')}
          value={account}
          onChange={(e) => {
            setAccount(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('history.anyAccount')}</option>
          {accounts.data?.items.map((a) => (
            <option key={a.id} value={a.id}>
              {accountTitle(a)}
            </option>
          ))}
        </Select>
      </div>

      {selected.size > 0 && (
        <div className="sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2 shadow-sm">
          <span className="px-2 text-sm font-medium">{t('accounts.selected', { count: selected.size })}</span>
          <Button size="sm" onClick={() => setRetrying([...selected.keys()])}>
            <RotateCw />
            {t('history.retrySelected')}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setSelected(new Map())}>
            {t('accounts.clearSelection')}
          </Button>
        </div>
      )}

      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}
      {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}

      {list.isPending ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center gap-3 p-10 text-center">
          <History className="size-8 text-muted-foreground" aria-hidden />
          <p className="font-medium">{anyFilter ? t('history.nothingFound') : t('history.empty')}</p>
          {anyFilter ? (
            <Button variant="outline" size="sm" onClick={resetFilters}>
              {t('history.resetFilters')}
            </Button>
          ) : (
            <p className="text-sm text-muted-foreground">{t('history.emptyHint')}</p>
          )}
        </Card>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {t('history.ofTotal', { count: total })}
            {retryable.length > 0 && ` · ${t('history.selectable')}`}
          </p>
          <Card className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground uppercase">
                <tr>
                  <th className="w-10 p-3">
                    <Checkbox
                      aria-label={t('accounts.selectAll')}
                      checked={allOnPage}
                      disabled={retryable.length === 0}
                      onChange={(e) =>
                        setSelected(e.target.checked ? new Map(retryable.map((r) => [r.id, r])) : new Map())
                      }
                    />
                  </th>
                  <th className="p-3">{t('history.when')}</th>
                  <th className="p-3">{t('history.chat')}</th>
                  <th className="p-3">{t('history.post')}</th>
                  <th className="p-3">{t('history.account')}</th>
                  <th className="p-3">{t('history.result')}</th>
                  <th className="p-3" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((r) => (
                  <tr key={r.id} className={selected.has(r.id) ? 'bg-accent/50' : undefined}>
                    <td className="p-3">{checkbox(r)}</td>
                    <td className="p-3 whitespace-nowrap">
                      <When row={r} />
                    </td>
                    <td className="max-w-64 p-3">
                      <Target row={r} />
                    </td>
                    <td className="p-3">
                      <PostCell row={r} />
                    </td>
                    <td className="max-w-48 p-3">
                      <Sender row={r} />
                    </td>
                    <td className="p-3">
                      <Result row={r} />
                    </td>
                    <td className="p-3 text-right">{retryButton(r)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <div className="flex flex-col gap-2 md:hidden">
            {items.map((r) => (
              <Card key={r.id} className={`flex gap-3 p-3 ${selected.has(r.id) ? 'bg-accent/50' : ''}`}>
                {checkbox(r)}
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <Target row={r} />
                  <PostCell row={r} />
                  <Sender row={r} />
                  <Result row={r} />
                  <When row={r} />
                  {retryButton(r) || null}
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

      {retrying && (
        <RetryDialog open ids={retrying} onOpenChange={(o) => !o && setRetrying(null)} onDone={afterRetry} />
      )}
    </div>
  )
}
