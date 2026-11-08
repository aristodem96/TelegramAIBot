import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime, formatRelative } from '@/lib/format'
import { Pager, useDebounced } from '@/pages/analytics/common'

import { AuditList } from './AuditList'
import { ReasonDialog } from './ReasonDialog'
import { MODERATION_PAGE, useAdminCampaign, useAdminCampaigns, useStopCampaign } from './queries'

const STATUS_BADGE = { draft: 'muted', active: 'success', paused: 'warning', finished: 'muted' } as const

function CampaignCard({ id }: { id: number }) {
  const { t } = useTranslation()
  const campaign = useAdminCampaign(id)
  const stop = useStopCampaign(id)
  const [stopping, setStopping] = useState(false)
  const card = campaign.data
  if (campaign.error) return <Alert>{errorMessage(t, campaign.error)}</Alert>
  if (!card) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  const schedule = card.cron ?? (card.interval_seconds ? t('admin.campaigns.every', { minutes: Math.round(card.interval_seconds / 60) }) : card.run_at ? formatDateTime(card.run_at) : '—')
  return (
    <div className="flex flex-col gap-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Link to={`/admin/users/${card.user_id}`} className="font-medium hover:underline">
          {card.owner_email ?? `#${card.user_id}`}
        </Link>
        <Badge variant={STATUS_BADGE[card.status]}>{t(`admin.campaigns.status.${card.status}`)}</Badge>
        {card.ai_mode !== 'off' && <Badge variant="muted">AI</Badge>}
      </div>
      <p className="text-muted-foreground">
        {t('admin.campaigns.schedule')}: {schedule} ({card.timezone}) · {t('admin.campaigns.next')}: {card.next_run_at ? formatDateTime(card.next_run_at) : '—'}
      </p>

      <section>
        <h3 className="mb-1 font-medium">{t('admin.campaigns.targets', { count: card.targets_list.length })}</h3>
        <ul className="max-h-40 overflow-auto text-muted-foreground">
          {card.targets_list.map((target) => (
            <li key={target.chat_id}>
              {target.title}
              {target.username && ` @${target.username}`}
              {!target.enabled && ` · ${t('admin.campaigns.off')}`}
              {target.account_name && ` · ${target.account_name}`}
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3 className="mb-1 font-medium">{t('admin.campaigns.accounts', { count: card.accounts_list.length })}</h3>
        <ul className="flex flex-wrap gap-x-3 text-muted-foreground">
          {card.accounts_list.map((a) => (
            <li key={a.account_id}>
              <Link to={`/admin/moderation/accounts/${a.account_id}`} className="hover:underline">
                {a.name}
              </Link>{' '}
              ({t(`status.${a.status}`)})
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3 className="mb-1 font-medium">{t('admin.campaigns.posts', { count: card.posts_list.length })}</h3>
        <ul className="flex flex-col gap-1">
          {card.posts_list.map((p) => (
            <li key={p.post_id} className="truncate text-muted-foreground">
              #{p.post_id} {p.title || p.text_preview} {p.is_blocked && <Badge variant="danger">{t('posts.blocked')}</Badge>}
            </li>
          ))}
          {card.ai_mode !== 'off' && <li className="text-xs text-muted-foreground">{t('admin.campaigns.aiNote')}</li>}
        </ul>
      </section>
      <Link to={`/admin/moderation/publications?campaign=${card.id}`} className="text-primary hover:underline">
        {t('admin.campaigns.showSends')}
      </Link>

      {(card.status === 'active' || card.status === 'paused') && (
        <div>
          <Button variant="destructive" onClick={() => setStopping(true)}>
            {t('admin.campaigns.stop')}
          </Button>
        </div>
      )}
      {stopping && (
        <ReasonDialog
          open
          onOpenChange={(open) => !open && setStopping(false)}
          title={t('admin.campaigns.stopTitle')}
          hint={t('admin.campaigns.stopHint')}
          confirmLabel={t('admin.campaigns.stop')}
          onConfirm={(reason) => stop.mutate(reason, { onSuccess: () => setStopping(false) })}
          busy={stop.isPending}
          error={stop.error}
        />
      )}
      <AuditList entries={card.audit} />
    </div>
  )
}

/** Campaigns of every user: where, from whom, when; a moderator may stop one. */
export function CampaignsPage() {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [owner, setOwner] = useState('')
  const [status, setStatus] = useState('')
  const [ai, setAi] = useState('')
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<number | null>(null)
  const campaigns = useAdminCampaigns({ q: useDebounced(text.trim()), owner: useDebounced(owner.trim()), status, ai }, page)
  const rows = campaigns.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex flex-col gap-1">
          <Label htmlFor="c-q">{t('admin.campaigns.search')}</Label>
          <Input id="c-q" value={text} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="c-owner">{t('admin.moderation.owner')}</Label>
          <Input id="c-owner" value={owner} placeholder={t('admin.moderation.ownerHint')} onChange={(e) => reset(setOwner)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="c-status">{t('admin.users.status')}</Label>
          <Select id="c-status" value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['draft', 'active', 'paused', 'finished'].map((s) => (
              <option key={s} value={s}>
                {t(`admin.campaigns.status.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="c-ai">{t('admin.campaigns.ai')}</Label>
          <Select id="c-ai" value={ai} onChange={(e) => reset(setAi)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            <option value="yes">{t('admin.moderation.yes')}</option>
            <option value="no">{t('admin.moderation.no')}</option>
          </Select>
        </div>
      </div>

      {campaigns.error && <Alert>{errorMessage(t, campaigns.error)}</Alert>}
      {campaigns.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.campaigns.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.campaigns.campaign')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.moderation.owner')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.users.status')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.campaigns.where')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.users.sends7')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.campaigns.next')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((c) => (
                <tr key={c.id} className="align-top">
                  <td className="px-3 py-2">
                    <button type="button" className="font-medium hover:underline" onClick={() => setOpen(c.id)}>
                      {c.name}
                    </button>
                    <div className="text-xs text-muted-foreground">#{c.id}{c.ai_mode !== 'off' && ' · AI'}</div>
                  </td>
                  <td className="px-3 py-2">{c.owner_email ?? `#${c.user_id}`}</td>
                  <td className="px-3 py-2">
                    <Badge variant={STATUS_BADGE[c.status]}>{t(`admin.campaigns.status.${c.status}`)}</Badge>
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums" title={t('admin.campaigns.whereHint')}>
                    {c.targets} / {c.accounts} / {c.posts}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                    {c.sent_7d}
                    {c.failed_7d > 0 && <span className="text-destructive"> / {c.failed_7d}</span>}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{c.next_run_at ? formatRelative(c.next_run_at) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager page={page} pageSize={MODERATION_PAGE} total={campaigns.data?.total ?? 0} shown={rows.length} onPage={setPage} />

      <Dialog open={open != null} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t('admin.campaigns.card', { id: open })}</DialogTitle>
          </DialogHeader>
          {open != null && <CampaignCard id={open} />}
        </DialogContent>
      </Dialog>
    </div>
  )
}
