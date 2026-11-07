import { utcToZoned, zonedToUtc } from '@/pages/campaigns/state'

import type { GroupStatus, Intensity } from './queries'

export const INTENSITIES: Intensity[] = ['low', 'medium', 'high']

export const statusVariant: Record<GroupStatus, 'default' | 'success' | 'warning' | 'danger' | 'muted'> = {
  active: 'success',
  paused: 'warning',
  stopped: 'muted',
}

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

// ---- group form ----

export type GroupForm = {
  name: string
  intensity: Intensity
  from: number
  to: number
  timezone: string
  language: string // '' = every account writes in its own language
  endsAt: string // wall time in `timezone`, 'YYYY-MM-DDTHH:mm'; '' = until stopped
}

export const emptyGroupForm = (timezone: string): GroupForm => ({
  name: '',
  intensity: 'medium',
  from: 9,
  to: 23,
  timezone,
  language: '',
  endsAt: '',
})

export function formFromGroup(g: {
  name: string
  intensity: Intensity
  active_from_hour: number
  active_to_hour: number
  timezone: string
  language: string | null
  ends_at: string | null
}): GroupForm {
  return {
    name: g.name,
    intensity: g.intensity,
    from: g.active_from_hour,
    to: g.active_to_hour,
    timezone: g.timezone,
    language: g.language ?? '',
    endsAt: utcToZoned(g.ends_at, g.timezone),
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

export function formProblems(f: GroupForm, now: Date = new Date()): ('name' | 'timezone' | 'endsAt')[] {
  const found: ('name' | 'timezone' | 'endsAt')[] = []
  if (f.name.trim() === '') found.push('name')
  if (!knownTimeZone(f.timezone)) found.push('timezone')
  else if (f.endsAt && new Date(zonedToUtc(f.endsAt, f.timezone) ?? 0) <= now) found.push('endsAt')
  return found
}
