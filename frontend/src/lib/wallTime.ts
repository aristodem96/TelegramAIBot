/** Wall-clock date and time without a time zone, as the campaign form keeps them: `YYYY-MM-DDTHH:mm`. */

export type Wall = { year: number; month: number; day: number; hour: number; minute: number }

const PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/

export function parseWall(value: string): Wall | null {
  const m = PATTERN.exec(value)
  if (!m) return null
  return { year: +m[1], month: +m[2], day: +m[3], hour: +m[4], minute: +m[5] }
}

const pad = (n: number, width = 2) => String(n).padStart(width, '0')

export function formatWall(w: Wall): string {
  return `${pad(w.year, 4)}-${pad(w.month)}-${pad(w.day)}T${pad(w.hour)}:${pad(w.minute)}`
}

/** The date part of a wall time as a local `Date` (midnight), for a calendar. */
export function wallToDay(w: Wall): Date {
  return new Date(w.year, w.month - 1, w.day)
}

export function dayToWall(day: Date, hour: number, minute: number): Wall {
  return { year: day.getFullYear(), month: day.getMonth() + 1, day: day.getDate(), hour, minute }
}

/** "Nov 7, 2026, 14:30" in the interface language, 24-hour like the hour list; the wall time is shown as it is (no zone shifts). */
export function describeWall(w: Wall, locale: string): string {
  const instant = new Date(Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute))
  const options: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC', hourCycle: 'h23' }
  return new Intl.DateTimeFormat(locale, options).format(instant)
}

/** The time a freshly chosen day gets: 09:00, or the next full hour when 09:00 has already passed that day. */
export function defaultTimeFor(day: Date, now: Wall | null): { hour: number; minute: number } {
  const today = now && now.year === day.getFullYear() && now.month === day.getMonth() + 1 && now.day === day.getDate()
  if (!today || now.hour < 9) return { hour: 9, minute: 0 }
  return now.hour >= 23 ? { hour: 23, minute: 59 } : { hour: now.hour + 1, minute: 0 }
}

/** `a` is before `b` (both `YYYY-MM-DDTHH:mm`, which sort as text). */
export const wallBefore = (a: string, b: string) => a < b

/** `value` moved by some minutes (wall-clock arithmetic: a daylight-saving change in between is not considered). */
export function addMinutes(value: string, minutes: number): string {
  const w = parseWall(value)
  if (!w) return value
  const d = new Date(Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute) + minutes * 60_000)
  return formatWall({ year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, day: d.getUTCDate(), hour: d.getUTCHours(), minute: d.getUTCMinutes() })
}

/** The next day after `value` at the given hour. */
export function nextDayAt(value: string, hour: number): string {
  const w = parseWall(value)
  if (!w) return value
  return addMinutes(formatWall({ ...w, hour, minute: 0 }), 24 * 60)
}
