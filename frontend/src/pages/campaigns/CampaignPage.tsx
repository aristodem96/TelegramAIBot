import { AlertTriangle, ArrowLeft, History, Loader2, Pencil, Trash2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatDateTime, formatRelative } from '@/lib/format'

import { AiReview } from './AiReview'
import { ControlButtons } from './ControlButtons'
import { RecipientsCard } from './RecipientsCard'
import { describeSchedule, statusVariant } from './labels'
import { useCampaign, useDeleteCampaign, type CampaignDetail } from './queries'

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-right break-words">{children}</dd>
    </div>
  )
}

function SkippedCard({ c }: { c: CampaignDetail }) {
  const { t } = useTranslation()
  const run = c.last_run
  if (!run) return null
  const groups = new Map<string, string[]>()
  for (const s of run.skipped) groups.set(s.reason, [...(groups.get(s.reason) ?? []), s.chat_title ?? '']) // '' = the whole run
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('campaignView.lastRunTitle')}</CardTitle>
        <CardDescription>
          {formatDateTime(run.at)} · {t('campaignView.planned', { count: run.created })}
          {run.skipped_total > 0 && ` · ${t('campaignView.skippedTargets', { count: run.skipped_total })}`}
        </CardDescription>
      </CardHeader>
      {groups.size > 0 && (
        <CardContent className="flex flex-col gap-3">
          {[...groups.entries()].map(([reason, titles]) => (
            <div key={reason} className="rounded-md border p-3 text-sm">
              <p className="flex items-center gap-1.5 font-medium">
                <AlertTriangle className="size-4 text-amber-500" />
                {t(`skip.${reason}`, { defaultValue: reason })}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">{t(`skipHint.${reason}`, { defaultValue: '' })}</p>
              {titles.filter(Boolean).length > 0 && (
                <p className="mt-2 text-xs break-words">
                  {titles.filter(Boolean).slice(0, 30).join(', ')}
                  {titles.length > 30 && ` … +${titles.length - 30}`}
                </p>
              )}
            </div>
          ))}
          {run.skipped_total > run.skipped.length && <p className="text-xs text-muted-foreground">{t('campaignView.skippedMore', { count: run.skipped_total - run.skipped.length })}</p>}
        </CardContent>
      )}
    </Card>
  )
}

