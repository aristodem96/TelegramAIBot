import { AlertTriangle, Loader2, MessageSquareQuote, Plus, Sparkles } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatDateTime, formatRelative } from '@/lib/format'

import { ControlButtons } from './ControlButtons'
import { statusVariant } from './labels'
import { useCampaigns, type Campaign, type CampaignStatus } from './queries'

const PAGE_SIZE = 20
const STATUSES: CampaignStatus[] = ['draft', 'active', 'paused', 'finished']

function CampaignRow({ c, onResult }: { c: Campaign; onResult: (m: string) => void }) {
  const { t } = useTranslation()
  const skipped = c.last_run?.skipped_total ?? 0
  return (
    <Card className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2">
            <Link to={`/campaigns/${c.id}`} className="font-medium hover:underline">
              {c.name}
            </Link>
            <Badge variant={statusVariant[c.status]}>{t(`campaignView.status.${c.status}`)}</Badge>
            {c.ai_mode !== 'off' && <Badge variant="muted">AI · {t(`campaignView.aiModes.${c.ai_mode}`)}</Badge>}
          </p>
          <p className="text-xs text-muted-foreground">
            {t(`campaignView.types.${c.schedule_type}`)} · {t(`campaignForm.modes.${c.target_mode}`)}
            {c.status === 'active' && c.next_run_at && ` · ${t('campaignView.nextRun', { time: formatRelative(c.next_run_at) })}`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <ControlButtons id={c.id} status={c.status} onResult={onResult} />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span>{c.ai_mode === 'off' ? t('campaignView.postsCount', { count: c.posts_count }) : t('campaignView.aiPosts')}</span>
        <span>{t('campaignView.accountsCount', { count: c.accounts_count })}</span>
        <span>{t('campaignView.targetsCount', { count: c.targets_count })}</span>
        <span className="text-emerald-600 dark:text-emerald-400">{t('campaignView.sent', { count: c.stats.sent })}</span>
        {c.stats.failed > 0 && <span className="text-destructive">{t('campaignView.failed', { count: c.stats.failed })}</span>}
        {c.stats.pending > 0 && <span>{t('campaignView.queued', { count: c.stats.pending })}</span>}
        {c.last_run_at && <span title={formatDateTime(c.last_run_at)}>{t('campaignView.lastRun', { time: formatRelative(c.last_run_at) })}</span>}
      </div>

      {(skipped > 0 || c.pending_review > 0) && (
        <div className="flex flex-wrap gap-2">
          {skipped > 0 && (
            <Link to={`/campaigns/${c.id}`}>
              <Badge variant="warning">
                <AlertTriangle className="size-3" />
                {t('campaignView.skippedTargets', { count: skipped })}
              </Badge>
            </Link>
          )}
          {c.pending_review > 0 && (
            <Link to={`/campaigns/${c.id}#review`}>
              <Badge variant="default">
                <MessageSquareQuote className="size-3" />
                {t('campaignView.toReview', { count: c.pending_review })}
              </Badge>
            </Link>
          )}
        </div>
      )}
    </Card>
  )
}

export function CampaignsPage() {
  const { t } = useTranslation()
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  useEffect(() => {
    const id = setTimeout(() => {
      setQ(search.trim())
      setPage(0)
    }, 300)
    return () => clearTimeout(id)
  }, [search])

  const filters = useMemo(
    () => ({ status: (status || undefined) as CampaignStatus | undefined, q: q || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
    [status, q, page],
  )
  const list = useCampaigns(filters)
  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const toReview = items.filter((c) => c.pending_review > 0)

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('nav.campaigns')}</h1>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <Link to="/campaigns/ai">
              <Sparkles />
              {t('aiChat.create')}
            </Link>
          </Button>
          <Button asChild>
            <Link to="/campaigns/new">
              <Plus />
              {t('campaignView.new')}
            </Link>
          </Button>
        </div>
      </div>

      {toReview.length > 0 && (
        <Alert className="border-primary/40 bg-primary/5 text-foreground">
          {t('campaignView.reviewBanner', { count: toReview.reduce((n, c) => n + c.pending_review, 0) })}{' '}
          {toReview.map((c) => (
            <Link key={c.id} to={`/campaigns/${c.id}#review`} className="mr-2 underline">
              {c.name}
            </Link>
          ))}
        </Alert>
      )}

      <div className="grid gap-2 sm:grid-cols-[1fr_12rem]">
        <Input type="search" aria-label={t('campaignView.search')} placeholder={t('campaignView.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select aria-label={t('accounts.status')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(0) }}>
          <option value="">{t('accounts.anyStatus')}</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`campaignView.status.${s}`)}
            </option>
          ))}
        </Select>
      </div>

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
        <Card className="flex flex-col items-center gap-2 p-10 text-center">
          <p className="font-medium">{q || status ? t('campaignView.nothingFound') : t('campaignView.empty')}</p>
          {!q && !status && <p className="text-sm text-muted-foreground">{t('campaignView.emptyHint')}</p>}
        </Card>
      ) : (
        <div className="flex flex-col gap-3">
          {items.map((c) => (
            <CampaignRow key={c.id} c={c} onResult={setNotice} />
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">{t('accounts.range', { from: page * PAGE_SIZE + 1, to: page * PAGE_SIZE + items.length, total })}</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {t('common.back')}
            </Button>
            <Button variant="outline" size="sm" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
              {t('common.next')}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
