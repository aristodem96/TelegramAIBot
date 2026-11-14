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
  it('shows what Telegram has, and hides the number or forbids calls with one tick', async () => {
    const calls = mockApi({ 'POST /api/v1/accounts/privacy': () => json(200, { done: [1], skipped: [] }) })
    renderApp(<PrivacyCard account={detail({ phone_hidden: true, calls_blocked: false, privacy_checked_at: '2026-11-14T10:00:00Z' })} />)
    expect((screen.getByLabelText('Hide the phone number') as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText('Forbid calls') as HTMLInputElement).checked).toBe(false)
    await userEvent.click(screen.getByLabelText('Forbid calls'))
    expect(await screen.findByText(/Forbidding calls/)).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1], block_calls: true }) // only what was changed
    await userEvent.click(screen.getByLabelText('Hide the phone number')) // switched off: Telegram's defaults come back
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(await calls[1].json()).toEqual({ ids: [1], hide_phone: false })
  })

  it('says "not checked" for a state that was never read and can read it', async () => {
    const calls = mockApi({ 'POST /api/v1/accounts/privacy': () => json(200, { done: [1], skipped: [] }) })
    renderApp(<PrivacyCard account={detail()} />)
    expect(screen.getAllByText('not checked')).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: 'Check in Telegram' }))
    expect(await screen.findByText(/Checking the settings/)).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1] }) // no change asked: just a look
  })

  it('clears all photos only after a confirmation', async () => {
    const calls = mockApi({ 'POST /api/v1/accounts/photos/clear': () => json(200, { done: [1], skipped: [] }) })
    renderApp(<PrivacyCard account={detail()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Clear all photos' }))
    const dialog = await screen.findByRole('dialog')
    expect(calls).toHaveLength(0) // nothing before the confirmation
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete all photos' }))
    expect(await screen.findByText(/Deleting the photos/)).toBeTruthy()
    expect(await calls[0].json()).toEqual({ ids: [1] })
  })

  it('is switched off for an account that is not connected', () => {
    renderApp(<PrivacyCard account={detail({ status: 'dead' })} />)
    expect((screen.getByLabelText('Forbid calls') as HTMLInputElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Clear all photos' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText(/not connected/)).toBeTruthy()
  })
})
