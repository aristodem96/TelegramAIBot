import type { components } from '@/api/schema'

import type { CampaignDetail, CampaignPayload, ScheduleCheckBody } from './queries'

type Schemas = components['schemas']
export type ChatType = Schemas['ChatType']

export type FormTarget = {
  chatId: number
  title: string
  type: ChatType
  hasComments: boolean
  enabled: boolean
  accountId: number | null
  offset: string // '' = the campaign's value
  offsetTo?: string // with `offset`: the last post of the channel's own range ('' = only that post)
}

export type FormPost = { id: number; title: string | null; preview: string }
export type IntervalUnit = 'seconds' | 'minutes' | 'hours' | 'days'

/** The planner looks at campaigns every 30 s (ADR-024): a shorter interval cannot be kept. Same floor as the API. */
export const MIN_INTERVAL_SECONDS = 30

export type FormState = {
  name: string
  targetMode: Schemas['TargetMode']
  senderMode: Schemas['SenderMode']
  allowFallback: boolean
  postRotation: Schemas['PostRotation']

  contentMode: 'posts' | 'ai'
  posts: FormPost[] // in sending order
  aiTemplateId: number | null
  aiMode: 'approval' | 'auto'
  aiBuffer: string

  accountIds: number[]
  targets: FormTarget[]

  scheduleType: Schemas['ScheduleType']
  runAt: string // local wall time in `timezone`, 'YYYY-MM-DDTHH:mm'; '' = start at once
  intervalValue: string
  intervalUnit: IntervalUnit
  cron: string
  timezone: string
  startsAt: string
  endsAt: string

  commentPostOffset: string
  commentPostOffsetTo?: string // '' = only the one post; else a comment under each post of the range
  skipAlreadyCommented: boolean
  pin: boolean
  silent: boolean
  deletePrevious: boolean

  pauseMin: string
  pauseMax: string
  idleActivity: boolean
  activityScope: Schemas['ActivityScope']
  activityReactionChance: string
  autoReplyId: number | null // auto-reply template (ADR-038); null = the accounts do not answer

  recipientsText: string // the list of people of a private-messages campaign (ADR-044), added when it is saved // pasted, added to the campaign's list when it is saved
  recipientsTotal: number // already in the list
}

export const emptyForm = (timezone: string): FormState => ({
  name: '',
  targetMode: 'groups',
  senderMode: 'any',
  allowFallback: true,
  postRotation: 'sequential',
  contentMode: 'posts',
  posts: [],
  aiTemplateId: null,
  aiMode: 'approval',
  aiBuffer: '2',
  accountIds: [],
  targets: [],
  scheduleType: 'once',
  runAt: '',
  intervalValue: '1',
  intervalUnit: 'days',
  cron: '0 9 * * *',
  timezone,
  startsAt: '',
  endsAt: '',
  commentPostOffset: '1',
  commentPostOffsetTo: '',
  skipAlreadyCommented: true,
  pin: false,
  silent: false,
  deletePrevious: false,
  pauseMin: '',
  pauseMax: '',
  idleActivity: false,
  activityScope: 'both',
  activityReactionChance: '15',
  autoReplyId: null,
  recipientsText: '',
  recipientsTotal: 0,
})

export const CRON_PRESETS = [
  { key: 'daily', cron: '0 9 * * *' },
  { key: 'weekdays', cron: '0 9 * * 1-5' },
  { key: 'twice', cron: '0 9,18 * * *' },
  { key: 'hourly', cron: '0 * * * *' },
] as const

// ---- time zones ----

function formatter(timeZone: string): Intl.DateTimeFormat {
  const options: Intl.DateTimeFormatOptions = {
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }
  try {
    return new Intl.DateTimeFormat('en-US', { ...options, timeZone })
  } catch {
    // A zone that is being typed ("", "Ki") is not a name yet: UTC keeps the page alive; the forms flag the name itself.
    return new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' })
  }
}

function parts(ms: number, timeZone: string) {
  const f = formatter(timeZone)
  const get = Object.fromEntries(f.formatToParts(new Date(ms)).map((p) => [p.type, p.value]))
  return { y: +get.year, mo: +get.month, d: +get.day, h: +get.hour, mi: +get.minute }
}

/** Offset of `timeZone` from UTC at an instant, in ms. */
function offsetAt(ms: number, timeZone: string): number {
  const p = parts(ms, timeZone)
  return Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi) - Math.floor(ms / 60000) * 60000
}

