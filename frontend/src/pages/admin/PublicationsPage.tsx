import { ExternalLink, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'
import { Pager, useDebounced } from '@/pages/analytics/common'

import { MODERATION_PAGE, useAdminPublications } from './queries'

const STATUS_BADGE = { pending: 'muted', sent: 'success', failed: 'danger', skipped: 'warning', retry: 'warning' } as const

/** Sends of every user with the text that went out. `?account=` / `?campaign=` come from the cards. */
export function PublicationsPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const accountId = Number(params.get('account')) || undefined
  const campaignId = Number(params.get('campaign')) || undefined
  const [text, setText] = useState('')
  const [owner, setOwner] = useState('')
  const [status, setStatus] = useState(params.get('status') ?? '')
  const [errorCode, setErrorCode] = useState(params.get('error') ?? '')
  const [page, setPage] = useState(0)
  const pubs = useAdminPublications(
    { q: useDebounced(text.trim()), owner: useDebounced(owner.trim()), status, errorCode: useDebounced(errorCode.trim().toUpperCase()), accountId, campaignId },
    page,
  )
  const rows = pubs.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      {(accountId || campaignId) && (
        <Alert variant="info">
          {accountId ? t('admin.publications.forAccount', { id: accountId }) : t('admin.publications.forCampaign', { id: campaignId })}{' '}
          <Link to="/admin/moderation/publications" className="underline">
            {t('admin.publications.reset')}
          </Link>
        </Alert>
      )}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex flex-col gap-1">
          <Label htmlFor="s-q">{t('admin.publications.search')}</Label>
          <Input id="s-q" value={text} placeholder={t('admin.publications.searchHint')} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="s-owner">{t('admin.moderation.owner')}</Label>
          <Input id="s-owner" value={owner} placeholder={t('admin.moderation.ownerHint')} onChange={(e) => reset(setOwner)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="s-status">{t('admin.users.status')}</Label>
          <Select id="s-status" value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['pending', 'sent', 'failed', 'skipped', 'retry'].map((s) => (
              <option key={s} value={s}>
                {t(`admin.publications.status.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="s-error">{t('admin.publications.errorCode')}</Label>
          <Input id="s-error" value={errorCode} placeholder="FLOOD_WAIT" onChange={(e) => reset(setErrorCode)(e.target.value)} />
        </div>
      </div>

      {pubs.error && <Alert>{errorMessage(t, pubs.error)}</Alert>}
      {pubs.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.publications.none')}</p>
      ) : (
        <ul className="divide-y rounded-xl border">
          {rows.map((p) => (
            <li key={p.id} className="flex flex-col gap-1 px-3 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <Badge variant={STATUS_BADGE[p.status]}>{t(`admin.publications.status.${p.status}`)}</Badge>
                {p.error_code && <span className="font-mono text-xs text-destructive">{p.error_code}</span>}
                <span className="text-muted-foreground">{formatDateTime(p.sent_at ?? p.scheduled_at)}</span>
                <Link to={`/admin/users/${p.user_id}`} className="hover:underline">
                  {p.owner_email ?? `#${p.user_id}`}
                </Link>
                <Link to={`/admin/moderation/accounts/${p.account_id}`} className="text-muted-foreground hover:underline">
                  {p.account_name}
                </Link>
                <span>
                  → {p.chat_title}
                  {p.is_comment && ` (${t('admin.publications.comment')})`}
                </span>
                {p.campaign_name && <span className="text-muted-foreground">· {p.campaign_name}</span>}
                {p.message_url && (
                  <a href={p.message_url} target="_blank" rel="noreferrer" className="text-muted-foreground hover:text-foreground" aria-label={t('admin.publications.open')}>
                    <ExternalLink className="size-3.5" />
                  </a>
                )}
              </div>
              <p className="line-clamp-3 whitespace-pre-wrap text-muted-foreground">{p.text}</p>
              {p.error_text && <p className="text-xs text-destructive">{p.error_text}</p>}
            </li>
          ))}
        </ul>
      )}
      <Pager page={page} pageSize={MODERATION_PAGE} total={pubs.data?.total ?? 0} shown={rows.length} onPage={setPage} />
    </div>
  )
}
