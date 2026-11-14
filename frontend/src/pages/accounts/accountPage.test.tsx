import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { account, json, mockApi, renderApp } from '@/test-utils'

import { AccountPage } from './AccountPage'

const detail = (over: Record<string, unknown> = {}) => ({ ...account(), api_id: null, proxy: null, device: null, lang_code: null, phone_hidden: null, calls_blocked: null, privacy_checked_at: null, ...over })

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

function open() {
  return renderApp(
    <Routes>
      <Route path="/accounts/:id" element={<AccountPage />} />
    </Routes>,
    '/accounts/1',
  )
}

describe('actions on the account page', () => {
  it('a click starts a visible wait: the button spins, the others wait, a bar says what is going on, then the result', async () => {
    let state = 'running'
    const calls = mockApi({
      'GET /api/v1/accounts/1': () => json(200, detail()),
      'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'sc9' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'sc9', state, result: 'free' }]),
    })
    open()
    const spam = (await screen.findByRole('button', { name: 'Check @SpamBot' })) as HTMLButtonElement
    await userEvent.click(spam)
    expect(await screen.findByRole('progressbar', { name: 'Checking with @SpamBot…' })).toBeTruthy()
    expect(spam.disabled).toBe(true) // no second click while it runs
    expect((screen.getByRole('button', { name: 'Sync chats' }) as HTMLButtonElement).disabled).toBe(true) // nothing else started on top of it
    expect(spam.querySelector('.animate-spin')).not.toBeNull() // the spinner replaces the icon of THIS button
    state = 'done'
    expect(await screen.findByText('@SpamBot check finished.', {}, { timeout: 4000 })).toBeTruthy() // said by itself
    await waitFor(() => expect((screen.getByRole('button', { name: 'Check @SpamBot' }) as HTMLButtonElement).disabled).toBe(false))
    expect(await calls.find((c) => c.method === 'POST')!.json()).toEqual({ action: 'spamcheck', ids: [1], log_out: false, replace: false })
  })

  it('says why when the job fails, in words', async () => {
    mockApi({
      'GET /api/v1/accounts/1': () => json(200, detail()),
      'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'sy1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'sy1', state: 'failed', result: 'failed AuthKeyUnregisteredError' }]),
    })
    open()
    await userEvent.click(await screen.findByRole('button', { name: 'Sync chats' }))
    expect(await screen.findByText(/the account session is no longer valid/, {}, { timeout: 4000 })).toBeTruthy()
    expect(screen.queryByText('Chats synced.')).toBeNull()
  })
})
