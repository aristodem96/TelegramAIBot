import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import i18n from '@/i18n'
import { renderApp } from '@/test-utils'

import { DateTimePicker } from './DateTimePicker'

const NOW = '2026-11-07T10:20'

function Harness({ start = '', notBeforeNow = false, min }: { start?: string; notBeforeNow?: boolean; min?: string }) {
  const [value, setValue] = useState(start)
  return (
    <div>
      <DateTimePicker
        id="p"
        value={value}
        onChange={setValue}
        placeholder="Not set"
        now={NOW}
        notBeforeNow={notBeforeNow}
        min={min}
        presets={[{ label: 'Tomorrow', value: '2026-11-08T09:00' }]}
      />
      <output data-testid="value">{value}</output>
    </div>
  )
}

const value = () => screen.getByTestId('value').textContent
const open = () => userEvent.click(screen.getByRole('button', { name: /Not set|2026|Nov/ }))

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  await act(() => i18n.changeLanguage('uk'))
})

describe('date and time picker', () => {
  it('starts empty and says what empty means', () => {
    renderApp(<Harness />)
    expect(screen.getByText('Not set')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull() // nothing to clear yet
  })

  it('picks a day (with a sensible time), then the hour and the minute', async () => {
    renderApp(<Harness />)
    await open()
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: /November 12th, 2026/ }))
    expect(value()).toBe('2026-11-12T09:00') // a day other than today starts at 09:00
    await userEvent.selectOptions(screen.getByLabelText('Hours'), '18')
    await userEvent.selectOptions(screen.getByLabelText('Minutes'), '45')
    expect(value()).toBe('2026-11-12T18:45')
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /November 13th, 2026/ }))
    expect(value()).toBe('2026-11-13T18:45') // another day keeps the time
  })

  it('gives today the next full hour when 09:00 has already passed', async () => {
    renderApp(<Harness />)
    await open()
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: /November 7th, 2026/ }))
    expect(value()).toBe('2026-11-07T11:00')
  })

  it('offers quick choices and clears the value from the field and from the panel', async () => {
    renderApp(<Harness />)
    await open()
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Tomorrow' }))
    expect(value()).toBe('2026-11-08T09:00')
    expect(screen.getAllByText(/14\s?\S* 2026|Nov/).length).toBeGreaterThan(0)
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Clear' }))
    expect(value()).toBe('')

    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Tomorrow' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Clear' })) // the cross next to the field
    expect(value()).toBe('')
    expect(screen.getByText('Not set')).toBeTruthy()
  })

  it('does not let a past day be picked when the time must not be before now', async () => {
    renderApp(<Harness notBeforeNow />)
    await open()
    const dialog = await screen.findByRole('dialog')
    const yesterday = within(dialog).getByRole('button', { name: /November 6th, 2026/ }) as HTMLButtonElement
    expect(yesterday.disabled).toBe(true)
    expect((within(dialog).getByRole('button', { name: /November 7th, 2026/ }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('does not let a day before the start be picked for an end', async () => {
    renderApp(<Harness min="2026-11-15T09:00" />)
    await open()
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByRole('button', { name: /November 14th, 2026/ }) as HTMLButtonElement).disabled).toBe(true)
    expect((within(dialog).getByRole('button', { name: /November 15th, 2026/ }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('keeps the time inputs off until a day is chosen', async () => {
    renderApp(<Harness />)
    await open()
    await screen.findByRole('dialog')
    expect((screen.getByLabelText('Hours') as HTMLSelectElement).disabled).toBe(true)
    expect(screen.getByText('Pick a day first.')).toBeTruthy()
  })

  it('speaks the interface language', async () => {
    await act(() => i18n.changeLanguage('uk'))
    renderApp(<Harness start="2026-11-12T18:45" />)
    expect(screen.getByRole('button', { name: /2026/ }).textContent).toMatch(/18:45/)
    await userEvent.click(screen.getByRole('button', { name: /2026/ }))
    expect(await screen.findByText('Час')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Готово' })).toBeTruthy()
    expect(screen.getByText(/листопад/i)).toBeTruthy() // the calendar month in Ukrainian
  })
})
