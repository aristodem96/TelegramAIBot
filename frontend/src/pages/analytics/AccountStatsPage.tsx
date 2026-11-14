import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatDateTime, formatRelative } from '@/lib/format'

import { ErrorGroups, LastError, Num, Section, useDuration } from './common'
import { ActivityChart } from './ActivityChart'
import { DetailFrame, TotalsTiles } from './DetailParts'
import { IncidentsCard } from './IncidentsCard'
import { FilterBar } from './FilterBar'
import { usePeriod } from './period'
import { useAccountActivity, useAccountDetail } from './queries'
import { SeriesChart } from './SeriesChart'
import { formatRate } from './StatTile'

const CHATS_SHOWN = 15 // the problematic chats come first, so the rest is rarely needed

export function AccountStatsPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const period = usePeriod()
  const duration = useDuration()
  const [allChats, setAllChats] = useState(false)
  const detail = useAccountDetail(id, period.query)
  const activity = useAccountActivity(id, period.query)
  const a = detail.data

  return (
    <DetailFrame
      back={period.keep('/analytics/accounts')}
      title={a?.name ?? `#${id}`}
      badges={
        a && (
          <>
            {a.is_premium && <Badge variant="default">⭐ Premium</Badge>}
            <Badge variant={a.status === 'active' ? 'success' : a.status === 'paused' ? 'warning' : a.status === 'dead' ? 'danger' : 'muted'}>
              {t(`status.${a.status}`)}
            </Badge>
          </>
        )
      }
      actions={
        <Link to={`/accounts/${id}`} className="text-sm text-primary hover:underline">
          {t('analytics.openAccount')}
        </Link>
      }
      loading={detail.isPending}
      error={detail.error}
    >
      {a && (
        <>
          <FilterBar period={{ ...period, state: { ...period.state, premium: '' } }} />
          <TotalsTiles totals={a.totals} />
          <Section title={t('analytics.chart.title')}>
            <SeriesChart points={a.series} bucket={a.period.bucket} busy={detail.isFetching} />
          </Section>

          <Section title={t('analytics.limits.chartTitle')} hint={t('analytics.limits.chartHint')}>
            {activity.data ? (
              <ActivityChart data={activity.data} busy={activity.isFetching} />
            ) : (
              <p className="text-sm text-muted-foreground">{activity.error ? t('analytics.limits.loadFailed') : t('common.loading')}</p>
            )}
          </Section>
          {activity.data && <IncidentsCard incidents={activity.data.incidents} />}

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title={t('analytics.account.state')}>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
                <dt className="text-muted-foreground">{t('analytics.account.lastConnected')}</dt>
                <dd>{a.last_connected_at ? `${formatDateTime(a.last_connected_at)} · ${formatRelative(a.last_connected_at)}` : '—'}</dd>
                {a.status === 'paused' && (
                  <>
                    <dt className="text-muted-foreground">{t('analytics.account.pausedUntil')}</dt>
                    <dd>{formatDateTime(a.paused_until)}</dd>
                  </>
                )}
                <dt className="text-muted-foreground">Premium</dt>
                <dd>
                  {a.is_premium ? t('common.yes') : t('analytics.account.no')}
                  {a.premium_checked_at && (
                    <span className="text-xs text-muted-foreground"> · {t('analytics.account.checked', { time: formatRelative(a.premium_checked_at) })}</span>
                  )}
                </dd>
                <dt className="text-muted-foreground">{t('analytics.cols.flood')}</dt>
                <dd>
                  {a.flood.count > 0
                    ? t('analytics.flood.summary', { count: a.flood.count, time: duration(a.flood.seconds) })
                    : t('analytics.flood.none')}
                  {a.flood.last_at && (
                    <span className="text-xs text-muted-foreground"> · {t('analytics.flood.last', { time: formatRelative(a.flood.last_at) })}</span>
                  )}
                </dd>
                <dt className="text-muted-foreground">{t('analytics.cols.lastError')}</dt>
                <dd><LastError error={a.last_error} /></dd>
              </dl>
              {a.premium_history.length > 0 && (
                <div>
                  <h3 className="mb-1 text-sm font-medium">{t('analytics.account.premiumHistory')}</h3>
                  <ul className="text-sm text-muted-foreground">
                    {a.premium_history.map((p) => (
                      <li key={p.at}>
                        {formatDateTime(p.at)} — {p.is_premium ? t('analytics.account.gotPremium') : t('analytics.account.lostPremium')}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </Section>
            <Section title={t('analytics.errors.topTitle')}>
              <ErrorGroups groups={a.errors} />
            </Section>
          </div>

          {a.flood_events.length > 0 && (
            <Section title={t('analytics.account.floodEvents')}>
              <ul className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                {a.flood_events.map((f) => (
                  <li key={f.at} className="flex justify-between gap-2">
                    <span>{formatDateTime(f.at)}</span>
                    <span className="text-muted-foreground">{duration(f.seconds)}</span>
                  </li>
                ))}
              </ul>
            </Section>
          )}

          <Section
            title={t('analytics.account.chatsTitle')}
            hint={a.chat_stats_total > a.chat_stats.length ? t('analytics.account.chatsTruncated', { count: a.chat_stats.length, total: a.chat_stats_total }) : undefined}
          >
            <Card className="overflow-x-auto border-0 shadow-none">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground uppercase">
                  <tr>
                    <th className="py-2 pr-3">{t('analytics.cols.chat')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.state')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.sent')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.failed')}</th>
                    <th className="px-3 py-2 text-right">{t('analytics.cols.success')}</th>
                    <th className="px-3 py-2">{t('analytics.cols.lastError')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {(allChats ? a.chat_stats : a.chat_stats.slice(0, CHATS_SHOWN)).map((c) => (
                    <tr key={c.chat_id} className="align-top">
                      <td className="max-w-64 py-2 pr-3">
                        <Link to={period.keep(`/analytics/chats/${c.chat_id}`)} className="font-medium hover:underline">
                          {c.title}
                        </Link>
                        <p className="truncate text-xs text-muted-foreground">{c.username ? `@${c.username}` : t(`chatType.${c.type}`)}</p>
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1">
                          {!c.is_member && <Badge variant="muted">{t('analytics.state.left')}</Badge>}
                          {c.is_member && c.is_excluded && <Badge variant="muted" title={c.excluded_reason ?? undefined}>{t('analytics.state.excluded')}</Badge>}
                          {c.is_problem && <Badge variant="danger">{t('analytics.state.problem', { count: c.consecutive_errors })}</Badge>}
                          {c.can_write === false && <Badge variant="warning">{t('analytics.state.noWrite')}</Badge>}
                          {c.is_member && !c.is_excluded && !c.is_problem && c.can_write !== false && <Badge variant="success">{t('analytics.state.ok')}</Badge>}
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right"><Num value={c.totals.sent} /></td>
                      <td className="px-3 py-2 text-right"><Num value={c.totals.failed} tone="danger" /></td>
                      <td className="px-3 py-2 text-right tabular-nums">{formatRate(c.totals.success_rate)}</td>
                      <td className="px-3 py-2"><LastError error={c.last_error} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
            {a.chat_stats.length > CHATS_SHOWN && (
              <Button variant="outline" size="sm" className="self-start" onClick={() => setAllChats(!allChats)}>
                {allChats ? t('analytics.account.showFewer') : t('analytics.account.showAll', { count: a.chat_stats.length })}
              </Button>
            )}
          </Section>
        </>
      )}
    </DetailFrame>
  )
}
