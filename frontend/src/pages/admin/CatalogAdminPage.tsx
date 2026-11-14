import { Compass, Eye, EyeOff, Loader2, Pencil, RefreshCw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'
import { useAdminCatalog, useCatalogAdmin, useCatalogTopics, type AdminCatalogEntry, type CatalogState } from '@/pages/catalog/queries'

const TEXTAREA =
  'min-h-24 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring'

const splitTags = (value: string) =>
  value
    .split(/[,\s]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)

function TopicInput({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  const topics = useCatalogTopics().data ?? []
  return (
    <>
      <Input id={id} maxLength={64} list={`${id}-list`} value={value} onChange={(e) => onChange(e.target.value)} />
      <datalist id={`${id}-list`}>
        {topics.map((topic) => (
          <option key={topic} value={topic} />
        ))}
      </datalist>
    </>
  )
}

function AddForm() {
  const { t } = useTranslation()
  const { add } = useCatalogAdmin()
  const [links, setLinks] = useState('')
  const [topic, setTopic] = useState('')
  const [tags, setTags] = useState('')
  const result = add.data
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.catalog.addTitle')}</CardTitle>
        <CardDescription>{t('admin.catalog.addHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            const list = links.split('\n').map((l) => l.trim()).filter(Boolean)
            add.mutate({ links: list, topic: topic.trim() || null, tags: splitTags(tags) }, { onSuccess: () => setLinks('') })
          }}
        >
          <div className="flex flex-col gap-1">
            <Label htmlFor="cat-links">{t('admin.catalog.links')}</Label>
            <textarea id="cat-links" className={TEXTAREA} placeholder={'@group\nhttps://t.me/+invite\nhttps://t.me/addlist/slug'} value={links} onChange={(e) => setLinks(e.target.value)} />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="cat-topic">{t('admin.catalog.topic')}</Label>
              <TopicInput id="cat-topic" value={topic} onChange={setTopic} />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="cat-tags">{t('admin.catalog.tags')}</Label>
              <Input id="cat-tags" placeholder="crypto, btc" value={tags} onChange={(e) => setTags(e.target.value)} />
            </div>
          </div>
          {add.error && <Alert>{errorMessage(t, add.error)}</Alert>}
          {result && (
            <Alert variant="info">
              {t('admin.catalog.added', { added: result.added.length })}
              {result.skipped.length > 0 &&
                ` ${t('admin.catalog.skipped')}: ${result.skipped.map((s) => `${s.raw} (${t(`admin.catalog.skip.${s.reason}`)})`).join(', ')}`}
            </Alert>
          )}
          <Button type="submit" className="w-fit" disabled={add.isPending || !links.trim()}>
            {t('admin.catalog.add')}
          </Button>
        </form>
      </CardContent>
    </Card>
  )
}

function EditDialog({ entry, onClose }: { entry: AdminCatalogEntry; onClose: () => void }) {
  const { t } = useTranslation()
  const { update } = useCatalogAdmin()
  const [title, setTitle] = useState(entry.title)
  const [description, setDescription] = useState(entry.description ?? '')
  const [topic, setTopic] = useState(entry.topic ?? '')
  const [tags, setTags] = useState(entry.tags.join(', '))
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('admin.catalog.edit')}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            update.mutate(
              { id: entry.id, body: { title: title.trim(), description, topic: topic.trim() || null, tags: splitTags(tags) } },
              { onSuccess: onClose },
            )
          }}
        >
          <p className="text-xs break-all text-muted-foreground">{entry.link}</p>
          <div className="flex flex-col gap-1">
            <Label htmlFor="cat-title">{t('admin.catalog.name')}</Label>
            <Input id="cat-title" required maxLength={255} value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor="cat-description">{t('admin.catalog.description')}</Label>
            <textarea id="cat-description" maxLength={2000} className={TEXTAREA} value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="cat-edit-topic">{t('admin.catalog.topic')}</Label>
              <TopicInput id="cat-edit-topic" value={topic} onChange={setTopic} />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="cat-edit-tags">{t('admin.catalog.tags')}</Label>
              <Input id="cat-edit-tags" value={tags} onChange={(e) => setTags(e.target.value)} />
            </div>
          </div>
          {update.error && <Alert>{errorMessage(t, update.error)}</Alert>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={update.isPending}>
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function stateBadge(t: (key: string) => string, e: AdminCatalogEntry) {
  if (e.needs_check) return <Badge variant="danger">{t('admin.catalog.state.needs_check')}</Badge>
  if (!e.checked_at && e.check_error) return <Badge variant="warning">{t('admin.catalog.state.failed')}</Badge>
  if (!e.checked_at) return <Badge variant="muted">{t('admin.catalog.state.checking')}</Badge>
  return e.published ? <Badge variant="success">{t('admin.catalog.state.published')}</Badge> : <Badge variant="muted">{t('admin.catalog.state.hidden')}</Badge>
}

/** The catalog of groups and folders that Business users join from (ADR-031). */
export function CatalogAdminPage() {
  const { t } = useTranslation()
  const [state, setState] = useState<CatalogState>('all')
  const [q, setQ] = useState('')
  const [editing, setEditing] = useState<AdminCatalogEntry | null>(null)
  const entries = useAdminCatalog(state, q.trim())
  const { update, check, remove } = useCatalogAdmin()
  const rows = entries.data ?? []
  const actionError = update.error ?? check.error ?? remove.error
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm">
        <Compass className="size-4 text-muted-foreground" aria-hidden />
        <span className="min-w-0 flex-1">{t('admin.catalog.searchHint')}</span>
        <Button asChild variant="secondary" size="sm">
          <Link to="/discovery">{t('admin.catalog.searchLink')}</Link>
        </Button>
      </div>
      <AddForm />
      <div className="flex flex-wrap gap-2">
        <div className="w-48">
          <Select aria-label={t('admin.catalog.stateFilter')} value={state} onChange={(e) => setState(e.target.value as CatalogState)}>
            {(['all', 'published', 'hidden', 'needs_check'] as const).map((s) => (
              <option key={s} value={s}>
                {t(`admin.catalog.states.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <Input className="max-w-xs" aria-label={t('admin.catalog.search')} placeholder={t('admin.catalog.search')} value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {(entries.error || actionError) && <Alert>{errorMessage(t, entries.error ?? actionError)}</Alert>}
      {entries.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.catalog.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.catalog.name')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.catalog.topic')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.catalog.members')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.catalog.stateFilter')}</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((e) => (
                <tr key={e.id} className="align-top">
                  <td className="px-3 py-2">
                    <span className="font-medium">{e.title || '—'}</span>
                    <Badge variant="muted" className="ml-2">
                      {t(`admin.catalog.kinds.${e.kind}`)}
                    </Badge>
                    <span className="block text-xs break-all text-muted-foreground">{e.link}</span>
                    {e.kind === 'folder' && e.chats.length > 0 && (
                      <span className="block text-xs text-muted-foreground">{t('catalog.folderChats', { count: e.chats.length })}</span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {e.topic ?? '—'}
                    {e.tags.length > 0 && <span className="block text-xs text-muted-foreground">{e.tags.map((tag) => `#${tag}`).join(' ')}</span>}
                  </td>
                  <td className="px-3 py-2">{e.members_count ?? '—'}</td>
                  <td className="px-3 py-2">
                    {stateBadge(t, e)}
                    {e.check_error && (
                      <span className="mt-1 block text-xs" title={e.check_error}>
                        {t(`admin.catalog.checkErrors.${e.check_error}`, {
                          defaultValue: t(`joinErrors.${e.check_error}`, { defaultValue: e.check_error }),
                        })}
                      </span>
                    )}
                    {e.checked_at && <span className="block text-xs text-muted-foreground">{formatDateTime(e.checked_at)}</span>}
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex justify-end gap-1">
                      <Button variant="ghost" size="sm" aria-label={t('admin.catalog.edit')} onClick={() => setEditing(e)}>
                        <Pencil />
                      </Button>
                      <Button variant="ghost" size="sm" aria-label={t('admin.catalog.check')} disabled={check.isPending} onClick={() => check.mutate([e.id])}>
                        <RefreshCw />
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={e.published ? t('admin.catalog.hide') : t('admin.catalog.publish')}
                        disabled={update.isPending}
                        onClick={() => update.mutate({ id: e.id, body: { published: !e.published } })}
                      >
                        {e.published ? <EyeOff /> : <Eye />}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={t('admin.catalog.delete')}
                        disabled={remove.isPending}
                        onClick={() => window.confirm(t('admin.catalog.deleteConfirm', { name: e.title || e.link })) && remove.mutate(e.id)}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && <EditDialog entry={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}
