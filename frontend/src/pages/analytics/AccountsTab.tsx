import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatRelative } from '@/lib/format'

import { LastError, Num, Pager, useDebounced, useDuration } from './common'
import type { usePeriod } from './period'
import { useAccountStats, type AccountListFilters } from './queries'
import { formatRate } from './StatTile'
import { DetailLink } from './level'

const PAGE_SIZE = 50
const statusVariant = { active: 'success', paused: 'warning', dead: 'danger', disconnected: 'muted' } as const

export function AccountsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const duration = useDuration()
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState<NonNullable<AccountListFilters['sort']>>('problems')
  const [page, setPage] = useState(0)
  const q = useDebounced(search.trim())
  useEffect(() => setPage(0), [q, status, sort, period.query])

  const list = useAccountStats({
    ...period.query,
    q: q || undefined,
    status: status ? [status as 'active'] : undefined,
    sort,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  })
  const items = list.data?.items ?? []

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        <Input
          type="search"
          className="w-full sm:w-64"
          placeholder={t('analytics.search')}
          aria-label={t('analytics.search')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Select className="w-auto" aria-label={t('analytics.cols.status')} value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">{t('analytics.anyStatus')}</option>
          {(['active', 'paused', 'dead', 'disconnected'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`status.${s}`)}
            </option>
          ))}
        </Select>
        <Select className="w-auto" aria-label={t('analytics.sort.label')} value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>
          {(['problems', 'name', 'sent', 'success_rate'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`analytics.sort.${s}`)}
            </option>
          ))}
        </Select>
      </div>
      {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}
      {list.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : items.length === 0 ? (
        <Card className="p-8 text-center text-sm text-muted-foreground">{t('analytics.nothing')}</Card>
      ) : (
        <Card className={`overflow-x-auto ${list.isFetching ? 'opacity-60' : ''}`}>
          <table className="w-full min-w-[920px] text-left text-sm">
            <thead className="border-b text-xs text-muted-foreground uppercase">
              <tr>
                <th className="p-3">{t('analytics.cols.account')}</th>
                <th className="p-3 text-right">{t('analytics.cols.sent')}</th>
                <th className="p-3 text-right">{t('analytics.cols.failed')}</th>
                <th className="p-3 text-right">{t('analytics.cols.skipped')}</th>
                <th className="p-3 text-right">{t('analytics.cols.success')}</th>
                <th className="p-3">{t('analytics.cols.flood')}</th>
                <th className="p-3">{t('analytics.cols.chats')}</th>
                <th className="p-3">{t('analytics.cols.lastError')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {items.map((a) => (
                <tr key={a.id}>
                  <td className="min-w-44 p-3">
                    <DetailLink to={period.keep(`/analytics/accounts/${a.id}`)} className="font-medium hover:underline">
                      {a.name}
                    </DetailLink>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      {a.is_premium && <Badge variant="default">⭐ Premium</Badge>}
                      <Badge variant={statusVariant[a.status]}>{t(`status.${a.status}`)}</Badge>
                      {a.status === 'paused' && a.paused_until && (
                        <span className="text-xs text-muted-foreground">{t('status.until', { time: formatRelative(a.paused_until) })}</span>
                      )}
                    </div>
                  </td>
                  <td className="p-3 text-right"><Num value={a.totals.sent} /></td>
                  <td className="p-3 text-right"><Num value={a.totals.failed} tone="danger" /></td>
                  <td className="p-3 text-right"><Num value={a.totals.skipped} /></td>
                  <td className="p-3 text-right tabular-nums">{formatRate(a.totals.success_rate)}</td>
                  <td className="p-3 text-xs whitespace-nowrap">
                    {a.flood.count > 0 ? t('analytics.flood.summary', { count: a.flood.count, time: duration(a.flood.seconds) }) : '—'}
                  </td>
                  <td className="min-w-40 p-3 text-xs">
                    {t('analytics.chatsBlock', { active: a.chats.active, excluded: a.chats.excluded, problem: a.chats.problem })}
                  </td>
                  <td className="p-3"><LastError error={a.last_error} /></td>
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
