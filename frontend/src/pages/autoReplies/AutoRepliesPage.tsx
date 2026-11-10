import type { TFunction } from 'i18next'
import { Bot, FileText, Loader2, Pencil, Plus, Search, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'
import { usePosts } from '@/pages/posts/queries'

import {
  useAutoReplyLog,
  useAutoReplyTemplates,
  useDeleteAutoReplyTemplate,
  useSaveAutoReplyTemplate,
  type AutoReplyStatus,
  type AutoReplyTemplate,
} from './queries'

const TEXTAREA =
  'w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm'
const MAX_POSTS = 5
const PAGE = 50
const STATUS_BADGE = { sent: 'success', failed: 'danger', skipped: 'muted' } as const

/** "1–4 min" from the template's delay in seconds. */
function delayLabel(t: TFunction, min: number, max: number) {
  const m = (s: number) => Math.round((s / 60) * 10) / 10
  return t('autoReplies.delayRange', { min: m(min), max: m(max) })
}

function PostPicker({ value, onChange }: { value: number[]; onChange: (ids: number[]) => void }) {
  const { t } = useTranslation()
  const [q, setQ] = useState('')
  const posts = usePosts({ q: q.trim() || undefined, limit: 30, offset: 0 })
  const items = posts.data?.items ?? []
  function toggle(id: number) {
    onChange(value.includes(id) ? value.filter((v) => v !== id) : value.length < MAX_POSTS ? [...value, id] : value)
  }
  return (
    <div className="flex flex-col gap-2">
      <Input aria-label={t('autoReplies.searchPosts')} placeholder={t('autoReplies.searchPosts')} value={q} onChange={(e) => setQ(e.target.value)} />
      <ul className="flex max-h-56 flex-col divide-y overflow-y-auto rounded-md border text-sm">
        {items.length === 0 && (
          <li className="px-3 py-2 text-muted-foreground">
            {posts.isPending ? t('common.loading') : t('autoReplies.noPosts')} <Link to="/posts/new" className="text-primary underline">{t('autoReplies.newPost')}</Link>
          </li>
        )}
        {items.map((p) => (
          <li key={p.id}>
            <label className="flex cursor-pointer items-start gap-2 px-3 py-2">
              <Checkbox checked={value.includes(p.id)} onChange={() => toggle(p.id)} aria-label={p.title || p.text_preview} />
              <span className="min-w-0">
                {p.title && <span className="block font-medium">{p.title}</span>}
                <span className="line-clamp-2 text-muted-foreground">{p.text_preview || t('autoReplies.mediaOnly')}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">{t('autoReplies.postsHint', { count: value.length, max: MAX_POSTS })}</p>
    </div>
  )
}

function TemplateDialog({ template, onClose }: { template: AutoReplyTemplate | null; onClose: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(template?.name ?? '')
  const [mode, setMode] = useState<'text' | 'ai'>(template?.mode ?? 'text')
  const [postIds, setPostIds] = useState<number[]>(template?.post_ids ?? [])
  const [instruction, setInstruction] = useState(template?.instruction ?? '')
  const [about, setAbout] = useState(template?.about ?? '')
  const [delayMin, setDelayMin] = useState(String((template?.delay_min_seconds ?? 60) / 60))
  const [delayMax, setDelayMax] = useState(String((template?.delay_max_seconds ?? 240) / 60))
  const [skipContacts, setSkipContacts] = useState(template?.skip_contacts ?? true)
  const save = useSaveAutoReplyTemplate(template?.id ?? null)

  function submit(e: FormEvent) {
    e.preventDefault()
    const seconds = (v: string) => Math.max(0, Math.round(Number(v || 0) * 60))
    save.mutate(
      {
        name: name.trim(),
        mode,
        post_ids: mode === 'text' ? postIds : template?.post_ids ?? [],
        instruction: instruction.trim() || null,
        about: about.trim() || null,
        delay_min_seconds: seconds(delayMin),
        delay_max_seconds: seconds(delayMax),
        skip_contacts: skipContacts,
      },
      { onSuccess: onClose },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{template ? t('autoReplies.editTitle') : t('autoReplies.newTitle')}</DialogTitle>
          <DialogDescription>{t('autoReplies.dialogHint')}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-1">
            <Label htmlFor="ar-name">{t('autoReplies.name')}</Label>
            <Input id="ar-name" required maxLength={255} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend className="mb-1 text-sm font-medium">{t('autoReplies.mode')}</legend>
            {(['text', 'ai'] as const).map((m) => (
              <label key={m} className={`flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-sm ${mode === m ? 'border-primary ring-1 ring-primary' : ''}`}>
                <span className="flex items-center gap-2 font-medium">
                  <input type="radio" name="ar-mode" className="accent-primary" checked={mode === m} onChange={() => setMode(m)} />
                  {t(`autoReplies.modes.${m}`)}
                </span>
                <span className="text-xs text-muted-foreground">{t(`autoReplies.modes.${m}Hint`)}</span>
              </label>
            ))}
          </fieldset>
          {mode === 'text' ? (
            <PostPicker value={postIds} onChange={setPostIds} />
          ) : (
            <>
              <div className="flex flex-col gap-1">
                <Label htmlFor="ar-instruction">{t('autoReplies.instruction')}</Label>
                <textarea id="ar-instruction" rows={4} maxLength={2000} className={TEXTAREA} value={instruction} placeholder={t('autoReplies.instructionPlaceholder')} onChange={(e) => setInstruction(e.target.value)} />
              </div>
              <div className="flex flex-col gap-1">
                <Label htmlFor="ar-about">{t('autoReplies.about')}</Label>
                <textarea id="ar-about" rows={4} maxLength={4000} className={TEXTAREA} value={about} placeholder={t('autoReplies.aboutPlaceholder')} onChange={(e) => setAbout(e.target.value)} />
                <p className="text-xs text-muted-foreground">{t('autoReplies.aiCost')}</p>
              </div>
            </>
          )}
          <div className="grid max-w-sm gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="ar-dmin">{t('autoReplies.delayMin')}</Label>
              <Input id="ar-dmin" type="number" min={0} max={60} step="0.5" value={delayMin} onChange={(e) => setDelayMin(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="ar-dmax">{t('autoReplies.delayMax')}</Label>
              <Input id="ar-dmax" type="number" min={0} max={60} step="0.5" value={delayMax} onChange={(e) => setDelayMax(e.target.value)} />
            </div>
            <p className="text-xs text-muted-foreground sm:col-span-2">{t('autoReplies.delayHint')}</p>
          </div>
          <label className="flex items-start gap-2 text-sm">
            <Checkbox className="mt-0.5" checked={skipContacts} onChange={(e) => setSkipContacts(e.target.checked)} aria-label={t('autoReplies.skipContacts')} />
            <span>
              {t('autoReplies.skipContacts')}
              <span className="block text-xs text-muted-foreground">{t('autoReplies.skipContactsHint')}</span>
            </span>
          </label>
          {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={save.isPending || !name.trim()}>
              {save.isPending && <Loader2 className="animate-spin" />}
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function TemplatesTab() {
  const { t } = useTranslation()
  const templates = useAutoReplyTemplates()
  const remove = useDeleteAutoReplyTemplate()
  const [editing, setEditing] = useState<AutoReplyTemplate | 'new' | null>(null)
  const items = templates.data ?? []
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{t('autoReplies.templatesTitle')}</CardTitle>
          <CardDescription>{t('autoReplies.templatesHint')}</CardDescription>
        </div>
        <Button onClick={() => setEditing('new')}>
          <Plus />
          {t('autoReplies.create')}
        </Button>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {templates.error && <Alert>{errorMessage(t, templates.error)}</Alert>}
        {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
        {templates.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('autoReplies.empty')}</p>
        ) : (
          <ul className="flex flex-col divide-y">
            {items.map((tpl) => (
              <li key={tpl.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0 text-sm">
                  <p className="flex items-center gap-2 font-medium">
                    {tpl.mode === 'ai' ? <Bot className="size-4 text-primary" aria-hidden /> : <FileText className="size-4 text-primary" aria-hidden />}
                    {tpl.name}
                    <Badge variant="muted">{t(`autoReplies.modes.${tpl.mode}`)}</Badge>
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {tpl.mode === 'text' ? t('autoReplies.postsCount', { count: tpl.post_ids.length }) : tpl.instruction}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {delayLabel(t, tpl.delay_min_seconds, tpl.delay_max_seconds)} · {t('autoReplies.usedIn', { count: tpl.campaigns })} ·{' '}
                    {t('autoReplies.replies24h', { count: tpl.replies_24h })}
                  </p>
                </div>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => setEditing(tpl)}>
                    <Pencil />
                    {t('common.edit')}
                  </Button>
                  <Button size="icon" variant="ghost" className="size-8" disabled={remove.isPending}
                    onClick={() => window.confirm(t('autoReplies.deleteConfirm', { name: tpl.name })) && remove.mutate(tpl.id)}>
                    <Trash2 />
                    <span className="sr-only">{t('autoReplies.delete', { name: tpl.name })}</span>
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
      {editing && <TemplateDialog template={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </Card>
  )
}

function IncomingTab() {
  const { t } = useTranslation()
  const [status, setStatus] = useState<AutoReplyStatus | ''>('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(0)
  const log = useAutoReplyLog({ status: status || undefined, q: q.trim() || undefined, limit: PAGE, offset: page * PAGE })
  const items = log.data?.items ?? []
  const total = log.data?.total ?? 0
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('autoReplies.incomingTitle')}</CardTitle>
        <CardDescription>{t('autoReplies.incomingHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap gap-2">
          <div className="relative min-w-56 flex-1">
            <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input className="pl-9" aria-label={t('autoReplies.search')} placeholder={t('autoReplies.search')} value={q} onChange={(e) => (setQ(e.target.value), setPage(0))} />
          </div>
          <Select aria-label={t('autoReplies.status')} value={status} onChange={(e) => (setStatus(e.target.value as AutoReplyStatus | ''), setPage(0))} className="w-48">
            <option value="">{t('autoReplies.allStatuses')}</option>
            {(['sent', 'skipped', 'failed'] as const).map((s) => (
              <option key={s} value={s}>
                {t(`autoReplies.statuses.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        {log.error && <Alert>{errorMessage(t, log.error)}</Alert>}
        {log.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('autoReplies.noIncoming')}</p>
        ) : (
          <ul className="flex flex-col divide-y">
            {items.map((r) => (
              <li key={r.id} className="flex flex-col gap-1.5 py-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{r.peer_name ?? t('autoReplies.noName')}</span>
                  {r.peer_username && (
                    <a href={`https://t.me/${r.peer_username}`} target="_blank" rel="noreferrer" className="text-primary hover:underline">
                      @{r.peer_username}
                    </a>
                  )}
                  <Badge variant={STATUS_BADGE[r.status]}>{t(`autoReplies.statuses.${r.status}`)}</Badge>
                  {r.error_code && (
                    <span className="text-xs text-muted-foreground">{t(`autoReplies.reasons.${r.error_code}`, { defaultValue: r.error_code })}</span>
                  )}
                </div>
                {r.incoming_text && <p className="whitespace-pre-line text-muted-foreground">«{r.incoming_text}»</p>}
                {r.reply_text && <p className="whitespace-pre-line">↳ {r.reply_text}</p>}
                <p className="text-xs text-muted-foreground">
                  {formatDateTime(r.created_at)} · {t('autoReplies.byAccount', { name: r.account_name ?? `#${r.account_id}` })}
                  {r.template_name && ` · ${r.template_name}`}
                  {r.campaign_name && (
                    <>
                      {' · '}
                      <Link to={`/campaigns/${r.campaign_id}`} className="hover:underline">
                        {r.campaign_name}
                      </Link>
                    </>
                  )}
                </p>
              </li>
            ))}
          </ul>
        )}
        {total > PAGE && (
          <div className="flex items-center gap-2 text-sm">
            <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {t('common.back')}
            </Button>
            <span className="text-muted-foreground">
              {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} / {total}
            </span>
            <Button size="sm" variant="outline" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
              {t('common.next')}
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

/** Auto-replies (ADR-038): templates picked in a campaign, and the people the accounts answered. */
export function AutoRepliesPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'incoming' ? 'incoming' : 'templates'
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('autoReplies.title')}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t('autoReplies.subtitle')}</p>
      </div>
      <div role="tablist" className="flex gap-1 border-b">
        {(['templates', 'incoming'] as const).map((key) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === key ? 'border-primary font-medium' : 'border-transparent text-muted-foreground hover:text-foreground'}`}
            onClick={() => setParams(key === 'templates' ? {} : { tab: key }, { replace: true })}
          >
            {t(`autoReplies.tabs.${key}`)}
          </button>
        ))}
      </div>
      {tab === 'templates' ? <TemplatesTab /> : <IncomingTab />}
    </div>
  )
}
