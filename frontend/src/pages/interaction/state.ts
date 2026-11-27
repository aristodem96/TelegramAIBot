import { utcToZoned, zonedToUtc } from '@/pages/campaigns/state'

import type { GroupStatus, Intensity } from './queries'

export const INTENSITIES: Intensity[] = ['low', 'medium', 'high']

export const statusVariant: Record<GroupStatus, 'default' | 'success' | 'warning' | 'danger' | 'muted'> = {
  active: 'success',
  paused: 'warning',
  stopped: 'muted',
}

export const BROWSE_SCOPES = ['both', 'channels', 'groups'] as const
export type BrowseScope = (typeof BROWSE_SCOPES)[number]
/** % of looked-at posts liked while browsing when the group sets none (the server's value per intensity). */
export const BROWSE_CHANCE: Record<Intensity, number> = { low: 5, medium: 10, high: 15 }

export const LANGUAGES = ['uk', 'en', 'ru', 'es', 'pl', 'de', 'fr', 'pt', 'tr', 'it']
export const MESSAGE_LENGTHS = ['very short', 'short', 'medium'] as const
export const EMOJI_HABITS = ['never', 'rarely', 'often'] as const
export const MAX_INTERESTS = 10

/** "09:00–23:00", or "around the clock" when the hours are equal (the server's rule). */
export function hoursLabel(from: number, to: number, roundTheClock: string): string {
  const two = (n: number) => String(n).padStart(2, '0')
  return from === to ? roundTheClock : `${two(from)}:00–${two(to)}:00`
}

export function splitInterests(text: string): string[] {
  return text
    .split(/[,\n;]/)
    .map((s) => s.trim())
    .filter(Boolean)
    .filter((s, i, all) => all.indexOf(s) === i)
}

/** Why a member does not act right now, or null when they do. Order matters: the account problem is the root cause. */
export function memberState(
  m: {
    status: string
    left_reason: string | null
    paused_until: string | null
    account_status: string
    account_paused_until: string | null
  },
  now: Date = new Date(),
): { key: 'active' | 'left' | 'memberPaused' | 'accountPaused' | 'accountDead' | 'accountOff'; until: string | null } {
  if (m.status === 'left') return { key: 'left', until: null }
  if (m.account_status === 'dead') return { key: 'accountDead', until: null }
  if (m.account_status === 'disconnected') return { key: 'accountOff', until: null }
  if (m.account_paused_until && new Date(m.account_paused_until) > now && m.account_status === 'paused') {
    return { key: 'accountPaused', until: m.account_paused_until }
  }
  if (m.paused_until && new Date(m.paused_until) > now) return { key: 'memberPaused', until: m.paused_until }
  return { key: 'active', until: null }
}

/** Steps whose note is a reason code (why the account did not write); for the others it is a partner or an error. */
export const REASON_STEPS = new Set(['idle', 'browsed', 'reacted', 'nothing'])
const DANGER_STEPS = new Set(['no_peer', 'no_connection', 'restricted', 'spam_suspected', 'dead'])
const WARNING_STEPS = new Set(['ai_error', 'not_ready', 'flood_wait', 'error'])
const BLOCKING_REASONS = new Set([
  'LIMIT_DAY', 'LIMIT_HOUR', 'GROUP_LIMIT', 'ACTIVE_DIALOGS', 'NEW_DIALOGS_DAY', 'NO_FREE_PARTNER', 'SINGLE_ACCOUNT',
  'ACCOUNT_NOT_AVAILABLE',
])

/** How the last step of a member reads: a problem to fix, a limit in the way, or the usual course. */
export function lastStepTone(step: string, note: string | null): 'normal' | 'warning' | 'danger' {
  if (DANGER_STEPS.has(step)) return 'danger'
  if (WARNING_STEPS.has(step)) return 'warning'
  return note && REASON_STEPS.has(step) && BLOCKING_REASONS.has(note) ? 'warning' : 'normal'
}

// ---- group form ----

export type GroupForm = {
  name: string
  intensity: Intensity
  from: number
  to: number
  timezone: string
  language: string // '' = every account writes in its own language
  endsAt: string // wall time in `timezone`, 'YYYY-MM-DDTHH:mm'; '' = until stopped
  browse: boolean // between messages scroll chats, view and like posts (ADR-037)
  browseScope: BrowseScope
  browseChance: string // % of liked posts; '' = by intensity
}

export const emptyGroupForm = (timezone: string): GroupForm => ({
  name: '',
  intensity: 'medium',
  from: 9,
  to: 23,
  timezone,
  language: '',
  endsAt: '',
  browse: true,
  browseScope: 'both',
  browseChance: '',
})

export function formFromGroup(g: {
  name: string
  intensity: Intensity
  active_from_hour: number
  active_to_hour: number
  timezone: string
  language: string | null
  ends_at: string | null
  browse_enabled: boolean
  browse_scope: BrowseScope
  browse_reaction_chance: number | null
}): GroupForm {
  return {
    name: g.name,
    intensity: g.intensity,
    from: g.active_from_hour,
    to: g.active_to_hour,
    timezone: g.timezone,
    language: g.language ?? '',
    endsAt: utcToZoned(g.ends_at, g.timezone),
    browse: g.browse_enabled,
    browseScope: g.browse_scope,
    browseChance: g.browse_reaction_chance == null ? '' : String(g.browse_reaction_chance),
  }
}

/** Fields shared by creating and updating a group. */
export function toFields(f: GroupForm) {
  return {
    name: f.name.trim(),
    intensity: f.intensity,
    active_from_hour: f.from,
    active_to_hour: f.to,
    timezone: f.timezone.trim(),
    language: f.language || null,
    ends_at: f.endsAt ? zonedToUtc(f.endsAt, f.timezone) : null,
    browse_enabled: f.browse,
    browse_scope: f.browseScope,
    browse_reaction_chance: f.browseChance.trim() === '' ? null : Number(f.browseChance),
  }
}

/** Browsers disagree on the canonical list ("Europe/Kyiv" vs "Europe/Kiev"), so ask the engine whether it knows the name. */
export function knownTimeZone(name: string): boolean {
  try {
    new Intl.DateTimeFormat('en', { timeZone: name.trim() })
    return name.trim() !== ''
  } catch {
    return false
  }
}

export function formProblems(f: GroupForm, now: Date = new Date()): ('name' | 'timezone' | 'endsAt' | 'browseChance')[] {
  const found: ('name' | 'timezone' | 'endsAt' | 'browseChance')[] = []
  if (f.name.trim() === '') found.push('name')
  const chance = f.browseChance.trim()
  if (chance !== '' && !(/^\d+$/.test(chance) && Number(chance) <= 100)) found.push('browseChance')
  if (!knownTimeZone(f.timezone)) found.push('timezone')
  else if (f.endsAt && new Date(zonedToUtc(f.endsAt, f.timezone) ?? 0) <= now) found.push('endsAt')
  return found
}
