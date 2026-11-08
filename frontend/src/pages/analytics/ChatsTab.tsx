import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { LastError, Num, Pager, useDebounced } from './common'
import type { usePeriod } from './period'
import { useChatStats, type ChatListFilters } from './queries'
import { formatRate } from './StatTile'
import { DetailLink } from './level'

const PAGE_SIZE = 50

export function ChatsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [type, setType] = useState('')
  const [sort, setSort] = useState<NonNullable<ChatListFilters['sort']>>('failed')
  const [page, setPage] = useState(0)
  const q = useDebounced(search.trim())
  useEffect(() => setPage(0), [q, type, sort, period.query])

  const list = useChatStats({
    ...period.query,
    q: q || undefined,
    type: type ? [type as 'group'] : undefined,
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
          placeholder={t('analytics.searchChat')}
          aria-label={t('analytics.searchChat')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Select className="w-auto" aria-label={t('analytics.cols.type')} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">{t('analytics.anyType')}</option>
          {(['supergroup', 'group', 'channel'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`chatType.${s}`)}
            </option>
          ))}
        </Select>
        <Select className="w-auto" aria-label={t('analytics.sort.label')} value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>
          {(['failed', 'sent', 'title'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`analytics.sort.chat.${s}`)}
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
                <th className="p-3">{t('analytics.cols.chat')}</th>
                <th className="p-3">{t('analytics.cols.accounts')}</th>
                <th className="p-3 text-right">{t('analytics.cols.sent')}</th>
                <th className="p-3 text-right">{t('analytics.cols.failed')}</th>
                <th className="p-3 text-right">{t('analytics.cols.success')}</th>
                <th className="p-3">{t('analytics.cols.restrictions')}</th>
                <th className="p-3">{t('analytics.cols.lastSuccess')}</th>
                <th className="p-3">{t('analytics.cols.lastError')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {items.map((c) => (
                <tr key={c.id}>
                  <td className="max-w-64 p-3">
                    <DetailLink to={period.keep(`/analytics/chats/${c.id}`)} className="font-medium hover:underline">
                      {c.title}
                    </DetailLink>
                    <p className="truncate text-xs text-muted-foreground">
                      {c.username ? `@${c.username}` : t(`chatType.${c.type}`)}
                    </p>
                  </td>
                  <td className="p-3 text-xs whitespace-nowrap">
                    {t('analytics.chatAccounts', { total: c.accounts, senders: c.senders })}
                    {c.excluded > 0 && <p className="text-muted-foreground">{t('analytics.excludedN', { count: c.excluded })}</p>}
                    {c.blocked > 0 && <p className="text-destructive">{t('analytics.blockedN', { count: c.blocked })}</p>}
                  </td>
                  <td className="p-3 text-right"><Num value={c.totals.sent} /></td>
                  <td className="p-3 text-right"><Num value={c.totals.failed} tone="danger" /></td>
                  <td className="p-3 text-right tabular-nums">{formatRate(c.totals.success_rate)}</td>
                  <td className="p-3">
                    <div className="flex max-w-56 flex-wrap gap-1">
                      {c.slowmode_seconds > 0 && <Badge variant="muted">{t('analytics.slowmode', { seconds: c.slowmode_seconds })}</Badge>}
                      {c.restrictions.map((r) => (
                        <Badge key={r} variant="warning">{t(`analytics.restriction.${r}`, { defaultValue: r })}</Badge>
                      ))}
                      {c.slowmode_seconds === 0 && c.restrictions.length === 0 && <span className="text-muted-foreground">—</span>}
                    </div>
                  </td>
                  <td className="p-3 text-xs whitespace-nowrap">{formatDateTime(c.last_success_at)}</td>
                  <td className="p-3"><LastError error={c.last_error} /></td>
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
