import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import { Num, Pager } from './common'
import type { usePeriod } from './period'
import { useCampaignStats } from './queries'
import { formatRate } from './StatTile'
import { DetailLink } from './level'

const PAGE_SIZE = 50
export const campaignVariant = { draft: 'muted', active: 'success', paused: 'warning', finished: 'default' } as const

export function CampaignsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)
  useEffect(() => setPage(0), [period.query])
  const list = useCampaignStats({ ...period.query, limit: PAGE_SIZE, offset: page * PAGE_SIZE })
  const items = list.data?.items ?? []

  return (
    <div className="flex flex-col gap-3">
      {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}
      {list.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : items.length === 0 ? (
        <Card className="p-8 text-center text-sm text-muted-foreground">{t('analytics.noCampaigns')}</Card>
      ) : (
        <Card className={`overflow-x-auto ${list.isFetching ? 'opacity-60' : ''}`}>
          <table className="w-full text-left text-sm">
            <thead className="border-b text-xs text-muted-foreground uppercase">
              <tr>
                <th className="p-3">{t('analytics.cols.campaign')}</th>
                <th className="p-3 text-right">{t('analytics.cols.sent')}</th>
                <th className="p-3 text-right">{t('analytics.cols.failed')}</th>
                <th className="p-3 text-right">{t('analytics.cols.skipped')}</th>
                <th className="p-3 text-right">{t('analytics.cols.queued')}</th>
                <th className="p-3 text-right">{t('analytics.cols.success')}</th>
                <th className="p-3">{t('analytics.cols.nextRun')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {items.map((c) => (
                <tr key={c.id}>
                  <td className="p-3">
                    <DetailLink to={period.keep(`/analytics/campaigns/${c.id}`)} className="font-medium hover:underline">
                      {c.name}
                    </DetailLink>
                    <div className="mt-1">
                      <Badge variant={campaignVariant[c.status]}>{t(`campaignView.status.${c.status}`)}</Badge>
                    </div>
                  </td>
                  <td className="p-3 text-right"><Num value={c.totals.sent} /></td>
                  <td className="p-3 text-right"><Num value={c.totals.failed} tone="danger" /></td>
                  <td className="p-3 text-right"><Num value={c.totals.skipped} /></td>
                  <td className="p-3 text-right"><Num value={c.totals.queued} /></td>
                  <td className="p-3 text-right tabular-nums">{formatRate(c.totals.success_rate)}</td>
                  <td className="p-3 text-xs whitespace-nowrap">{c.status === 'active' ? formatDateTime(c.next_run_at) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      <Pager page={page} pageSize={PAGE_SIZE} total={list.data?.total ?? 0} shown={items.length} onPage={setPage} />
    </div>
  )
}