/** "2026-12-01T10:00" read as wall time in `timeZone` -> the UTC instant as ISO. */
export function zonedToUtc(local: string, timeZone: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(local)
  if (!m) return null
  const guess = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5])
  let utc = guess - offsetAt(guess, timeZone)
  utc = guess - offsetAt(utc, timeZone) // the offset at the real instant (across a DST change)
  return new Date(utc).toISOString()
}

/** A UTC instant as wall time in `timeZone`, for a datetime-local input. */
export function utcToZoned(iso: string | null | undefined, timeZone: string): string {
  if (!iso) return ''
  const p = parts(new Date(iso).getTime(), timeZone)
  const two = (n: number) => String(n).padStart(2, '0')
  return `${p.y}-${two(p.mo)}-${two(p.d)}T${two(p.h)}:${two(p.mi)}`
}

export function timeZones(): string[] {
  const list = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf?.('timeZone')
  return list && list.length > 0 ? ['UTC', ...list.filter((z) => z !== 'UTC')] : ['UTC', 'Europe/Kyiv', 'Europe/London']
}

// ---- interval ----

const UNIT_SECONDS: Record<IntervalUnit, number> = { seconds: 1, minutes: 60, hours: 3600, days: 86400 }

/** The interval in seconds, or null when it is not a positive number. It can still be below the floor: see `stepProblems`. */
export function intervalSeconds(value: string, unit: IntervalUnit): number | null {
  const n = Number(value)
  return value.trim() !== '' && Number.isFinite(n) && n > 0 ? Math.round(n * UNIT_SECONDS[unit]) : null
}

export function splitInterval(seconds: number | null): { value: string; unit: IntervalUnit } {
  if (!seconds) return { value: '1', unit: 'days' }
  if (seconds % 86400 === 0) return { value: String(seconds / 86400), unit: 'days' }
  if (seconds % 3600 === 0) return { value: String(seconds / 3600), unit: 'hours' }
  if (seconds % 60 === 0) return { value: String(seconds / 60), unit: 'minutes' }
  return { value: String(seconds), unit: 'seconds' }
}

/** How many runs fit between the start and the end of an interval schedule (null when it cannot be told). */
export function estimateRuns(f: Pick<FormState, 'scheduleType' | 'intervalValue' | 'intervalUnit' | 'startsAt' | 'endsAt' | 'timezone'>): number | null {
  if (f.scheduleType !== 'interval' || !f.startsAt || !f.endsAt) return null
  const seconds = intervalSeconds(f.intervalValue, f.intervalUnit)
  if (seconds === null || seconds < MIN_INTERVAL_SECONDS) return null
  const start = zonedToUtc(f.startsAt, f.timezone)
  const end = zonedToUtc(f.endsAt, f.timezone)
  if (!start || !end) return null
  const span = (new Date(end).getTime() - new Date(start).getTime()) / 1000
  return span >= 0 ? Math.floor(span / seconds) + 1 : null
}

/** What the server needs to tell whether the schedule fits the accounts' pace; null while there is nothing to check. */
export function toScheduleCheck(f: FormState): ScheduleCheckBody | null {
  if (f.scheduleType === 'once') return null
  const interval = usesInterval(f) ? intervalSeconds(f.intervalValue, f.intervalUnit) : null
  if (usesInterval(f) && (interval === null || interval < MIN_INTERVAL_SECONDS)) return null
  if (f.scheduleType === 'cron' && f.cron.trim() === '') return null
  if (f.targetMode === 'direct' || f.accountIds.length === 0 || !f.targets.some((t) => t.enabled)) return null
  return {
    account_ids: f.accountIds,
    targets: f.targets.map((t) => ({ chat_id: t.chatId, enabled: t.enabled, account_id: f.senderMode === 'fixed' ? t.accountId : null })),
    target_mode: f.targetMode,
    sender_mode: f.senderMode,
    allow_fallback: f.allowFallback,
    pause_min_seconds: num(f.pauseMin),
    pause_max_seconds: num(f.pauseMax),
    idle_activity: f.idleActivity,
    schedule_type: f.scheduleType,
    interval_seconds: interval,
    cron: f.scheduleType === 'cron' ? f.cron.trim() : null,
    timezone: f.timezone,
  }
}

/** Interval campaigns and continuous ones (there it is the gap between two posts of an account to one chat). */
export const usesInterval = (f: Pick<FormState, 'scheduleType'>): boolean =>
  f.scheduleType === 'interval' || f.scheduleType === 'continuous'

