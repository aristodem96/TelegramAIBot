import { Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import { useBatches } from './queries'
import { batchStatusVariant } from './state'

const PAGE = 20

/** History of bulk profile changes (drafts, running, finished, rollbacks) and the way to start a new one. */
export function ProfilesPage() {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)
  const batches = useBatches(PAGE, page * PAGE)
  const total = batches.data?.total ?? 0
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">{t('nav.profiles')}</h1>
          <p className="text-sm text-muted-foreground">{t('profiles.intro')}</p>
        </div>
        <Button asChild>
          <Link to="/profiles/new">
            <Plus />
            {t('profiles.new')}
          </Link>
        </Button>
      </div>
      {batches.error && <Alert>{errorMessage(t, batches.error)}</Alert>}
      {batches.isPending ? (
        <Loader2 className="size-5 animate-spin" aria-label={t('common.loading')} />
      ) : total === 0 ? (
        <p className="text-sm text-muted-foreground">{t('profiles.empty_history')}</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {batches.data?.items.map((b) => (
            <li key={b.id}>
              <Card className="p-4">
                <Link to={`/profiles/${b.id}`} className="flex flex-col gap-2 outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{t('profiles.batchTitle', { id: b.id })}</span>
                    <Badge variant={batchStatusVariant[b.status]}>{t(`profiles.status.${b.status}`)}</Badge>
                    {b.reverts_batch_id && <Badge variant="muted">{t('profiles.rollbackOf', { id: b.reverts_batch_id })}</Badge>}
                    {b.reverted_by_batch_id && <Badge variant="muted">{t('profiles.rolledBackBy', { id: b.reverted_by_batch_id })}</Badge>}
                    <span className="text-xs text-muted-foreground">{formatDateTime(b.created_at)}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>{t('profiles.accountsCount', { count: b.total })}</span>
                    {b.fields.map((f) => (
                      <Badge key={f} variant="muted">
                        {t(`profiles.field.${f}`)}
                      </Badge>
                    ))}
                    {b.status !== 'draft' && (
                      <span>{t('profiles.counts', { done: b.done, failed: b.failed, skipped: b.skipped, pending: b.pending, total: b.total })}</span>
                    )}
                  </div>
                  {b.note && <p className="text-sm">{b.note}</p>}
                </Link>
              </Card>
            </li>
          ))}
        </ul>
      )}
      {total > PAGE && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            {t('common.back')}
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
    </div>
  )
}
