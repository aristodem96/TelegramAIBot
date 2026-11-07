import { Check, Loader2, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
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
import { Select } from '@/components/ui/select'

import { MediaThumb } from './MediaThumb'
import { useMediaList, useUploadMedia, type Media, type MediaKind } from './queries'
import { formatBytes } from './state'

export const KINDS: MediaKind[] = ['photo', 'video', 'animation', 'audio', 'document']

type Props = {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Files already in the post (they cannot be picked twice) and how many more fit. */
  taken: number[]
  room: number
  /** Only these kinds can be chosen or uploaded as such (avatars: photos). The kind filter is fixed to them. */
  kinds?: MediaKind[]
  onPick: (items: Media[]) => void
}

/** Choose files from the library, or upload new ones and pick them right away. */
export function MediaPicker({ open, onOpenChange, taken, room, kinds, onPick }: Props) {
  const { t } = useTranslation()
  const [kind, setKind] = useState('')
  const [q, setQ] = useState('')
  const [asDocument, setAsDocument] = useState(false)
  const [picked, setPicked] = useState<Media[]>([])
  const input = useRef<HTMLInputElement>(null)
  const list = useMediaList({ kind: kinds ?? (kind ? [kind as MediaKind] : undefined), q: q.trim() || undefined, limit: 60, offset: 0 }, open)
  const upload = useUploadMedia()

  function toggle(item: Media) {
    setPicked((current) =>
      current.some((m) => m.id === item.id)
        ? current.filter((m) => m.id !== item.id)
        : current.length < room
          ? [...current, item]
          : current,
    )
  }

  function onFiles(files: FileList | null) {
    if (!files || files.length === 0) return
    upload.mutate(
      { files: Array.from(files), asDocument },
      { onSuccess: (r) => setPicked((current) => [...current, ...r.items.filter((m) => !taken.includes(m.id) && !current.some((c) => c.id === m.id) && (!kinds || kinds.includes(m.kind)))].slice(0, room)) },
    )
    if (input.current) input.current.value = ''
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{t('media.pickTitle')}</DialogTitle>
          <DialogDescription>{t('media.pickHint', { count: room })}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2 sm:grid-cols-[1fr_auto_auto]">
          <Input type="search" aria-label={t('media.search')} placeholder={t('media.search')} value={q} onChange={(e) => setQ(e.target.value)} />
          {kinds ? (
            <span className="hidden sm:block" />
          ) : (
            <Select aria-label={t('media.kind')} className="sm:w-40" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">{t('media.anyKind')}</option>
              {KINDS.map((k) => (
                <option key={k} value={k}>
                  {t(`media.kinds.${k}`)}
                </option>
              ))}
            </Select>
          )}
          <Button type="button" variant="outline" onClick={() => input.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
            {t('media.upload')}
          </Button>
          <input ref={input} type="file" multiple hidden accept={kinds?.length === 1 && kinds[0] === 'photo' ? 'image/*' : undefined} data-testid="picker-input" onChange={(e) => onFiles(e.target.files)} />
        </div>
        {!kinds && (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <Checkbox checked={asDocument} onChange={(e) => setAsDocument(e.target.checked)} />
            {t('media.asDocument')}
          </label>
        )}
        {upload.error && <Alert>{errorMessage(t, upload.error)}</Alert>}
        {upload.data?.failed.map((f) => (
          <Alert key={f.filename}>
            {f.filename}: {t(`errors.${f.code}`, { ...f.params, defaultValue: f.code })}
          </Alert>
        ))}
        {list.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : list.data && list.data.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('media.empty')}</p>
        ) : (
          <ul className="grid max-h-80 grid-cols-3 gap-2 overflow-y-auto sm:grid-cols-4">
            {list.data?.items.map((m) => {
              const isTaken = taken.includes(m.id)
              const isPicked = picked.some((p) => p.id === m.id)
              return (
                <li key={m.id}>
                  <button
                    type="button"
                    aria-pressed={isPicked}
                    aria-label={m.filename}
                    disabled={isTaken || (!isPicked && picked.length >= room)}
                    onClick={() => toggle(m)}
                    className={`relative flex w-full flex-col gap-1 rounded-lg border p-1 text-left text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40 ${isPicked ? 'border-primary ring-1 ring-primary' : ''}`}
                  >
                    <MediaThumb id={m.id} kind={m.kind} name={m.filename} className="aspect-square w-full" />
                    <span className="truncate">{m.filename}</span>
                    <span className="text-muted-foreground">{formatBytes(m.size)}</span>
                    {(isPicked || isTaken) && (
                      <span className="absolute top-2 right-2 rounded-full bg-primary p-0.5 text-primary-foreground">
                        <Check className="size-3" />
                      </span>
                    )}
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button
            disabled={picked.length === 0}
            onClick={() => {
              onPick(picked)
              setPicked([])
              onOpenChange(false)
            }}
          >
            {t('media.add', { count: picked.length })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