/** Switching to "continuous" fills sensible values: a post per account every 45–55 s, one hour per chat (ADR-040). */
export function scheduleTypePatch(f: FormState, scheduleType: FormState['scheduleType']): Partial<FormState> {
  if (scheduleType !== 'continuous' || f.scheduleType === 'continuous') return { scheduleType }
  const patch: Partial<FormState> = { scheduleType }
  if (f.intervalUnit === 'days' || f.intervalUnit === 'seconds') Object.assign(patch, { intervalValue: '60', intervalUnit: 'minutes' })
  if (f.pauseMin.trim() === '' && f.pauseMax.trim() === '') Object.assign(patch, { pauseMin: '45', pauseMax: '55' })
  if (f.senderMode === 'any') patch.senderMode = 'all' // the owner's simple mode: every account to all its groups
  return patch
}

// ---- form <-> API ----

export function fromCampaign(c: CampaignDetail): FormState {
  const interval = splitInterval(c.interval_seconds)
  return {
    name: c.name,
    targetMode: c.target_mode,
    senderMode: c.sender_mode,
    allowFallback: c.allow_fallback,
    postRotation: c.post_rotation,
    contentMode: c.ai_mode === 'off' ? 'posts' : 'ai',
    posts: c.posts.map((p) => ({ id: p.post_id, title: p.title, preview: p.text_preview })),
    aiTemplateId: c.ai_template_id,
    aiMode: c.ai_mode === 'auto' ? 'auto' : 'approval',
    aiBuffer: String(c.ai_buffer),
    accountIds: c.accounts.map((a) => a.account_id),
    targets: c.targets.map((t) => ({
      chatId: t.chat_id,
      title: t.title,
      type: t.type,
      hasComments: t.has_comments,
      enabled: t.enabled,
      accountId: t.account_id,
      offset: t.comment_post_offset === null ? '' : String(t.comment_post_offset),
      offsetTo: t.comment_post_offset_to == null ? '' : String(t.comment_post_offset_to),
    })),
    scheduleType: c.schedule_type === 'interval' ? 'continuous' : c.schedule_type, // legacy: the same since ADR-040
    runAt: utcToZoned(c.run_at, c.timezone),
    intervalValue: interval.value,
    intervalUnit: interval.unit,
    cron: c.cron ?? '0 9 * * *',
    timezone: c.timezone,
    startsAt: utcToZoned(c.starts_at, c.timezone),
    endsAt: utcToZoned(c.ends_at, c.timezone),
    commentPostOffset: String(c.comment_post_offset),
    commentPostOffsetTo: c.comment_post_offset_to == null ? '' : String(c.comment_post_offset_to),
    skipAlreadyCommented: c.skip_already_commented,
    pin: c.pin,
    silent: c.silent,
    deletePrevious: c.delete_previous,
    pauseMin: c.pause_min_seconds === null ? '' : String(c.pause_min_seconds),
    pauseMax: c.pause_max_seconds === null ? '' : String(c.pause_max_seconds),
    idleActivity: c.idle_activity,
    activityScope: c.activity_scope,
    activityReactionChance: String(c.activity_reaction_chance),
    autoReplyId: c.auto_reply_template_id,
    recipientsText: '',
    recipientsTotal: c.recipients_total,
  }
}

const num = (v: string): number | null => (v.trim() === '' || !Number.isFinite(Number(v)) ? null : Math.round(Number(v)))

/** The whole form as an API body. Sent in full on update too, so a cleared field really clears. */
export function toPayload(f: FormState): CampaignPayload {
  const once = f.scheduleType === 'once'
  const enabled = f.targets.filter((t) => t.enabled)
  return {
    name: f.name.trim(),
    target_mode: f.targetMode,
    sender_mode: f.senderMode,
    allow_fallback: f.allowFallback,
    post_rotation: f.postRotation,

    post_ids: f.contentMode === 'posts' ? f.posts.map((p) => p.id) : [],
    ai_mode: f.contentMode === 'ai' ? f.aiMode : 'off',
    ai_template_id: f.contentMode === 'ai' ? f.aiTemplateId : null,
    ai_buffer: num(f.aiBuffer) ?? 2,

    account_ids: f.accountIds,
    targets: (f.targetMode === 'direct' ? [] : f.targets).map((t) => ({
      chat_id: t.chatId,
      enabled: t.enabled,
      account_id: f.senderMode === 'fixed' ? t.accountId : null,
      comment_post_offset: t.type === 'channel' ? num(t.offset) : null,
      comment_post_offset_to: t.type === 'channel' && num(t.offset) !== null ? num(t.offsetTo ?? '') : null,
    })),

    schedule_type: f.scheduleType,
    run_at: once && f.runAt ? zonedToUtc(f.runAt, f.timezone) : null,
    interval_seconds: usesInterval(f) ? intervalSeconds(f.intervalValue, f.intervalUnit) : null,
    cron: f.scheduleType === 'cron' ? f.cron.trim() : null,
    timezone: f.timezone,
    starts_at: !once && f.startsAt ? zonedToUtc(f.startsAt, f.timezone) : null,
    ends_at: !once && f.endsAt ? zonedToUtc(f.endsAt, f.timezone) : null,

    comment_post_offset: num(f.commentPostOffset) ?? 1,
    comment_post_offset_to: num(f.commentPostOffsetTo ?? ''),
    skip_already_commented: f.skipAlreadyCommented,
    pin: f.targetMode === 'direct' ? false : f.pin,
    silent: f.silent,
    delete_previous: f.targetMode === 'direct' ? false : f.deletePrevious,

    pause_min_seconds: num(f.pauseMin),
    pause_max_seconds: num(f.pauseMax),
    idle_activity: f.idleActivity,
    activity_scope: f.activityScope,
    activity_reaction_chance: num(f.activityReactionChance) ?? 15,
    activity_chat_ids: f.idleActivity && f.activityScope === 'selected' ? enabled.map((t) => t.chatId) : null,
    auto_reply_template_id: f.autoReplyId,
  }
}

