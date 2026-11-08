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
import { MODERATION_PAGE, useAdminPost, useAdminPosts, usePostActions } from './queries'

function PostCard({ id }: { id: number }) {
  const { t } = useTranslation()
  const post = useAdminPost(id)
  const actions = usePostActions(id)
  const [blocking, setBlocking] = useState(false)
  const card = post.data
  if (post.error) return <Alert>{errorMessage(t, post.error)}</Alert>
  if (!card) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Link to={`/admin/users/${card.user_id}`} className="font-medium hover:underline">
          {card.owner_email ?? `#${card.user_id}`}
        </Link>
        <Badge variant="muted">{t(`posts.source.${card.source}`, { defaultValue: card.source })}</Badge>
        {card.has_premium_content && <Badge variant="muted">Premium</Badge>}
        {card.is_blocked && <Badge variant="danger">{t('posts.blocked')}</Badge>}
        <span className="text-muted-foreground">{formatDateTime(card.created_at)}</span>
      </div>
      {card.title && <p className="font-medium">{card.title}</p>}
      <pre className="max-h-72 overflow-auto rounded-lg border bg-muted/30 p-3 font-sans text-sm whitespace-pre-wrap">{card.text || '—'}</pre>
      {card.media.length > 0 && (
        <p className="text-xs text-muted-foreground">
          {t('admin.posts.media')}: {card.media.map((m) => `${m.type} ${m.filename}`).join(', ')}
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        {t('admin.posts.usedIn', { sends: card.publications })}
        {card.campaigns.length > 0 && ` · ${card.campaigns.map((c) => c.name).join(', ')}`}
      </p>
      {card.is_blocked && <Alert>{t('admin.posts.blockedReason', { reason: card.blocked_reason ?? '—' })}</Alert>}
      {[actions.unblock].find((m) => m.error) && <Alert>{errorMessage(t, actions.unblock.error)}</Alert>}
      <div className="flex gap-2">
        {card.is_blocked ? (
          <Button variant="outline" disabled={actions.unblock.isPending} onClick={() => actions.unblock.mutate()}>
            {t('admin.posts.unblock')}
          </Button>
        ) : (
          <Button variant="destructive" onClick={() => setBlocking(true)}>
            {t('admin.posts.block')}
          </Button>
        )}
      </div>
      {blocking && (
        <ReasonDialog
          open
          onOpenChange={(open) => !open && setBlocking(false)}
          title={t('admin.posts.blockTitle')}
          hint={t('admin.posts.blockHint')}
          confirmLabel={t('admin.posts.block')}
          onConfirm={(reason) => actions.block.mutate(reason, { onSuccess: () => setBlocking(false) })}
          busy={actions.block.isPending}
          error={actions.block.error}
        />
      )}
      <AuditList entries={card.audit} />
    </div>
  )
}

/** Posts of every user, AI posts included; a moderator reads one and may block it. */
export function PostsPage() {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [owner, setOwner] = useState('')
  const [source, setSource] = useState('')
  const [blocked, setBlocked] = useState('')
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<number | null>(null)
  const posts = useAdminPosts({ q: useDebounced(text.trim()), owner: useDebounced(owner.trim()), source, blocked }, page)
  const rows = posts.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-q">{t('admin.posts.search')}</Label>
          <Input id="p-q" value={text} placeholder={t('admin.posts.searchHint')} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-owner">{t('admin.moderation.owner')}</Label>
          <Input id="p-owner" value={owner} placeholder={t('admin.moderation.ownerHint')} onChange={(e) => reset(setOwner)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-source">{t('admin.posts.source')}</Label>
          <Select id="p-source" value={source} onChange={(e) => reset(setSource)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['editor', 'import', 'ai'].map((s) => (
              <option key={s} value={s}>
                {t(`posts.source.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-blocked">{t('posts.blocked')}</Label>
          <Select id="p-blocked" value={blocked} onChange={(e) => reset(setBlocked)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            <option value="yes">{t('admin.moderation.yes')}</option>
            <option value="no">{t('admin.moderation.no')}</option>
          </Select>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">{t('admin.posts.aiNote')}</p>

      {posts.error && <Alert>{errorMessage(t, posts.error)}</Alert>}
      {posts.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.posts.none')}</p>
      ) : (
        <ul className="divide-y rounded-xl border">
          {rows.map((p) => (
            <li key={p.id} className="flex flex-wrap items-start gap-x-4 gap-y-1 px-3 py-2 text-sm">
              <div className="min-w-0 flex-1 basis-72">
                <button type="button" className="text-left font-medium hover:underline" onClick={() => setOpen(p.id)}>
                  {p.title || p.text_preview || `#${p.id}`}
                </button>
                {p.title && <p className="truncate text-muted-foreground">{p.text_preview}</p>}
                <div className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
                  <span>#{p.id}</span>
                  <span>{p.owner_email ?? `#${p.user_id}`}</span>
                  {p.source !== 'editor' && <Badge variant="muted">{t(`posts.source.${p.source}`)}</Badge>}
                  {p.is_blocked && <Badge variant="danger">{t('posts.blocked')}</Badge>}
                </div>
              </div>
              <span className="text-xs whitespace-nowrap text-muted-foreground">{formatRelative(p.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
      <Pager page={page} pageSize={MODERATION_PAGE} total={posts.data?.total ?? 0} shown={rows.length} onPage={setPage} />

      <Dialog open={open != null} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t('admin.posts.card', { id: open })}</DialogTitle>
          </DialogHeader>
          {open != null && <PostCard id={open} />}
        </DialogContent>
      </Dialog>
    </div>
  )
}
