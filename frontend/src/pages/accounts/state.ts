import type { components } from '@/api/schema'

export type Account = components['schemas']['AccountOut']
export type AccountDetail = components['schemas']['AccountDetailOut']

export type StatusView = {
  key: 'active' | 'paused' | 'dead' | 'disconnected' | 'noConnection' | 'frozen'
  variant: 'success' | 'warning' | 'danger' | 'muted'
  until: string | null // end of a pause, when the account is paused for a while
}

/** What the badge says. A pause that has already ended counts as active (the worker clears it on the next use). */
export function statusView(
  a: Pick<Account, 'status' | 'paused_until'> & { last_error?: string | null },
  now: Date = new Date(),
): StatusView {
  // Telegram froze it (ADR-065): read-only until an appeal wins; the pause it has is not a pause that ends.
  if (a.status === 'paused' && a.last_error === 'FROZEN') return { key: 'frozen', variant: 'danger', until: null }
  // The worker cannot reach Telegram for it (a dead proxy): it looks active but nothing it is asked to do works.
  if ((a.status === 'active' || a.status === 'paused') && a.last_error === 'NO_CONNECTION') {
    return { key: 'noConnection', variant: 'danger', until: null }
  }
  switch (a.status) {
    case 'dead':
      return { key: 'dead', variant: 'danger', until: null }
    case 'disconnected':
      return { key: 'disconnected', variant: 'muted', until: null }
    case 'paused': {
      const until = a.paused_until && new Date(a.paused_until) > now ? a.paused_until : null
      return until ? { key: 'paused', variant: 'warning', until } : { key: 'active', variant: 'success', until: null }
    }
    default:
      return { key: 'active', variant: 'success', until: null }
  }
}

/** The account is on a pause the owner may lift: one still in force and not set by the administration. A pause whose
 * time is over stays `paused` in the database until the account is next used, but it already counts as working. */
export function canResume(a: Pick<Account, 'status' | 'paused_until' | 'last_error'>, now: Date = new Date()): boolean {
  return statusView(a, now).key === 'paused' && a.last_error !== 'ADMIN_PAUSE' && a.last_error !== 'FROZEN'
}

export type SpamView = { key: 'free' | 'limited' | 'blocked' | 'unknown' | 'never'; variant: 'success' | 'danger' | 'muted' }

export function spamView(a: Pick<Account, 'spam_status'>): SpamView {
  switch (a.spam_status) {
    case 'free':
      return { key: 'free', variant: 'success' }
    case 'limited':
      return { key: 'limited', variant: 'danger' }
    case 'blocked':
      return { key: 'blocked', variant: 'danger' }
    case 'unknown':
      return { key: 'unknown', variant: 'muted' }
    default:
      return { key: 'never', variant: 'muted' }
  }
}

/** The @username first (it tells accounts apart), then the name: "@bobby · Bob"; without a username the name, else the
 *  phone, else the id. The same rule as the server's `account_name`. */
export function accountTitle(a: Pick<Account, 'first_name' | 'username' | 'phone' | 'id'>): string {
  if (a.username) return a.first_name ? `@${a.username} · ${a.first_name}` : `@${a.username}`
  return a.first_name || a.phone || `#${a.id}`
}
