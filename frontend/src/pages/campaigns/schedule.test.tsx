import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import i18n from '@/i18n'
import { renderApp } from '@/test-utils'

import { emptyForm, type FormState } from './state'
import { ScheduleStep } from './steps2'

function Harness({ start }: { start: Partial<FormState> }) {
  const [form, setForm] = useState<FormState>({ ...emptyForm('UTC'), scheduleType: 'interval', ...start })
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
    expect(screen.getByText(/no new runs and the campaign becomes “Finished”/)).toBeTruthy()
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
