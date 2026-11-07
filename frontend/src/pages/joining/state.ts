import type { JoinItemStatus, JoinTask, PreviewItem } from './queries'

/** Links as typed: separated by new lines, spaces, commas or semicolons; empty and repeated ones are dropped. */
export function splitLinks(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean))]
}

export const MAX_PREVIEW_LINKS = 20

export type StatusVariant = 'success' | 'warning' | 'danger' | 'muted' | 'default'

export const itemStatusVariant: Record<JoinItemStatus, StatusVariant> = {
  pending: 'default',
  joined: 'success',
  already: 'muted',
  requested: 'warning',
  failed: 'danger',
  skipped: 'muted',
}

/** Share of the task that is no longer waiting (done, failed or skipped), 0–100. */
export function taskProgress(t: Pick<JoinTask, 'total' | 'pending'>): number {
  return t.total === 0 ? 100 : Math.round(((t.total - t.pending) / t.total) * 100)
}

/**
 * Folder chats the user switched off. The task joins only the listed chats, so with nothing switched off the filter is
 * null (everything), otherwise it is the list of chats to join that stay switched on (members are not listed).
 */
export function chatFilter(items: PreviewItem[], off: ReadonlySet<number>): number[] | null {
  const chats = items.flatMap((i) => (i.status === 'ok' ? i.chats : []))
  if (!chats.some((c) => off.has(c.tg_chat_id))) return null
  return [...new Set(chats.filter((c) => !c.is_member && !off.has(c.tg_chat_id)).map((c) => c.tg_chat_id))]
}

/** Rough time for the whole task: one account joins one link per interval, accounts work in parallel. */
export function estimateSeconds(links: number, intervalSeconds: number): number {
  return Math.max(0, links - 1) * intervalSeconds
}

export function formatDuration(seconds: number, t: (key: string, o?: Record<string, unknown>) => string): string {
  if (seconds < 90) return t('joining.durationSeconds', { count: Math.round(seconds) })
  if (seconds < 5400) return t('joining.durationMinutes', { count: Math.round(seconds / 60) })
  return t('joining.durationHours', { count: Math.round(seconds / 360) / 10 })
}
