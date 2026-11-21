import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { renderApp } from '@/test-utils'

import { emptyForm, toPayload, type FormState } from './state'
import { ScheduleStep } from './steps2'

let latest: FormState | null = null

function Harness({ start }: { start: Partial<FormState> }) {
  const [form, setForm] = useState<FormState>({ ...emptyForm('UTC'), scheduleType: 'interval', ...start })
  latest = form
  return <ScheduleStep form={form} set={(patch) => setForm({ ...form, ...patch })} />
}

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  await act(() => i18n.changeLanguage('uk'))
})

describe('schedule step: interval', () => {
  it('offers seconds and shows the 30 s floor as an explanation', () => {
    renderApp(<Harness start={{ intervalValue: '5', intervalUnit: 'minutes' }} />)
    const unit = screen.getByLabelText('Unit') as HTMLSelectElement
    expect([...unit.options].map((o) => o.value)).toEqual(['seconds', 'minutes', 'hours', 'days'])
    expect(screen.getByText(/At least 30 seconds/)).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says it clearly when the interval is shorter than 30 seconds', async () => {
    renderApp(<Harness start={{ intervalValue: '10', intervalUnit: 'seconds' }} />)
    expect((await screen.findByRole('alert')).textContent).toContain('minimum interval is 30 seconds')
    const input = screen.getByLabelText('Every') as HTMLInputElement
    expect(input.min).toBe('30')
    await userEvent.clear(input)
    await userEvent.type(input, '30')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('flags half a minute expressed in minutes as fine and 0.4 min as too short', async () => {
    renderApp(<Harness start={{ intervalValue: '0.5', intervalUnit: 'minutes' }} />)
    expect(screen.queryByRole('alert')).toBeNull()
    const input = screen.getByLabelText('Every')
    await userEvent.clear(input)
    await userEvent.type(input, '0.4')
    expect(await screen.findByRole('alert')).toBeTruthy()
  })
})

describe('schedule step: start and end', () => {
  it('explains what the start and the end mean', () => {
    renderApp(<Harness start={{}} />)
    expect(screen.getByText(/Empty — it starts right after/)).toBeTruthy()
    expect(screen.getByText(/the campaign stops completely: no new runs, and everything still queued is cancelled/)).toBeTruthy()
    expect(screen.getByText(/no end time: the campaign runs until you stop it/)).toBeTruthy()
  })

  it('counts the runs once both times are given', () => {
    renderApp(
      <Harness start={{ intervalValue: '30', intervalUnit: 'seconds', startsAt: '2026-12-01T10:00', endsAt: '2026-12-01T10:05' }} />,
    )
    expect(screen.getByText('About 11 runs fit in this period.')).toBeTruthy()
    expect(screen.queryByText(/no end time/)).toBeNull()
  })
})

describe('schedule step: date and time pickers', () => {
  const NOW = new Date('2026-11-07T10:20:00Z')

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: NOW })
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('a one-time campaign starts at once while the time is empty, and can be given a time and cleared again', async () => {
    renderApp(<Harness start={{ scheduleType: 'once' }} />)
    expect(screen.getByText('Right after “Start”')).toBeTruthy()
    await userEvent.click(screen.getByLabelText('When'))
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByRole('button', { name: /November 6th, 2026/ }) as HTMLButtonElement).disabled).toBe(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'In 1 hour' }))
    expect(screen.getByLabelText('When').textContent).toContain('11:20')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Clear' }))
    expect(screen.getByText('Right after “Start”')).toBeTruthy()
  })

  it('works in the campaign time zone, not the browser one', async () => {
    renderApp(<Harness start={{ scheduleType: 'once', timezone: 'Asia/Tokyo' }} />) // 19:20 on 7 Nov there
    await userEvent.click(screen.getByLabelText('When'))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'In 5 min' }))
    expect(screen.getByLabelText('When').textContent).toContain('19:25')
  })

  it('warns about a time in the past and about an end before the start', async () => {
    renderApp(<Harness start={{ scheduleType: 'once', runAt: '2026-11-07T09:00' }} />)
    expect(screen.getByText('This time has already passed.')).toBeTruthy()
  })

  it('offers an end relative to the start and warns when it comes before it', async () => {
    renderApp(<Harness start={{ startsAt: '2026-11-10T12:00', endsAt: '2026-11-09T12:00' }} />)
    expect(screen.getByText('The end is before the start.')).toBeTruthy()
    await userEvent.click(screen.getByLabelText('End'))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '+1 day' }))
    expect(screen.getByLabelText('End').textContent).toContain('Nov 11, 2026, 12:00') // a day after the start
    expect(screen.queryByText('The end is before the start.')).toBeNull()
  })

  it('an interval campaign without an end says it runs until stopped', () => {
    renderApp(<Harness start={{}} />)
    expect(screen.getByText('No end: runs until you stop it')).toBeTruthy()
    expect(screen.getAllByText('Right after “Start”').length).toBeGreaterThan(0)
  })
})

