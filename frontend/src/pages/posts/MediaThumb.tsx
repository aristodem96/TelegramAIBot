import { File as FileIcon, FileAudio, Film, Image as ImageIcon } from 'lucide-react'

import { cn } from '@/lib/utils'

import { useMediaPreview, type MediaKind } from './queries'

const ICONS = { photo: ImageIcon, animation: Film, video: Film, audio: FileAudio, document: FileIcon } as const

/** A picture for photos and GIFs, an icon for the rest (videos, audio and documents are not rendered in the panel). */
export function MediaThumb({ id, kind, name, className }: { id: number; kind: MediaKind; name: string; className?: string }) {
  const visual = kind === 'photo' || kind === 'animation'
  const preview = useMediaPreview(id, visual)
  const Icon = ICONS[kind]
  return (
    <div className={cn('flex shrink-0 items-center justify-center overflow-hidden rounded-md bg-muted', className)}>
      {visual && preview.data ? (
        <img src={preview.data} alt={name} className="size-full object-cover" />
      ) : (
        <Icon className="size-1/3 text-muted-foreground" aria-hidden />
      )}
    </div>
  )
}
