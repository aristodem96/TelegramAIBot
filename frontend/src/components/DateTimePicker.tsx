import { CalendarClock, X } from 'lucide-react'
import { useState } from 'react'
import { DayPicker } from 'react-day-picker'
import { enUS, ru, uk } from 'react-day-picker/locale'
import 'react-day-picker/style.css'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { dayToWall, defaultTimeFor, describeWall, formatWall, parseWall, wallToDay } from '@/lib/wallTime'

const LOCALES = { uk, ru, en: enUS } as const
const HOURS = Array.from({ length: 24 }, (_, i) => i)
const MINUTES = Array.from({ length: 60 }, (_, i) => i)
const two = (n: number) => String(n).padStart(2, '0')

export type Preset = { label: string; value: string }

type Props = {
  id?: string
  /** Wall time `YYYY-MM-DDTHH:mm` in the campaign's time zone; '' = not set. */
  value: string
  onChange: (value: string) => void
  /** What an empty field means, shown instead of a date ("Right after Start", "No end" ...). */
  placeholder: string
  /** The current moment as wall time in the same zone: days before it cannot be picked when `notBeforeNow` is on. */
  now: string
  notBeforeNow?: boolean
  /** An earlier limit, e.g. the start for an end time. */
  min?: string
  presets?: Preset[]
  'aria-label'?: string
}

/** A date and time picker: a calendar, hour and minute lists, quick choices and a clear button. */
export function DateTimePicker({ id, value, onChange, placeholder, now, notBeforeNow, min, presets, ...rest }: Props) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const wall = parseWall(value)
  const nowWall = parseWall(now)
  const floor = [notBeforeNow ? now : '', min ?? ''].filter(Boolean).sort().at(-1) ?? ''
  const floorWall = floor ? parseWall(floor) : null
  const locale = LOCALES[i18n.language as keyof typeof LOCALES] ?? uk

  function pickDay(day: Date | undefined) {
    if (!day) return
    const time = wall ? { hour: wall.hour, minute: wall.minute } : defaultTimeFor(day, nowWall)
    onChange(formatWall(dayToWall(day, time.hour, time.minute)))
  }

  function pickTime(hour: number, minute: number) {
    if (wall) onChange(formatWall({ ...wall, hour, minute }))
  }

  const tooEarly = Boolean(value && floor && value < floor)

  return (
    <div className="flex items-center gap-1">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            id={id}
            type="button"
            aria-label={rest['aria-label']}
            aria-invalid={tooEarly || undefined}
            className={cn(
              'flex h-10 min-w-0 flex-1 items-center gap-2 rounded-md border border-input bg-transparent px-3 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring',
              !wall && 'text-muted-foreground',
              tooEarly && 'border-destructive',
            )}
          >
            <CalendarClock className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <span className="truncate">{wall ? describeWall(wall, i18n.language) : placeholder}</span>
          </button>
        </PopoverTrigger>
        <PopoverContent onOpenAutoFocus={(e) => e.preventDefault()}>
          <div className="flex flex-col gap-3">
            <DayPicker
              mode="single"
              autoFocus
              locale={locale}
              weekStartsOn={1}
              selected={wall ? wallToDay(wall) : undefined}
              defaultMonth={wall ? wallToDay(wall) : (floorWall ? wallToDay(floorWall) : nowWall ? wallToDay(nowWall) : undefined)}
              onSelect={pickDay}
              disabled={floorWall ? { before: wallToDay(floorWall) } : undefined}
            />
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">{t('picker.time')}</span>
              <Select
                aria-label={t('picker.hour')}
                className="w-20"
                disabled={!wall}
                value={wall ? wall.hour : ''}
                onChange={(e) => wall && pickTime(Number(e.target.value), wall.minute)}
              >
                {HOURS.map((h) => (
                  <option key={h} value={h}>
                    {two(h)}
                  </option>
                ))}
              </Select>
              <span aria-hidden>:</span>
              <Select
                aria-label={t('picker.minute')}
                className="w-20"
                disabled={!wall}
                value={wall ? wall.minute : ''}
                onChange={(e) => wall && pickTime(wall.hour, Number(e.target.value))}
              >
                {MINUTES.map((m) => (
                  <option key={m} value={m}>
                    {two(m)}
                  </option>
                ))}
              </Select>
            </div>
            {!wall && <p className="-mt-1 text-xs text-muted-foreground">{t('picker.pickDayFirst')}</p>}
            {presets && presets.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {presets.map((p) => (
                  <Button key={p.label} type="button" variant="outline" size="sm" onClick={() => onChange(p.value)}>
                    {p.label}
                  </Button>
                ))}
              </div>
            )}
            <div className="flex justify-between gap-2 border-t pt-3">
              <Button type="button" variant="ghost" size="sm" disabled={!value} onClick={() => onChange('')}>
                {t('picker.clear')}
              </Button>
              <Button type="button" size="sm" onClick={() => setOpen(false)}>
                {t('picker.done')}
              </Button>
            </div>
          </div>
        </PopoverContent>
      </Popover>
      {value && (
        <Button type="button" variant="ghost" size="icon" aria-label={t('picker.clear')} title={t('picker.clear')} onClick={() => onChange('')}>
          <X />
        </Button>
      )}
    </div>
  )
}