// ---- steps ----

export const STEPS = ['basics', 'content', 'accounts', 'targets', 'schedule', 'options', 'review'] as const
export type StepKey = (typeof STEPS)[number]

/** There is somebody to write to (already kept or pasted just now). */
export const hasPeople = (f: Pick<FormState, 'recipientsText' | 'recipientsTotal'>): boolean =>
  f.recipientsTotal > 0 || f.recipientsText.trim() !== ''

/** Codes of what is missing in each step (translated as `campaignForm.problems.<code>`); empty = the step is fine. */
export const COMMENT_RANGE_MAX = 10 // posts commented in one run of a channel at most (the server's limit)

/** "From … to …" posts of a channel: the end before the start, or more than 10 posts in a run. */
function rangeBad(from: string, to: string | undefined): boolean {
  const a = num(from)
  const b = num(to ?? '')
  return a !== null && b !== null && (b < a || b - a + 1 > COMMENT_RANGE_MAX)
}

export function stepProblems(f: FormState): Record<StepKey, string[]> {
  const pauseMin = num(f.pauseMin)
  const pauseMax = num(f.pauseMax)
  const enabled = f.targets.filter((t) => t.enabled)
  const schedule: string[] = []
  if (usesInterval(f)) {
    const seconds = intervalSeconds(f.intervalValue, f.intervalUnit)
    if (seconds === null) schedule.push('INTERVAL')
    else if (seconds < MIN_INTERVAL_SECONDS) schedule.push('INTERVAL_TOO_SHORT')
  }
  if (f.scheduleType === 'cron' && f.cron.trim() === '') schedule.push('CRON')
  if (f.startsAt && f.endsAt && f.endsAt <= f.startsAt) schedule.push('END_BEFORE_START')
  if (pauseMin !== null && pauseMax !== null && pauseMin > pauseMax) schedule.push('PAUSE_RANGE') // the pace lives in the schedule step
  return {
    basics: f.name.trim() === '' ? ['NAME'] : [],
    content:
      f.targetMode === 'direct' && f.contentMode === 'ai'
        ? ['DIRECT_NEEDS_POSTS'] // private messages use the campaign's own posts (ADR-044)
        : f.contentMode === 'posts'
        ? f.posts.length === 0
          ? ['NO_POSTS']
          : []
        : f.aiTemplateId === null
          ? ['AI_TEMPLATE']
          : [],
    accounts: f.accountIds.length === 0 ? ['NO_ACCOUNTS'] : [],
    targets: [
      ...(f.targetMode === 'direct' ? (hasPeople(f) ? [] : ['NO_RECIPIENTS']) : enabled.length === 0 ? ['NO_TARGETS'] : []),
      ...(f.targetMode !== 'direct' && f.senderMode === 'fixed' && enabled.some((t) => t.accountId === null) ? ['FIXED_WITHOUT_ACCOUNT'] : []),
    ],
    schedule,
    options: rangeBad(f.commentPostOffset, f.commentPostOffsetTo) || enabled.some((t) => t.type === 'channel' && t.offset !== '' && rangeBad(t.offset, t.offsetTo))
      ? ['COMMENT_RANGE']
      : [],
    review: [],
  }
}

export const firstBadStep = (problems: Record<StepKey, string[]>): StepKey | null =>
  STEPS.find((s) => problems[s].length > 0) ?? null
