import { Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'

import {
  useAddRecipients,
  useClearRecipients,
  useRecipientCounts,
  useRecipients,
  type CampaignDetail,
  type RecipientStatus,
  type RecipientsAdded,
} from './queries'

const STATUSES: RecipientStatus[] = ['pending', 'queued', 'sent', 'failed', 'skipped']
const PAGE = 20
const VARIANT = { pending: 'muted', queued: 'default', sent: 'success', failed: 'danger', skipped: 'warning' } as const

/** The campaign's list of people for private messages: counts, who got what, add more, clear the unsent (ADR-044). */
export function RecipientsCard({ campaign: c }: { campaign: CampaignDetail }) {
  const { t } = useTranslation()
  const running = c.status === 'active'
  const [status, setStatus] = useState<RecipientStatus | undefined>(undefined)
  const [page, setPage] = useState(0)
  const [text, setText] = useState('')
  const [report, setReport] = useState<RecipientsAdded | null>(null)
  const counts = useRecipientCounts(c.id, running)
  const list = useRecipients(c.id, status, PAGE, page * PAGE, running)
  const add = useAddRecipients()
  const clear = useClearRecipients(c.id)
  const total = list.data?.total ?? 0

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('direct.title', { count: c.recipients_total })}</CardTitle>
        <CardDescription>{t('direct.cardHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {counts.data && (
          <div className="flex flex-wrap gap-2">
            {STATUSES.map((s) => (
              <Button key={s} type="button" size="sm" variant={status === s ? 'default' : 'outline'} onClick={() => { setStatus(status === s ? undefined : s); setPage(0) }}>
                {t(`direct.status.${s}`)}: {counts.data[s]}
              </Button>
            ))}
          </div>
        )}
        {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}
        {list.data && list.data.items.length > 0 && (
          <ul className="max-h-96 divide-y overflow-y-auto text-sm">
            {list.data.items.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2 py-2">
                <span className="min-w-0 flex-1 truncate font-medium">{r.raw}</span>
                <Badge variant={VARIANT[r.status]}>{t(`direct.status.${r.status}`)}</Badge>
                {r.error_code && (
                  <span className="text-xs text-muted-foreground" title={r.error_text ?? undefined}>
                    {t(`direct.error.${r.error_code}`, { defaultValue: r.error_code })}
                  </span>
                )}
                {r.account_name && <span className="text-xs text-muted-foreground">{r.account_name}</span>}
                {(r.sent_at ?? r.scheduled_at) && (
                  <span className="text-xs text-muted-foreground">{formatDateTime((r.sent_at ?? r.scheduled_at) as string)}</span>
                )}
              </li>
            ))}
          </ul>
        )}
        {total > PAGE && (
          <div className="flex items-center gap-2">
            <Button type="button" size="sm" variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {t('common.back')}
            </Button>
            <span className="text-xs text-muted-foreground">
              {page * PAGE + 1}–{Math.min((page + 1) * PAGE, total)} / {total}
            </span>
            <Button type="button" size="sm" variant="outline" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
              {t('common.next')}
            </Button>
          </div>
        )}

        <div className="flex flex-col gap-2">
          <label htmlFor="more-people" className="text-sm font-medium">
            {t('direct.addMore')}
          </label>
          <textarea
            id="more-people"
            rows={4}
            className="rounded-md border bg-background p-2 font-mono text-sm"
            placeholder={t('direct.placeholder')}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          {add.error && <Alert>{errorMessage(t, add.error)}</Alert>}
          {clear.error && <Alert>{errorMessage(t, clear.error)}</Alert>}
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              disabled={text.trim() === '' || add.isPending}
              onClick={() => add.mutate({ id: c.id, text }, { onSuccess: (r) => { setReport(r); setText('') } })}
            >
              {add.isPending && <Loader2 className="animate-spin" />}
              {t('direct.add')}
            </Button>
            <Button type="button" variant="outline" disabled={clear.isPending || (counts.data?.pending ?? 0) === 0} onClick={() => clear.mutate(undefined, { onSuccess: () => setReport(null) })}>
              <Trash2 />
              {t('direct.clear')}
            </Button>
          </div>
          {report && (
            <p role="status" className="text-sm text-primary">
              {t('direct.report', { added: report.added, duplicates: report.duplicates, rejected: report.rejected.length })}
              {report.rejected.length > 0 && (
                <span className="block text-xs text-muted-foreground">
                  {report.rejected.slice(0, 10).map((x) => `${x.raw} (${t(`direct.reject.${x.code}`, { defaultValue: x.code })})`).join(', ')}
                </span>
              )}
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
