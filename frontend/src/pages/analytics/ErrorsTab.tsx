import { useQueryClient } from '@tanstack/react-query'
import { Ban, DoorOpen, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { formatDateTime } from '@/lib/format'
import { LeaveDialog } from '@/pages/chats/LeaveDialog'
import { useChatAction } from '@/pages/chats/queries'
import { usePublications } from '@/pages/history/queries'
import { explainError } from '@/pages/history/state'

import { ErrorGroups, Pager, Section } from './common'
import type { usePeriod } from './period'
import { useErrorSummary } from './queries'

const PAGE_SIZE = 25
const CHAT_LEVEL = ['chat_forbidden', 'chat_gone'] // errors that sit in the (account, group) pair: excluding / leaving helps
type Pair = { account_id: number; chat_id: number }
const pairKey = (p: Pair) => `${p.account_id}:${p.chat_id}`

/** Why sends fail: kinds of errors (top reasons) and the journal of every failed or delayed send, with the reason explained. */
export function ErrorsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const [code, setCode] = useState<string | undefined>()
  const [page, setPage] = useState(0)
  useEffect(() => {
    setCode(undefined)
    setPage(0)
  }, [period.query])

  const [selected, setSelected] = useState<Map<string, Pair>>(new Map())
  const [leaving, setLeaving] = useState<Pair[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const client = useQueryClient()
  const action = useChatAction()
  useEffect(() => setSelected(new Map()), [code, page, period.query])

  const summary = useErrorSummary(period.query)
  const chatLevel = new Set((summary.data?.groups ?? []).filter((g) => g.category && CHAT_LEVEL.includes(g.category)).map((g) => g.code))
  const bounds = summary.data?.period
  const journal = usePublications(
    {
      status: ['failed', 'retry'],
      error_code: code,
      date_from: bounds?.date_from,
      date_to: bounds?.date_to,
      premium: period.query.premium,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    },
    false,
    Boolean(bounds),
  )
  const rows = journal.data?.items ?? []
  const actionable = rows.filter((r) => r.error_code && chatLevel.has(r.error_code))

  function report(result: { done: unknown[]; skipped: unknown[] }) {
    setNotice(t('analytics.errors.actionDone', { done: result.done.length, skipped: result.skipped.length }))
    setSelected(new Map())
    client.invalidateQueries({ queryKey: ['analytics'] })
    client.invalidateQueries({ queryKey: ['publications'] })
  }
  function exclude(pairs: Pair[]) {
    action.mutate({ action: 'exclude', items: pairs, reason: t('analytics.errors.excludeReason') }, { onSuccess: report })
  }
  const pairOf = (r: { account_id: number; chat_id: number }): Pair => ({ account_id: r.account_id, chat_id: r.chat_id })
  const chosen = [...selected.values()]

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <Section title={t('analytics.errors.topTitle')} hint={t('analytics.errors.topHint', { count: summary.data?.total ?? 0 })}>
        {summary.error && <Alert>{errorMessage(t, summary.error)}</Alert>}
        {summary.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : (
          <ErrorGroups
            groups={summary.data?.groups ?? []}
            active={code}
            onPick={(c) => {
              setCode(c)
              setPage(0)
            }}
          />
        )}
      </Section>

      <Section title={t('analytics.errors.journal')} hint={code ? t('analytics.errors.filtered') : undefined}>
        {journal.error && <Alert>{errorMessage(t, journal.error)}</Alert>}
        {action.error && <Alert>{errorMessage(t, action.error)}</Alert>}
        {notice && (
          <p role="status" className="text-sm text-primary">
            {notice}
          </p>
        )}
        {chosen.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2">
            <span className="px-2 text-sm font-medium">{t('analytics.errors.selected', { count: chosen.length })}</span>
            <Button size="sm" variant="outline" disabled={action.isPending} onClick={() => exclude(chosen)}>
              <Ban />
              {t('analytics.errors.exclude')}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setLeaving(chosen)}>
              <DoorOpen />
              {t('analytics.errors.leave')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setSelected(new Map())}>
              {t('accounts.clearSelection')}
            </Button>
          </div>
        )}
        {journal.isPending && Boolean(bounds) ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('analytics.errors.none')}</p>
        ) : (
          <>
            <Card className={`overflow-x-auto border-0 shadow-none ${journal.isFetching ? 'opacity-60' : ''}`}>
              <table className="w-full text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground uppercase">
                  <tr>
                    <th className="w-8 py-2 pr-2">
                      <Checkbox
                        aria-label={t('accounts.selectAll')}
                        disabled={actionable.length === 0}
                        checked={actionable.length > 0 && actionable.every((r) => selected.has(pairKey(pairOf(r))))}
                        onChange={(e) =>
                          setSelected(e.target.checked ? new Map(actionable.map((r) => [pairKey(pairOf(r)), pairOf(r)])) : new Map())
                        }
                      />
                    </th>
                    <th className="py-2 pr-3">{t('analytics.errors.time')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.account')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.chat')}</th>
                    <th className="px-3 py-2">{t('analytics.errors.reason')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {rows.map((r) => (
                    <tr key={r.id} className="align-top">
                      <td className="py-2 pr-2">
                        {r.error_code && chatLevel.has(r.error_code) ? (
                          <Checkbox
                            aria-label={`${r.account_name} — ${r.chat_title}`}
                            checked={selected.has(pairKey(pairOf(r)))}
                            onChange={() => {
                              const next = new Map(selected)
                              if (!next.delete(pairKey(pairOf(r)))) next.set(pairKey(pairOf(r)), pairOf(r))
                              setSelected(next)
                            }}
                          />
                        ) : null}
                      </td>
                      <td className="py-2 pr-3 text-xs whitespace-nowrap">{formatDateTime(r.scheduled_at)}</td>
                      <td className="px-3 py-2">
                        <Link to={period.keep(`/analytics/accounts/${r.account_id}`)} className="hover:underline">
                          {r.account_name}
                        </Link>
                        {r.campaign_id && (
                          <p className="text-xs text-muted-foreground">
                            <Link to={period.keep(`/analytics/campaigns/${r.campaign_id}`)} className="hover:underline">
                              {r.campaign_name}
                            </Link>
                          </p>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <Link to={period.keep(`/analytics/chats/${r.chat_id}`)} className="hover:underline">
                          {r.chat_title}
                        </Link>
                      </td>
                      <td className="px-3 py-2 text-xs">
                        <Badge variant={r.status === 'failed' ? 'danger' : 'warning'}>{t(`history.statusLabel.${r.status}`)}</Badge>
                        <p className="mt-1 max-w-80">{r.error_code ? explainError(t, r.error_code, r.error_text) : ''}</p>
                        {r.error_code && chatLevel.has(r.error_code) && (
                          <div className="mt-2 flex flex-wrap gap-2">
                            <Button size="sm" variant="outline" disabled={action.isPending} onClick={() => exclude([pairOf(r)])}>
                              <Ban />
                              {t('analytics.errors.exclude')}
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => setLeaving([pairOf(r)])}>
                              <DoorOpen />
                              {t('analytics.errors.leave')}
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
            <p className="text-xs text-muted-foreground">
              {t('analytics.errors.ofTotal', { count: journal.data?.total ?? 0 })} ·{' '}
              <Link to="/history" className="text-primary hover:underline">
                {t('analytics.errors.openHistory')}
              </Link>
            </p>
            <Pager page={page} pageSize={PAGE_SIZE} total={journal.data?.total ?? 0} shown={rows.length} onPage={setPage} />
          </>
        )}
      </Section>
      {leaving && <LeaveDialog open items={leaving} onOpenChange={(o) => !o && setLeaving(null)} onDone={report} />}
    </div>
  )
}
