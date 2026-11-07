import { describe, expect, it } from 'vitest'

import { addMinutes, dayToWall, defaultTimeFor, describeWall, formatWall, nextDayAt, parseWall, wallToDay } from './wallTime'

describe('wall time', () => {
  it('parses and formats the form value', () => {
    expect(parseWall('2026-11-07T09:05')).toEqual({ year: 2026, month: 11, day: 7, hour: 9, minute: 5 })
    expect(formatWall({ year: 2026, month: 1, day: 2, hour: 3, minute: 4 })).toBe('2026-01-02T03:04')
    expect(parseWall('')).toBeNull()
    expect(parseWall('2026-11-07')).toBeNull()
    expect(parseWall('2026-11-07T09:05:30')).toBeNull()
  })

  it('moves a time by minutes across midnight, month and year', () => {
    expect(addMinutes('2026-11-07T23:30', 45)).toBe('2026-11-08T00:15')
    expect(addMinutes('2026-12-31T23:59', 1)).toBe('2027-01-01T00:00')
    expect(addMinutes('2026-03-01T00:00', -1)).toBe('2026-02-28T23:59')
    expect(addMinutes('', 5)).toBe('')
    expect(nextDayAt('2026-11-07T15:42', 9)).toBe('2026-11-08T09:00')
    expect(nextDayAt('2026-11-30T23:00', 9)).toBe('2026-12-01T09:00')
  })

  it('turns a calendar day into a wall time and back without a time zone shift', () => {
    const day = new Date(2026, 10, 7) // local midnight, whatever the machine's zone is
    expect(formatWall(dayToWall(day, 14, 30))).toBe('2026-11-07T14:30')
    const w = parseWall('2026-11-07T14:30')!
    expect(wallToDay(w).getDate()).toBe(7)
    expect(wallToDay(w).getMonth()).toBe(10)
  })

  it('shows the time as it is written', () => {
    expect(describeWall({ year: 2026, month: 11, day: 7, hour: 14, minute: 30 }, 'en')).toContain('14:30')
    expect(describeWall({ year: 2026, month: 11, day: 7, hour: 14, minute: 30 }, 'uk')).toContain('14:30')
  })

  it('gives a new day 09:00, or the next full hour when 09:00 has gone', () => {
    const day = new Date(2026, 10, 7)
    const at = (hour: number) => ({ year: 2026, month: 11, day: 7, hour, minute: 20 })
    expect(defaultTimeFor(day, at(7))).toEqual({ hour: 9, minute: 0 })
    expect(defaultTimeFor(day, at(13))).toEqual({ hour: 14, minute: 0 })
    expect(defaultTimeFor(day, at(23))).toEqual({ hour: 23, minute: 59 })
    expect(defaultTimeFor(new Date(2026, 10, 8), at(13))).toEqual({ hour: 9, minute: 0 }) // another day
    expect(defaultTimeFor(day, null)).toEqual({ hour: 9, minute: 0 })
  })
})