describe('time zone helpers with a name that is not finished', () => {
  it('fall back to UTC instead of throwing', async () => {
    const { utcToZoned, zonedToUtc } = await import('./state')
    expect(utcToZoned('2026-11-07T10:00:00Z', '')).toBe('2026-11-07T10:00')
    expect(utcToZoned('2026-11-07T10:00:00Z', 'Київ')).toBe('2026-11-07T10:00')
    expect(zonedToUtc('2026-11-07T10:00', 'Ki')).toBe('2026-11-07T10:00:00.000Z')
  })
})

describe('schedule step: non-stop', () => {
  it('fills a pace of 45–55 s and an hour per group, and sends them as pause and interval', async () => {
    renderApp(<Harness start={{ scheduleType: 'once' }} />)
    await userEvent.click(screen.getByLabelText(/Non-stop/))
    expect(screen.getByText('Each account writes once every')).toBeTruthy()
    const from = screen.getByLabelText('From, s') as HTMLInputElement
    const to = screen.getByLabelText('To, s') as HTMLInputElement
    expect([from.value, to.value]).toEqual(['45', '55'])
    expect((screen.getByLabelText(/To one group/) as HTMLInputElement).value).toBe('60')
    expect(screen.getByText(/with 30 an hour, once every 2 min/)).toBeTruthy()
    await userEvent.clear(from)
    await userEvent.type(from, '60')
    expect((await screen.findByRole('alert')).textContent).toContain('minimal pause is greater') // 60 > 55
    await userEvent.clear(from)
    await userEvent.type(from, '30')
    expect(screen.queryByRole('alert')).toBeNull()
    const body = toPayload(latest!)
    expect(body).toMatchObject({ schedule_type: 'continuous', interval_seconds: 3600, pause_min_seconds: 30, pause_max_seconds: 55 })
  })

  it('shows the pause of a one-time campaign in the schedule step too', () => {
    renderApp(<Harness start={{ scheduleType: 'once' }} />)
    expect(screen.getByText('Pause between sends of one account')).toBeTruthy()
    expect((screen.getByLabelText('From, s') as HTMLInputElement).placeholder).toBe('default')
  })
})

describe('round notice', () => {
  it('warns when a round does not fit into the daily limit', async () => {
    const { LoadNotice } = await import('./LoadNotice')
    const check = { repeating: true, required_seconds: 90000, current_seconds: 3600, sends_per_account: 250, pause_seconds: 45, wanted_seconds: 45, limit_per_hour: 80, limit_per_day: 200, account_id: 1, account_name: 'Bob' }
    renderApp(<LoadNotice check={check} continuous />)
    expect(screen.getByText(/That is more than the limit of 200 a day: a round takes more than a day/)).toBeTruthy()
    expect(screen.queryByText(/that is the account's limit/)).toBeNull() // 45 s is what was asked: the hourly limit does not slow it
  })
})
