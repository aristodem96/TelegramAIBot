import { Loader2, Trash2, Upload } from 'lucide-react'
import { useEffect, useRef, useState, type DragEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'

import { MediaThumb } from './MediaThumb'
import { KINDS } from './MediaPicker'
import { useDeleteMedia, useMediaList, useUploadMedia, type MediaKind } from './queries'
import { SectionTabs } from './SectionTabs'
import { formatBytes } from './state'

const PAGE_SIZE = 48

export function MediaPage() {
  const { t } = useTranslation()
  const [kind, setKind] = useState('')
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(0)
  const [asDocument, setAsDocument] = useState(false)
  const [dragging, setDragging] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const list = useMediaList({ kind: kind ? [kind as MediaKind] : undefined, q: q || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE })
  const upload = useUploadMedia()
  const remove = useDeleteMedia()

  useEffect(() => {
    const id = setTimeout(() => {
      setQ(search.trim())
      setPage(0)
    }, 300)
    return () => clearTimeout(id)
  }, [search])

  function send(files: FileList | File[]) {
    const all = Array.from(files)
    if (all.length > 0) upload.mutate({ files: all, asDocument })
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setDragging(false)
    send(e.dataTransfer.files)
  }

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('nav.posts')}</h1>
        <Button onClick={() => input.current?.click()} disabled={upload.isPending}>
          {upload.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
          {t('media.upload')}
        </Button>
        <input ref={input} type="file" multiple hidden data-testid="media-input" onChange={(e) => { if (e.target.files) send(e.target.files); e.target.value = '' }} />
      </div>
      <SectionTabs />

      <div
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground ${dragging ? 'border-primary bg-accent/50' : ''}`}
      >
        {t('media.drop')}
        <label className="mt-2 flex items-center justify-center gap-2 text-xs">
          <Checkbox checked={asDocument} onChange={(e) => setAsDocument(e.target.checked)} />
          {t('media.asDocument')}
        </label>
      </div>
      {upload.error && <Alert>{errorMessage(t, upload.error)}</Alert>}
      {upload.data?.failed.map((f) => (
        <Alert key={f.filename}>
          {f.filename}: {t(`errors.${f.code}`, { ...f.params, defaultValue: f.code })}
        </Alert>
      ))}

      <div className="grid gap-2 sm:grid-cols-[1fr_12rem]">
        <Input type="search" aria-label={t('media.search')} placeholder={t('media.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select aria-label={t('media.kind')} value={kind} onChange={(e) => { setKind(e.target.value); setPage(0) }}>
          <option value="">{t('media.anyKind')}</option>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`media.kinds.${k}`)}
            </option>
          ))}
        </Select>
      </div>

      {(list.error || remove.error) && <Alert>{errorMessage(t, remove.error ?? list.error)}</Alert>}
      {list.isPending ? (
        <Loader2 className="size-4 animate-spin" />
      ) : items.length === 0 ? (
        <Card className="p-10 text-center text-sm text-muted-foreground">{q || kind ? t('media.nothingFound') : t('media.empty')}</Card>
      ) : (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-6">
          {items.map((m) => (
            <li key={m.id}>
              <Card className="flex flex-col gap-1.5 p-2">
                <MediaThumb id={m.id} kind={m.kind} name={m.filename} className="aspect-square w-full" />
                <p className="truncate text-xs font-medium" title={m.filename}>
                  {m.filename}
                </p>
                <div className="flex items-center justify-between gap-1 text-xs text-muted-foreground">
                  <span>
                    {t(`media.kinds.${m.kind}`)} · {formatBytes(m.size)}
                  </span>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="size-7"
                    aria-label={`${t('media.delete')}: ${m.filename}`}
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(m.id)}
                  >
                    <Trash2 />
                  </Button>
                </div>
                {m.used_in_posts > 0 && <Badge variant="muted">{t('media.usedIn', { count: m.used_in_posts })}</Badge>}
              </Card>
            </li>
          ))}
        </ul>
      )}
      {total > PAGE_SIZE && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            {t('common.back')}
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
    </div>
  )
}
