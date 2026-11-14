import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { formatNumber } from '@/lib/format'

import { Section, useDuration } from './analytics/common'
import { ProblemsCard } from './analytics/ProblemsCard'
import { FilterBar } from './analytics/FilterBar'
import { usePeriod } from './analytics/period'
import { ActiveTasks } from './tasks/ActiveTasks'
import { useAccountStats, useOverview } from './analytics/queries'
import { SeriesChart } from './analytics/SeriesChart'
import { formatRate, StatTile } from './analytics/StatTile'

/** Counts of things in a row of "label  number" lines, each leading to the page that lists them. */
function CountList({ rows }: { rows: { label: string; value: number; to?: string; tone?: 'danger' | 'warning' }[] }) {
  return (
    <ul className="flex flex-col divide-y text-sm">
      {rows.map((r) => (
        <li key={r.label} className="flex items-center justify-between py-1.5">
          {r.to ? (
            <Link to={r.to} className="hover:underline">
              {r.label}
            </Link>
          ) : (
            <span>{r.label}</span>
          )}
          <span className={`tabular-nums ${r.tone === 'danger' && r.value > 0 ? 'font-medium text-destructive' : ''}`}>
            {formatNumber(r.value)}
          </span>
        </li>
      ))}
    </ul>
  )
}

/** Accounts that need a look: not working, or with failed sends in the period (the worst first). */
function Attention({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const duration = useDuration()
  const stats = useAccountStats({ ...period.query, sort: 'problems', limit: 50, offset: 0 })
  const rows = (stats.data?.items ?? []).filter((a) => a.status !== 'active' || a.totals.failed > 0).slice(0, 6)
  return (
    <Section title={t('dashboard.attention')} hint={t('dashboard.attentionHint')}>
      {stats.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('dashboard.attentionEmpty')}</p>
      ) : (
        <ul className="flex flex-col divide-y">
          {rows.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <Link to={period.keep(`/analytics/accounts/${a.id}`)} className="font-medium hover:underline">
                {a.name}
              </Link>
              <span className="flex flex-wrap items-center gap-2">
                {a.status !== 'active' && <Badge variant={a.status === 'paused' ? 'warning' : 'danger'}>{t(`status.${a.status}`)}</Badge>}
                {a.totals.failed > 0 && (
                  <span className="text-xs text-destructive">{t('dashboard.failedCount', { count: a.totals.failed })}</span>
                )}
                {a.flood.count > 0 && (
                  <span className="text-xs text-muted-foreground">
                    {t('analytics.flood.summary', { count: a.flood.count, time: duration(a.flood.seconds) })}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

export function DashboardPage() {
  const { t } = useTranslation()
  const period = usePeriod()
  const overview = useOverview(period.query)
  const data = overview.data

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('nav.dashboard')}</h1>
        <p className="text-sm text-muted-foreground">{t('dashboard.subtitle')}</p>
      </div>
      <ProblemsCard keep={period.keep} />
      <ActiveTasks />
      <FilterBar period={period} />
      {overview.error && <Alert>{errorMessage(t, overview.error)}</Alert>}
      {!data ? (
        !overview.error && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
            <Loader2 className="size-4 animate-spin" />
            {t('common.loading')}
          </div>
        )
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
            <StatTile label={t('analytics.tiles.sent')} value={data.totals.sent} />
            <StatTile label={t('analytics.tiles.failed')} value={data.totals.failed} tone="danger" to={period.keep('/analytics/errors')} />
            <StatTile label={t('analytics.tiles.skipped')} value={data.totals.skipped} />
            <StatTile label={t('analytics.tiles.queued')} value={data.totals.queued} hint={t('analytics.tiles.queuedHint')} />
            <StatTile
              label={t('analytics.tiles.successRate')}
              value={formatRate(data.totals.success_rate)}
              hint={t('analytics.tiles.successRateHint')}
            />
          </div>

          <Section title={t('analytics.chart.title')}>
            <SeriesChart points={data.series} bucket={data.period.bucket} busy={overview.isFetching} />
          </Section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title={t('analytics.accounts.title')}>
              <CountList
                rows={[
                  { label: t('analytics.accounts.active'), value: data.accounts.active, to: '/accounts' },
                  { label: t('analytics.accounts.paused'), value: data.accounts.paused },
                  { label: t('analytics.accounts.dead'), value: data.accounts.dead, tone: 'danger' },
                  { label: t('analytics.accounts.disconnected'), value: data.accounts.disconnected },
                  { label: t('analytics.accounts.premium'), value: data.accounts.premium },
                  { label: t('analytics.accounts.regular'), value: data.accounts.regular },
                ]}
              />
            </Section>
            <Section title={t('analytics.campaigns.title')}>
              <CountList
                rows={[
                  { label: t('analytics.campaigns.active'), value: data.campaigns.active, to: '/campaigns' },
                  { label: t('analytics.campaigns.paused'), value: data.campaigns.paused },
                  { label: t('analytics.campaigns.draft'), value: data.campaigns.draft },
                  { label: t('analytics.campaigns.finished'), value: data.campaigns.finished },
                ]}
              />
            </Section>
          </div>

          <Attention period={period} />
          <p className="text-xs text-muted-foreground">
            <Link to={period.keep('/analytics/accounts')} className="text-primary hover:underline">
              {t('dashboard.more')}
            </Link>
          </p>
        </>
      )}
    </div>
  )
}
