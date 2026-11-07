import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'

import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { formatDateTime, formatNumber } from '@/lib/format'

import { campaignVariant } from './CampaignsTab'
import { ErrorGroups, Num, Section } from './common'
import { DetailFrame, TotalsTiles } from './DetailParts'
import { FilterBar } from './FilterBar'
import { usePeriod } from './period'
import { useCampaignDetail } from './queries'
import { SeriesChart } from './SeriesChart'
import { formatRate } from './StatTile'

export function CampaignStatsPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const period = usePeriod()
  const detail = useCampaignDetail(id, period.query)
  const c = detail.data

  return (
    <DetailFrame
      back={period.keep('/analytics/campaigns')}
      title={c?.name ?? `#${id}`}
      badges={c && <Badge variant={campaignVariant[c.status]}>{t(`campaignView.status.${c.status}`)}</Badge>}
      actions={
        <Link to={`/campaigns/${id}`} className="text-sm text-primary hover:underline">
          {t('analytics.openCampaign')}
        </Link>
      }
      loading={detail.isPending}
      error={detail.error}
    >
      {c && (
        <>
          <Section title={t('analytics.campaign.progress')} hint={t('analytics.campaign.progressHint')}>
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
              <span>
                {t('analytics.campaign.done', {
                  done: formatNumber(c.progress.sent + c.progress.failed + c.progress.skipped),
                  planned: formatNumber(c.progress.planned),
                })}
              </span>
              <span className="text-muted-foreground">{c.progress.percent_done == null ? '—' : `${formatNumber(c.progress.percent_done)}%`}</span>
            </div>
            <div
              className="flex h-2 overflow-hidden rounded-full bg-muted"
              role="img"
              aria-label={t('analytics.campaign.barLabel', { sent: c.progress.sent, failed: c.progress.failed, skipped: c.progress.skipped, queued: c.progress.queued })}
            >
              {(
                [
                  ['sent', 'var(--viz-sent)'],
                  ['failed', 'var(--viz-failed)'],
                  ['skipped', 'var(--viz-skipped)'],
                ] as const
              ).map(([k, color]) =>
                c.progress[k] > 0 ? (
                  <div key={k} className="mr-[2px] last:mr-0" style={{ width: `${(c.progress[k] / c.progress.planned) * 100}%`, background: color }} />
                ) : null,
              )}
            </div>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>{t('analytics.tiles.sent')}: {formatNumber(c.progress.sent)}</span>
              <span>{t('analytics.tiles.failed')}: {formatNumber(c.progress.failed)}</span>
              <span>{t('analytics.tiles.skipped')}: {formatNumber(c.progress.skipped)}</span>
              <span>{t('analytics.tiles.queued')}: {formatNumber(c.progress.queued)}</span>
            </div>
            {c.skipped_last_run > 0 && (
              <p className="text-xs text-muted-foreground">{t('analytics.campaign.skippedLastRun', { count: c.skipped_last_run })}</p>
            )}
          </Section>

          <FilterBar period={{ ...period, state: { ...period.state, premium: '' } }} />
          <TotalsTiles totals={c.totals} />
          <Section title={t('analytics.chart.title')}>
            <SeriesChart points={c.series} bucket={c.period.bucket} busy={detail.isFetching} />
          </Section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title={t('analytics.campaign.nextRuns')}>
              {c.next_runs.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t('analytics.campaign.noRuns')}</p>
              ) : (
                <ol className="flex flex-col gap-1 text-sm">
                  {c.next_runs.map((r) => (
                    <li key={r}>{formatDateTime(r)}</li>
                  ))}
                </ol>
              )}
            </Section>
            <Section title={t('analytics.errors.topTitle')}>
              <ErrorGroups groups={c.errors} />
            </Section>
          </div>

          <div className="grid gap-4 2xl:grid-cols-2">
            <Section title={t('analytics.campaign.byChat')}>
              <Card className="overflow-x-auto border-0 shadow-none">
                <table className="w-full text-left text-sm">
                  <thead className="border-b text-xs text-muted-foreground uppercase">
                    <tr>
                      <th className="py-2 pr-3">{t('analytics.cols.chat')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.sent')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.failed')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.success')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {c.by_chat.map((r) => (
                      <tr key={r.chat_id}>
                        <td className="max-w-56 truncate py-2 pr-3">
                          <Link to={period.keep(`/analytics/chats/${r.chat_id}`)} className="hover:underline">{r.title}</Link>
                        </td>
                        <td className="px-3 py-2 text-right"><Num value={r.totals.sent} /></td>
                        <td className="px-3 py-2 text-right"><Num value={r.totals.failed} tone="danger" /></td>
                        <td className="px-3 py-2 text-right tabular-nums">{formatRate(r.totals.success_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Card>
            </Section>
            <Section title={t('analytics.campaign.byAccount')}>
              <Card className="overflow-x-auto border-0 shadow-none">
                <table className="w-full text-left text-sm">
                  <thead className="border-b text-xs text-muted-foreground uppercase">
                    <tr>
                      <th className="py-2 pr-3">{t('analytics.cols.account')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.sent')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.failed')}</th>
                      <th className="px-3 py-2 text-right">{t('analytics.cols.success')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {c.by_account.map((r) => (
                      <tr key={r.account_id}>
                        <td className="py-2 pr-3">
                          <Link to={period.keep(`/analytics/accounts/${r.account_id}`)} className="hover:underline">{r.account_name}</Link>
                          {r.is_premium && <span className="ml-1.5 text-xs">⭐</span>}
                        </td>
                        <td className="px-3 py-2 text-right"><Num value={r.totals.sent} /></td>
                        <td className="px-3 py-2 text-right"><Num value={r.totals.failed} tone="danger" /></td>
                        <td className="px-3 py-2 text-right tabular-nums">{formatRate(r.totals.success_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Card>
            </Section>
          </div>
        </>
      )}
    </DetailFrame>
  )
}
