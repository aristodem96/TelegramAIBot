import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, json, mockApi, renderApp } from '@/test-utils'

import { PrivacyCard } from './PrivacyCard'
import type { AccountDetail } from './state'

const detail = (over: Record<string, unknown> = {}) =>
  ({ ...account(), api_id: null, proxy: null, device: null, lang_code: null, phone_hidden: null, calls_blocked: null, privacy_checked_at: null, ...over }) as unknown as AccountDetail

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('photos and privacy of an account', () => {
  it('shows a change at once with a spinner on its row, then confirms it when Telegram has answered', async () => {
    let state = 'running'
    const calls = mockApi({
      'POST /api/v1/accounts/privacy': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'p1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'p1', state, result: 'phone_hidden=False calls_blocked=True' }]),
    })
    renderApp(<PrivacyCard account={detail({ phone_hidden: true, calls_blocked: false, privacy_checked_at: '2026-11-14T10:00:00Z' })} />)
    expect((screen.getByLabelText('Hide the phone number') as HTMLInputElement).checked).toBe(true)
    const calls_ = screen.getByLabelText('Forbid calls') as HTMLInputElement
    expect(calls_.checked).toBe(false)
    await userEvent.click(calls_)
    expect(calls_.checked).toBe(true) // shown at once, as asked: no dead tick
    expect(calls_.getAttribute('aria-busy')).toBe('true') // and the row says it is being applied
    expect(await screen.findByRole('progressbar', { name: 'Applying in Telegram…' })).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1], block_calls: true }) // only what was changed
    // The other box can be changed right away: it is shown at once and goes to Telegram after the first change.
    const phone = screen.getByLabelText('Hide the phone number') as HTMLInputElement
    expect(phone.disabled).toBe(false)
    await userEvent.click(phone)
    expect(phone.checked).toBe(false)
    expect(phone.getAttribute('aria-busy')).toBe('true')
    expect(calls.filter((c) => c.url.endsWith('/accounts/privacy'))).toHaveLength(1) // one change at a time
    state = 'done'
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith('/accounts/privacy'))).toHaveLength(2), { timeout: 4000 })
    const second = calls.filter((c) => c.url.endsWith('/accounts/privacy'))[1]
    expect(await second.json()).toEqual({ ids: [1], hide_phone: false })
    expect(await screen.findByText('Settings applied.', {}, { timeout: 4000 })).toBeTruthy() // confirmed by itself
  })

  it('takes a change back and says why when Telegram could not do it', async () => {
    mockApi({
      'POST /api/v1/accounts/privacy': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'p2' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'p2', state: 'failed', result: 'failed AuthKeyUnregisteredError' }]),
    })
    renderApp(<PrivacyCard account={detail({ phone_hidden: false, calls_blocked: false })} />)
    await userEvent.click(screen.getByLabelText('Hide the phone number'))
    expect(await screen.findByRole('alert', {}, { timeout: 4000 })).toBeTruthy()
    expect(screen.getByText(/Failed \(the account session is no longer valid\)/)).toBeTruthy()
    await waitFor(() => expect((screen.getByLabelText('Hide the phone number') as HTMLInputElement).checked).toBe(false)) // back as it was
  })

  it('says "not checked" for a state that was never read and can read it', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/privacy': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'p3' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'p3', state: 'done', result: null }]),
    })
    renderApp(<PrivacyCard account={detail()} />)
    expect(screen.getAllByText('not checked')).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: 'Check in Telegram' }))
    expect(await screen.findByText('Settings read from Telegram.', {}, { timeout: 4000 })).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1] }) // no change asked: just a look
  })

  it('clears all photos only after a confirmation, with the wait shown', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/photos/clear': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'ph1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'ph1', state: 'running', result: null }]),
    })
    renderApp(<PrivacyCard account={detail()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Clear all photos' }))
    const dialog = await screen.findByRole('dialog')
    expect(calls).toHaveLength(0) // nothing before the confirmation
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete all photos' }))
    expect(await screen.findByRole('progressbar', { name: 'Deleting the photos…' })).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1] })
  })

  it('is switched off for an account that is not connected', () => {
    renderApp(<PrivacyCard account={detail({ status: 'dead' })} />)
    expect((screen.getByLabelText('Forbid calls') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Clear all photos' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText(/not connected/)).toBeTruthy()
  })
})
