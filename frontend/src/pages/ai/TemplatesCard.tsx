import { Loader2, Pencil, Plus, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { formatNumber } from '@/lib/format'

import { useDeleteTemplate, useSaveTemplate, useTemplates, type Template } from './queries'

const TEXTAREA =
  'w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm'

function TemplateDialog({ template, onClose }: { template: Template | null; onClose: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(template?.name ?? '')
  const [task, setTask] = useState(template?.task ?? '')
  const [brand, setBrand] = useState(template?.brand ?? '')
  const [variants, setVariants] = useState(String(template?.variants ?? 3))
  const [withMedia, setWithMedia] = useState(template?.with_media ?? false)
  const [premium, setPremium] = useState(template?.premium_emoji ?? false)
  const save = useSaveTemplate(template?.id ?? null)

  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate(
      {
        name: name.trim(),
        task,
        brand: brand.trim() || null,
        variants: Math.max(1, Math.min(5, Number(variants) || 3)),
        with_media: withMedia,
        premium_emoji: premium,
      },
      { onSuccess: onClose },
    )
  }

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{template ? t('ai.templates.edit') : t('ai.templates.new')}</DialogTitle>
          <DialogDescription>{t('ai.templates.hint')}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="tpl-name">{t('ai.templates.name')}</Label>
            <Input id="tpl-name" required maxLength={255} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="tpl-task">{t('ai.task')}</Label>
            <textarea id="tpl-task" required rows={5} maxLength={4000} className={TEXTAREA} value={task} onChange={(e) => setTask(e.target.value)} placeholder={t('ai.taskPlaceholder')} />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="tpl-brand">{t('ai.templates.brand')}</Label>
            <textarea id="tpl-brand" rows={4} maxLength={8000} className={TEXTAREA} value={brand} onChange={(e) => setBrand(e.target.value)} />
            <p className="text-xs text-muted-foreground">{t('ai.templates.brandHint')}</p>
          </div>
          <div className="flex flex-wrap items-end gap-4">
            <div className="flex w-28 flex-col gap-2">
              <Label htmlFor="tpl-variants">{t('ai.variants')}</Label>
              <Input id="tpl-variants" type="number" min={1} max={5} value={variants} onChange={(e) => setVariants(e.target.value)} />
            </div>
            <label className="flex items-center gap-2 pb-2 text-sm">
              <Checkbox checked={withMedia} onChange={(e) => setWithMedia(e.target.checked)} />
              {t('ai.withMedia')}
            </label>
            <label className="flex items-center gap-2 pb-2 text-sm">
              <Checkbox checked={premium} onChange={(e) => setPremium(e.target.checked)} />
              {t('ai.templates.premium')}
            </label>
          </div>
          {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={save.isPending || !name.trim() || !task.trim()}>
              {save.isPending && <Loader2 className="animate-spin" />}
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function TemplatesCard() {
  const { t } = useTranslation()
  const list = useTemplates()
  const remove = useDeleteTemplate()
  const [editing, setEditing] = useState<Template | 'new' | null>(null)
  const [deleting, setDeleting] = useState<Template | null>(null)

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <CardTitle>{t('ai.templates.title')}</CardTitle>
          <CardDescription>{t('ai.templates.description')}</CardDescription>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => setEditing('new')}>
          <Plus />
          {t('ai.templates.new')}
        </Button>
      </CardHeader>
      <CardContent>
        {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}
        {list.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : list.data && list.data.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('ai.templates.empty')}</p>
        ) : (
          <ul className="divide-y">
            {list.data?.map((x) => (
              <li key={x.id} className="flex items-start gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 font-medium">
                    {x.name}
                    {x.premium_emoji && <Badge variant="warning">Premium</Badge>}
                    {x.with_media && <Badge variant="muted">{t('ai.templates.media')}</Badge>}
                    <Badge variant="muted">×{x.variants}</Badge>
                  </p>
                  <p className="line-clamp-2 text-sm text-muted-foreground">{x.task}</p>
                  {x.brand && <p className="text-xs text-muted-foreground">{t('ai.templates.brandLength', { count: formatNumber(x.brand.length) })}</p>}
                </div>
                <Button type="button" variant="ghost" size="icon" aria-label={`${t('common.edit')}: ${x.name}`} onClick={() => setEditing(x)}>
                  <Pencil />
                </Button>
                <Button type="button" variant="ghost" size="icon" aria-label={`${t('ai.templates.delete')}: ${x.name}`} onClick={() => setDeleting(x)}>
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </CardContent>

      {editing && <TemplateDialog key={editing === 'new' ? 'new' : editing.id} template={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}

      {deleting && (
        <Dialog open onOpenChange={(o) => !o && setDeleting(null)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t('ai.templates.deleteTitle', { name: deleting.name })}</DialogTitle>
              <DialogDescription>{t('ai.templates.deleteText')}</DialogDescription>
            </DialogHeader>
            {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
            <DialogFooter>
              <Button variant="outline" onClick={() => setDeleting(null)}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" disabled={remove.isPending} onClick={() => remove.mutate(deleting.id, { onSuccess: () => setDeleting(null) })}>
                {remove.isPending && <Loader2 className="animate-spin" />}
                {t('ai.templates.delete')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </Card>
  )
}
