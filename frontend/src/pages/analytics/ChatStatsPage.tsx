import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'

import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import { ErrorGroups, Num, Section } from './common'
import { DetailFrame, TotalsTiles } from './DetailParts'
import { FilterBar } from './FilterBar'
import { usePeriod } from './period'
import { useChatDetail } from './queries'
import { SeriesChart } from './SeriesChart'
import { formatRate } from './StatTile'

export function ChatStatsPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const period = usePeriod()
  const detail = useChatDetail(id, period.query)
  const c = detail.data

  return (
    <DetailFrame
      back={period.keep('/analytics/chats')}
      title={c?.title ?? `#${id}`}
      badges={
        c && (
          <>
            <Badge variant="muted">{t(`chatType.${c.type}`)}</Badge>
            {c.username && <span className="text-sm text-muted-foreground">@{c.username}</span>}
          </>
        )
      }
      loading={detail.isPending}
      error={detail.error}
    >
      {c && (
        <>
          <FilterBar period={{ ...period, state: { ...period.state, premium: '' } }} />
          <TotalsTiles totals={c.totals} />
          <Section title={t('analytics.chart.title')}>
            <SeriesChart points={c.series} bucket={c.period.bucket} busy={detail.isFetching} />
          </Section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title={t('analytics.chat.limits')}>
              <div className="flex flex-wrap gap-1.5">
                {c.slowmode_seconds > 0 && <Badge variant="muted">{t('analytics.slowmode', { seconds: c.slowmode_seconds })}</Badge>}
                {c.restrictions.map((r) => (
                  <Badge key={r} variant="warning">{t(`analytics.restriction.${r}`, { defaultValue: r })}</Badge>
                ))}
                {c.slowmode_seconds === 0 && c.restrictions.length === 0 && (
                  <span className="text-sm text-muted-foreground">{t('analytics.chat.noLimits')}</span>
                )}
              </div>
              <p className="text-sm text-muted-foreground">
                {t('analytics.chatAccounts', { total: c.accounts, senders: c.senders })}
                {c.members_count != null && ` · ${t('analytics.chat.members', { count: c.members_count })}`}
              </p>
              <p className="text-sm text-muted-foreground">
                {t('analytics.cols.lastSuccess')}: {formatDateTime(c.last_success_at)}
              </p>
            </Section>
            <Section title={t('analytics.errors.topTitle')}>
              <ErrorGroups groups={c.errors} />
            </Section>
          </div>

          <Section title={t('analytics.chat.accountsTitle')}>
            <Card className="overflow-x-auto border-0 shadow-none">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground uppercase">
                  <tr>
                    <th className="py-2 pr-3">{t('analytics.cols.account')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.state')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.sent')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.failed')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.success')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.lastSuccess')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {c.account_stats.map((a) => (
                    <tr key={a.account_id}>
                      <td className="py-2 pr-3">
                        <Link to={period.keep(`/analytics/accounts/${a.account_id}`)} className="font-medium hover:underline">
                          {a.account_name}
                        </Link>
                        {a.is_premium && <span className="ml-1.5 text-xs">⭐</span>}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1">
                          {!a.is_member && <Badge variant="muted">{t('analytics.state.left')}</Badge>}
                          {a.is_member && a.is_excluded && <Badge variant="muted" title={a.excluded_reason ?? undefined}>{t('analytics.state.excluded')}</Badge>}
                          {a.is_problem && <Badge variant="danger">{t('analytics.state.problem', { count: a.consecutive_errors })}</Badge>}
                          {a.can_write === false && <Badge variant="warning">{t('analytics.state.noWrite')}</Badge>}
                          {a.is_member && !a.is_excluded && !a.is_problem && a.can_write !== false && <Badge variant="success">{t('analytics.state.ok')}</Badge>}
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right"><Num value={a.totals.sent} /></td>
                      <td className="px-3 py-2 text-right"><Num value={a.totals.failed} tone="danger" /></td>
                      <td className="px-3 py-2 text-right tabular-nums">{formatRate(a.totals.success_rate)}</td>
                      <td className="px-3 py-2 text-xs whitespace-nowrap">{formatDateTime(a.last_success_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          </Section>
        </>
      )}
    </DetailFrame>
  )
}
