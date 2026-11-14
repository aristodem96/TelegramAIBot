import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, json, mockApi, renderApp } from '@/test-utils'

import { AccountsPage } from './AccountsPage'
import { BackupSessionCard } from './BackupSessionCard'
import type { AccountDetail } from './state'

const detail = (over: Record<string, unknown> = {}) =>
  ({ ...account(), api_id: null, proxy: null, device: null, lang_code: null, ...over }) as unknown as AccountDetail

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 200, offset: 0 })

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('backup session card', () => {
  it('offers to create one and sends the action', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'bc1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'bc1', state: 'running', result: null }]),
    })
    renderApp(<BackupSessionCard account={detail()} />)
    expect(screen.getByText('None')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Create a backup session' }))
    expect(await screen.findByRole('progressbar', { name: 'Creating the backup session…' })).toBeTruthy() // the wait is shown
    expect((screen.getByRole('button', { name: 'Create a backup session' }) as HTMLButtonElement).disabled).toBe(true)
    expect(await calls[0].json()).toEqual({ action: 'backup_create', ids: [1], log_out: false, replace: false })
  })

  it('shows a confirmed backup with check / replace / remove, and removing asks first', async () => {
    const calls = mockApi({ 'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [], jobs: [] }) })
    const a = detail({ has_backup_session: true, backup_confirmed: true, backup_created_at: '2026-11-14T10:00:00Z' })
    renderApp(<BackupSessionCard account={a} />)
    expect(screen.getByText('Ready')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Replace' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await calls[0].json()).toMatchObject({ action: 'backup_create', replace: true })
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    const dialog = await screen.findByRole('dialog')
    expect(calls).toHaveLength(1) // nothing before the confirmation
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(await calls[1].json()).toMatchObject({ action: 'backup_remove', replace: false })
  })

  it('explains an unconfirmed backup, a dead main session, a main session that is too young and a failure', () => {
    const view = (over: Record<string, unknown>) => renderApp(<BackupSessionCard account={detail(over)} />)
    let r = view({ has_backup_session: true })
    expect(screen.getByText('Ready, not confirmed')).toBeTruthy()
    expect(screen.getByText(/ends one that nobody confirms/)).toBeTruthy()
    r.unmount()
    r = view({ has_backup_session: true, status: 'dead' })
    expect(screen.getByText('The main session is gone')).toBeTruthy()
    expect(screen.getByText(/reconnect the account through the backup within a minute/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Replace' })).toBeNull() // nothing to do with a dead account
    r.unmount()
    r = view({ backup_error: 'MAIN_TOO_YOUNG' })
    expect(screen.getByText(/not a day old yet/)).toBeTruthy()
    r.unmount()
    view({ backup_error: 'AuthKeyUnregisteredError' })
    expect(screen.getByText(/Telegram ended the backup session/)).toBeTruthy()
  })
})

describe('a dead account', () => {
  it('can take its backup session by a button, not only at the next automatic look', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [], jobs: [{ id: 1, job_id: 'fo1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'fo1', state: 'running', result: null }]),
    })
    renderApp(<BackupSessionCard account={detail({ has_backup_session: true, status: 'dead' })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in with the backup session' }))
    expect(await screen.findByRole('progressbar', { name: 'Signing in with the backup session…' })).toBeTruthy()
    expect(await calls[0].json()).toEqual({ action: 'backup_failover', ids: [1], log_out: false, replace: false })
  })

  it('says there is nothing to switch to when the backup was lost too, and how to get the account back', () => {
    renderApp(<BackupSessionCard account={detail({ has_backup_session: false, status: 'dead', backup_error: 'AuthKeyUnregisteredError' })} />)
    expect(screen.getByText(/There is no backup session any more/)).toBeTruthy()
    expect(screen.getByRole('link', { name: /Connect the account again/ }).getAttribute('href')).toBe('/accounts')
    expect(screen.getByText(/Telegram ended the backup session/)).toBeTruthy() // the reason from the log
    expect(screen.queryByRole('button', { name: 'Sign in with the backup session' })).toBeNull()
  })
})

describe('accounts list', () => {
  it('marks accounts that have a backup and creates backups for the selected', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () =>
        page([account({ id: 1, has_backup_session: true, backup_confirmed: true }), account({ id: 2, first_name: 'Bob' })]),
      'POST /api/v1/accounts/actions': () =>
        json(200, { done: [2], skipped: [{ id: 1, code: 'BACKUP_EXISTS' }], jobs: [{ id: 2, job_id: 'bc2' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'bc2', state: 'done', result: 'created confirmed=True' }]),
    })
    renderApp(<AccountsPage />)
    await screen.findAllByText('Alice')
    expect(screen.getAllByLabelText('Backup session').length).toBeGreaterThan(0) // the mark of the first account
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByLabelText('Select all on the page'))
    await userEvent.click(screen.getByRole('button', { name: 'Create backup sessions' }))
    expect(await screen.findByText('Backup session created.')).toBeTruthy() // the result, said when it is over
    expect(screen.getByText(/#1: There is a backup session already/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ action: 'backup_create', ids: [1, 2], log_out: false, replace: false })
  })
})
