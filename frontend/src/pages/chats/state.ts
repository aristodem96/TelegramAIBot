import type { ChatLink } from './queries'

export type PoolView = {
  key: 'left' | 'excluded' | 'problem' | 'active'
  variant: 'muted' | 'warning' | 'danger' | 'success'
}

/** Where the chat stands for sending: out of the group, excluded by the user, failing in a row, or in the pool. */
export function poolView(c: Pick<ChatLink, 'is_member' | 'is_excluded' | 'is_problem'>): PoolView {
  if (!c.is_member) return { key: 'left', variant: 'muted' }
  if (c.is_excluded) return { key: 'excluded', variant: 'warning' }
  if (c.is_problem) return { key: 'problem', variant: 'danger' }
  return { key: 'active', variant: 'success' }
}

export type WriteView = { key: 'yes' | 'no' | 'unknown' | 'comments'; variant: 'success' | 'danger' | 'muted' }

/** Can the account write there. A channel is written to through its comments, so it has its own label. */
export function writeView(c: Pick<ChatLink, 'type' | 'can_write' | 'has_comments'>): WriteView {
  if (c.type === 'channel') return c.has_comments ? { key: 'comments', variant: 'success' } : { key: 'no', variant: 'muted' }
  if (c.can_write === true) return { key: 'yes', variant: 'success' }
  if (c.can_write === false) return { key: 'no', variant: 'danger' }
  return { key: 'unknown', variant: 'muted' }
}

/** "Writing is forbidden" errors in a row: the group is worth leaving (ADR-021). */
export const suggestLeave = (c: Pick<ChatLink, 'is_member' | 'write_forbidden_errors'>) =>
  c.is_member && c.write_forbidden_errors > 0

export const rowKey = (c: Pick<ChatLink, 'account_id' | 'chat_id'>) => `${c.account_id}:${c.chat_id}`

export type Thresholds = { aliveFrom: number; minMembers: number }
export const DEFAULT_THRESHOLDS: Thresholds = { aliveFrom: 10, minMembers: 0 }

export type ActivityView = { key: 'alive' | 'quiet' | 'dead' | 'unchecked'; variant: 'success' | 'warning' | 'danger' | 'muted' }

/** The chat's activity by the last check and the user's thresholds (the same rule as the server's filter). */
export function activityView(
  c: { messages_24h: number | null; members_count: number | null; activity_checked_at: string | null },
  t: Thresholds,
): ActivityView {
  if (!c.activity_checked_at || c.messages_24h == null) return { key: 'unchecked', variant: 'muted' }
  if (c.messages_24h === 0 || (c.members_count ?? 0) < t.minMembers) return { key: 'dead', variant: 'danger' }
  if (c.messages_24h < t.aliveFrom) return { key: 'quiet', variant: 'warning' }
  return { key: 'alive', variant: 'success' }
}
