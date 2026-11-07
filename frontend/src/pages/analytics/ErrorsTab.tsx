import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'
import { usePublications } from '@/pages/history/queries'
import { explainError } from '@/pages/history/state'

import { ErrorGroups, Pager, Section } from './common'
import type { usePeriod } from './period'
import { useErrorSummary } from './queries'

const PAGE_SIZE = 25

/** Why sends fail: kinds of errors (top reasons) and the journal of every failed or delayed send, with the reason explained. */
export function ErrorsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const [code, setCode] = useState<string | undefined>()
  const [page, setPage] = useState(0)
  useEffect(() => {
    setCode(undefined)
    setPage(0)
  }, [period.query])

  const summary = useErrorSummary(period.query)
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
                    <th className="py-2 pr-3">{t('analytics.errors.time')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.account')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.chat')}</th>
                    <th className="px-3 py-2">{t('analytics.errors.reason')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {rows.map((r) => (
                    <tr key={r.id} className="align-top">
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
    </div>
  )
}
