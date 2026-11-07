import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

import { MediaThumb } from './MediaThumb'
import type { DraftReport, PostMedia } from './queries'
import { toSegments, type Segment } from './state'

const STYLE: Record<string, string> = {
  bold: 'font-bold',
  italic: 'italic',
  underline: 'underline',
  strike: 'line-through',
  code: 'rounded bg-muted px-1 font-mono text-[0.9em]',
  pre: 'block rounded bg-muted p-2 font-mono text-[0.9em]',
  blockquote: 'block border-l-2 border-primary pl-2',
  text_url: 'text-primary underline',
  spoiler: 'rounded bg-muted-foreground/30 text-transparent hover:bg-transparent hover:text-inherit',
  custom_emoji: 'rounded-sm outline outline-1 outline-amber-500/60',
}

function SegmentView({ segment, premiumHint }: { segment: Segment; premiumHint: string }) {
  const className = cn(segment.styles.map((s) => STYLE[s]))
  const title = segment.styles.includes('custom_emoji') ? premiumHint : segment.url
  return className || title ? (
    <span className={className} title={title}>
      {segment.text}
    </span>
  ) : (
    <>{segment.text}</>
  )
}

/** The post as Telegram shows it, drawn from the parsed text and entities (never from raw HTML). */
export function Preview({ report, media }: { report: Pick<DraftReport, 'text' | 'entities'> | undefined; media: PostMedia[] }) {
  const { t } = useTranslation()
  const segments = report ? toSegments(report.text, report.entities) : []
  const visual = media.filter((m) => m.type === 'photo' || m.type === 'video' || m.type === 'animation')
  const files = media.filter((m) => !visual.includes(m))
  const empty = segments.length === 0 && media.length === 0
  return (
    <div className="max-w-sm rounded-2xl rounded-bl-sm border bg-card p-1.5 text-sm shadow-sm" aria-label={t('editor.preview')}>
      {visual.length > 0 && (
        <div className={cn('mb-1.5 grid gap-0.5 overflow-hidden rounded-xl', visual.length === 1 ? 'grid-cols-1' : 'grid-cols-2')}>
          {visual.map((m) => (
            <MediaThumb key={m.media_id} id={m.media_id} kind={m.type} name={m.filename} className="aspect-square w-full rounded-none" />
          ))}
        </div>
      )}
      {files.map((m) => (
        <div key={m.media_id} className="mb-1 flex items-center gap-2 rounded-lg bg-muted p-2">
          <MediaThumb id={m.media_id} kind={m.type} name={m.filename} className="size-9" />
          <span className="truncate text-xs">{m.filename}</span>
        </div>
      ))}
      <p className="px-2 pb-1 break-words whitespace-pre-wrap">
        {empty ? (
          <span className="text-muted-foreground">{t('editor.previewEmpty')}</span>
        ) : (
          segments.map((s, i) => <SegmentView key={i} segment={s} premiumHint={t('editor.premiumEmoji')} />)
        )}
      </p>
    </div>
  )
}
