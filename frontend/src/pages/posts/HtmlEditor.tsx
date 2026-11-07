import { Bold, Code, Italic, Link2, Quote, SmilePlus, Strikethrough, Underline, EyeOff, SquareCode } from 'lucide-react'
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

import type { Edit } from './state'
import { emojiTag, insertAt, isEmojiId, linkTags, wrapSelection } from './state'

type Emoji = { document_id: string; char: string }
type Props = { value: string; onChange: (value: string) => void; emoji: Emoji[] }

const TAGS = [
  { key: 'bold', icon: Bold, open: '<b>', close: '</b>' },
  { key: 'italic', icon: Italic, open: '<i>', close: '</i>' },
  { key: 'underline', icon: Underline, open: '<u>', close: '</u>' },
  { key: 'strike', icon: Strikethrough, open: '<s>', close: '</s>' },
  { key: 'spoiler', icon: EyeOff, open: '<tg-spoiler>', close: '</tg-spoiler>' },
  { key: 'code', icon: Code, open: '<code>', close: '</code>' },
  { key: 'pre', icon: SquareCode, open: '<pre>', close: '</pre>' },
  { key: 'quote', icon: Quote, open: '<blockquote>', close: '</blockquote>' },
] as const

function ToolButton({ label, pressed, onClick, children }: { label: string; pressed?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <Button type="button" variant={pressed ? 'secondary' : 'ghost'} size="icon" aria-label={label} title={label} aria-pressed={pressed} onClick={onClick}>
      {children}
    </Button>
  )
}

/** Telegram-HTML in a text box with buttons that wrap the selection, a link form and Premium emoji insertion. */
export function HtmlEditor({ value, onChange, emoji }: Props) {
  const { t } = useTranslation()
  const area = useRef<HTMLTextAreaElement>(null)
  const pending = useRef<Edit | null>(null)
  const [panel, setPanel] = useState<'link' | 'emoji' | null>(null)
  const [url, setUrl] = useState('')
  const [emojiId, setEmojiId] = useState('')
  const [emojiChar, setEmojiChar] = useState('')

  // The new value arrives with the next render; only then the cursor can be put where the edit left it.
  useLayoutEffect(() => {
    const edit = pending.current
    if (edit && area.current) {
      area.current.focus()
      area.current.setSelectionRange(edit.start, edit.end)
      pending.current = null
    }
  }, [value])

  function selection(): [number, number] {
    const el = area.current
    return el ? [el.selectionStart, el.selectionEnd] : [value.length, value.length]
  }

  function apply(make: (start: number, end: number) => Edit) {
    const [start, end] = selection()
    const edit = make(start, end)
    pending.current = edit
    onChange(edit.value)
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-0.5 rounded-md border p-1" role="toolbar" aria-label={t('editor.toolbar')}>
        {TAGS.map(({ key, icon: Icon, open, close }) => (
          <ToolButton key={key} label={t(`editor.tags.${key}`)} onClick={() => apply((s, e) => wrapSelection(value, s, e, open, close))}>
            <Icon />
          </ToolButton>
        ))}
        <ToolButton label={t('editor.tags.link')} pressed={panel === 'link'} onClick={() => setPanel(panel === 'link' ? null : 'link')}>
          <Link2 />
        </ToolButton>
        <ToolButton label={t('editor.tags.emoji')} pressed={panel === 'emoji'} onClick={() => setPanel(panel === 'emoji' ? null : 'emoji')}>
          <SmilePlus />
        </ToolButton>
      </div>

      {panel === 'link' && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!url.trim()) return
            const [open, close] = linkTags(url.trim())
            apply((s, en) => wrapSelection(value, s, en, open, close))
            setUrl('')
            setPanel(null)
          }}
        >
          <Input type="url" aria-label={t('editor.linkUrl')} placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />
          <Button type="submit" variant="secondary">
            {t('editor.insert')}
          </Button>
        </form>
      )}

      {panel === 'emoji' && (
        <div className="flex flex-col gap-2 rounded-md border p-2">
          <p className="text-xs text-muted-foreground">{emoji.length > 0 ? t('editor.emojiHint') : t('editor.emojiNone')}</p>
          {emoji.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {emoji.map((e) => (
                <Button
                  key={e.document_id}
                  type="button"
                  variant="outline"
                  size="icon"
                  title={e.document_id}
                  aria-label={`${t('editor.tags.emoji')} ${e.char}`}
                  onClick={() => apply((s, en) => insertAt(value, s, en, emojiTag(e.document_id, e.char)))}
                >
                  {e.char}
                </Button>
              ))}
            </div>
          )}
          <form
            className="grid gap-2 sm:grid-cols-[1fr_6rem_auto]"
            onSubmit={(e) => {
              e.preventDefault()
              if (!isEmojiId(emojiId)) return
              apply((s, en) => insertAt(value, s, en, emojiTag(emojiId.trim(), emojiChar.trim())))
              setEmojiId('')
              setEmojiChar('')
            }}
          >
            <Input inputMode="numeric" aria-label={t('editor.emojiId')} placeholder={t('editor.emojiId')} value={emojiId} onChange={(e) => setEmojiId(e.target.value)} />
            <Input aria-label={t('editor.emojiChar')} placeholder="🙂" maxLength={8} value={emojiChar} onChange={(e) => setEmojiChar(e.target.value)} />
            <Button type="submit" variant="secondary" disabled={!isEmojiId(emojiId)}>
              {t('editor.insert')}
            </Button>
          </form>
        </div>
      )}

      <textarea
        ref={area}
        aria-label={t('editor.text')}
        rows={12}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={t('editor.textPlaceholder')}
        spellCheck
        className="min-h-48 w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring"
      />
    </div>
  )
}
