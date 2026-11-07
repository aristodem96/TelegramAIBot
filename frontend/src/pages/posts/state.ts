import type { components } from '@/api/schema'

import type { Issue } from './queries'

type Entity = { type: string; offset: number; length: number; url?: string }
export type Entities = components['schemas']['DraftReport']['entities']

export type Segment = {
  text: string
  /** entity types active on this stretch of text, e.g. ['bold', 'spoiler'] */
  styles: string[]
  url?: string
}

/**
 * Splits text into stretches with the same formatting. Telegram offsets are in UTF-16 units, exactly what JavaScript
 * strings index by, so they apply directly.
 */
export function toSegments(text: string, entities: Entities): Segment[] {
  const list = (entities as Entity[]).filter((e) => e.length > 0 && e.offset >= 0 && e.offset + e.length <= text.length)
  const cuts = new Set<number>([0, text.length])
  for (const e of list) {
    cuts.add(e.offset)
    cuts.add(e.offset + e.length)
  }
  const points = [...cuts].sort((a, b) => a - b)
  const segments: Segment[] = []
  for (let i = 0; i < points.length - 1; i++) {
    const [from, to] = [points[i], points[i + 1]]
    const active = list.filter((e) => e.offset <= from && e.offset + e.length >= to)
    segments.push({
      text: text.slice(from, to),
      styles: active.map((e) => e.type),
      url: active.find((e) => e.type === 'text_url')?.url,
    })
  }
  return segments
}

export type Edit = { value: string; start: number; end: number }

/** Wraps the selection in a tag pair; with nothing selected the cursor lands between the tags. */
export function wrapSelection(value: string, start: number, end: number, open: string, close: string): Edit {
  const selected = value.slice(start, end)
  return {
    value: value.slice(0, start) + open + selected + close + value.slice(end),
    start: start + open.length,
    end: start + open.length + selected.length,
  }
}

export function insertAt(value: string, start: number, end: number, text: string): Edit {
  return { value: value.slice(0, start) + text + value.slice(end), start: start + text.length, end: start + text.length }
}

const escapeAttr = (s: string) => s.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')

export const linkTags = (url: string): [string, string] => [`<a href="${escapeAttr(url)}">`, '</a>']

/** The Premium emoji markup the API reads; `char` is what users without Premium see. */
export const emojiTag = (id: string, char: string) => `<tg-emoji emoji-id="${id}">${char || '🙂'}</tg-emoji>`

export const isEmojiId = (value: string) => /^\d{5,20}$/.test(value.trim())

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit++
  }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`
}

/** Errors first, then warnings. */
export const sortIssues = (issues: Issue[]) =>
  [...issues].sort((a, b) => Number(b.level === 'error') - Number(a.level === 'error'))

export const MAX_MEDIA = 10