export function CampaignPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const id = Number(useParams().id)
  const campaign = useCampaign(id)
  const remove = useDeleteCampaign()
  const [notice, setNotice] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)

  if (campaign.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }
  if (campaign.error || !campaign.data) {
    return (
      <div className="flex flex-col items-start gap-4">
        <Alert>{errorMessage(t, campaign.error)}</Alert>
        <Button asChild variant="outline">
          <Link to="/campaigns">{t('campaignForm.backToList')}</Link>
        </Button>
      </div>
    )
  }
  const c = campaign.data
  const skippedIds = new Map((c.last_run?.skipped ?? []).filter((s) => s.chat_id).map((s) => [s.chat_id, s.reason]))

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <Link to="/campaigns" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {t('campaignForm.backToList')}
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{c.name}</h1>
          <Badge variant={statusVariant[c.status]}>{t(`campaignView.status.${c.status}`)}</Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          <ControlButtons id={c.id} status={c.status} size="default" onResult={setNotice} />
          <Button asChild variant="outline">
            <Link to={`/history?campaign_id=${c.id}`}>
              <History />
              {t('campaignView.history')}
            </Link>
          </Button>
          <Button asChild variant="outline">
            <Link to={`/campaigns/${c.id}/edit`}>
              <Pencil />
              {t('common.edit')}
            </Link>
          </Button>
          <Button type="button" variant="ghost" disabled={c.status === 'active'} title={c.status === 'active' ? t('campaignView.stopFirst') : undefined} onClick={() => setDeleting(true)}>
            <Trash2 />
            {t('campaignView.delete')}
          </Button>
        </div>
        {notice && (
          <p role="status" className="text-sm text-primary">
            {notice}
          </p>
        )}
        {c.problems.length > 0 && c.status !== 'active' && (
          <Alert>
            {t('campaignView.notReady')} {c.problems.map((p) => t(`campaignView.problems.${p}`, { defaultValue: p })).join('; ')}
          </Alert>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{t('campaignView.scheduleTitle')}</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="divide-y">
              <Row label={t('campaignForm.steps.schedule')}>{describeSchedule(c, t)}</Row>
              <Row label={t('campaignForm.timezone')}>{c.timezone}</Row>
              <Row label={t('campaignView.nextRunLabel')}>{c.next_run_at ? `${formatDateTime(c.next_run_at)} (${formatRelative(c.next_run_at)})` : '—'}</Row>
              <Row label={t('campaignView.lastRunLabel')}>{c.last_run_at ? formatDateTime(c.last_run_at) : '—'}</Row>
              <Row label={t('campaignForm.senderTitle')}>{t(`campaignForm.senders.${c.sender_mode}`)}</Row>
              <Row label={t('campaignForm.targetMode')}>{t(`campaignForm.modes.${c.target_mode}`)}</Row>
            </dl>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>{t('campaignView.resultsTitle')}</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="divide-y">
              <Row label={t('campaignView.sentLabel')}>{c.stats.sent}</Row>
              <Row label={t('campaignView.failedLabel')}>{c.stats.failed}</Row>
              <Row label={t('campaignView.queuedLabel')}>{c.stats.pending}</Row>
              <Row label={t('campaignView.skippedLabel')}>{c.stats.skipped}</Row>
            </dl>
          </CardContent>
        </Card>
      </div>

      <SkippedCard c={c} />
      {c.target_mode === 'direct' && <RecipientsCard campaign={c} />}
      <AiReview campaign={c} />

      <div className="grid gap-4 lg:grid-cols-2">
        {c.target_mode !== 'direct' && (
        <Card>
          <CardHeader>
            <CardTitle>{t('campaignView.targetsTitle', { count: c.targets.length })}</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="max-h-96 divide-y overflow-y-auto text-sm">
              {c.targets.map((x) => (
                <li key={x.chat_id} className="flex flex-wrap items-center gap-2 py-2">
                  <span className={`min-w-0 flex-1 truncate font-medium ${x.enabled ? '' : 'text-muted-foreground line-through'}`}>{x.title}</span>
                  <Badge variant="muted">{t(`chatType.${x.type}`)}</Badge>
                  {skippedIds.has(x.chat_id) && (
                    <Badge variant="warning" title={t(`skipHint.${skippedIds.get(x.chat_id)}`, { defaultValue: '' })}>
                      {t(`skip.${skippedIds.get(x.chat_id)}`, { defaultValue: skippedIds.get(x.chat_id) })}
                    </Badge>
                  )}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
        )}
        <div className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>{t('campaignView.accountsTitle', { count: c.accounts.length })}</CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="flex flex-wrap gap-2 text-sm">
                {c.accounts.map((a) => (
                  <li key={a.account_id}>
                    <Link to={`/accounts/${a.account_id}`} className="hover:underline">
                      <Badge variant={a.status === 'active' ? 'default' : 'warning'}>
                        {a.name}
                        {a.is_premium ? ' ★' : ''}
                      </Badge>
                    </Link>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
          {c.ai_mode === 'off' && (
            <Card>
              <CardHeader>
                <CardTitle>{t('campaignView.postsTitle', { count: c.posts.length })}</CardTitle>
              </CardHeader>
              <CardContent>
                <ol className="divide-y text-sm">
                  {c.posts.map((p, i) => (
                    <li key={p.post_id} className="flex gap-2 py-2">
                      <span className="w-5 text-muted-foreground">{i + 1}</span>
                      <Link to={`/posts/${p.post_id}`} className="min-w-0 flex-1 truncate hover:underline">
                        {p.title || p.text_preview.split('\n')[0] || `#${p.post_id}`}
                      </Link>
                    </li>
                  ))}
                </ol>
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      {deleting && (
        <Dialog open onOpenChange={(o) => !o && setDeleting(false)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t('campaignView.deleteTitle', { name: c.name })}</DialogTitle>
              <DialogDescription>{t('campaignView.deleteText')}</DialogDescription>
            </DialogHeader>
            {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
            <DialogFooter>
              <Button variant="outline" onClick={() => setDeleting(false)}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" disabled={remove.isPending} onClick={() => remove.mutate(c.id, { onSuccess: () => navigate('/campaigns') })}>
                {remove.isPending && <Loader2 className="animate-spin" />}
                {t('campaignView.delete')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}
