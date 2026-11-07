import type { Variant } from './queries'

export const hasPremiumEmoji = (v: Pick<Variant, 'entities'>) => v.entities.some((e) => e.type === 'custom_emoji')

/** A short name for a saved AI post: the start of the task, cut at a word. */
export function titleFrom(text: string, prefix = 'AI'): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  const cut = clean.length > 60 ? `${clean.slice(0, 60).replace(/\s+\S*$/, '')}…` : clean
  return `${prefix}: ${cut}`.slice(0, 255)
}

/** Bar widths (percent of the biggest value, at least a sliver for non-zero values) for a usage chart. */
export function barWidths(values: number[]): number[] {
  const max = Math.max(0, ...values)
  return values.map((v) => (max === 0 || v === 0 ? 0 : Math.max(2, Math.round((v / max) * 100))))
}

/** Share of input served from the cache: the cheap part of the bill. */
export function cacheShare(u: { input_tokens: number; cache_read_tokens: number }): number {
  const all = u.input_tokens + u.cache_read_tokens
  return all === 0 ? 0 : Math.round((u.cache_read_tokens / all) * 100)
}

export const PERIODS = [7, 30, 90] as const
export const ACTIONS = ['rewrite', 'shorten', 'expand', 'translate'] as const
