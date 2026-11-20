import { act, screen, within } from '@testing-library/react'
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
const inHours = (h: number) => new Date(Date.now() + h * 3600_000 + 60_000).toISOString()

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('backup session card (ADR-055: the service keeps it)', () => {
  it('has no buttons: the service makes and keeps the backup by itself', () => {
    renderApp(<BackupSessionCard account={detail({ has_backup_session: true, backup_confirmed: true })} />)
    expect(screen.getByText('Ready')).toBeTruthy()
    expect(screen.queryAllByRole('button')).toEqual([])
  })

  it('counts down to a backup that waits for the main session to be a day old, and says why', () => {
    renderApp(<BackupSessionCard account={detail({ backup_ready_at: inHours(14), backup_error: 'MAIN_TOO_YOUNG' })} />)
    expect(screen.getByText('Being made')).toBeTruthy()
    expect(screen.getByText(/made automatically in/).textContent).toMatch(/14 h \d+ min/)
    expect(screen.getByText(/main session is a day old/)).toBeTruthy()
  })

  it('does not talk about a day when an old session gets its backup within minutes', () => {
    renderApp(<BackupSessionCard account={detail({ backup_ready_at: new Date(Date.now() + 60_000).toISOString() })} />)
    expect(screen.getByText(/made automatically in a few minutes/)).toBeTruthy()
    expect(screen.queryByText(/a day old/)).toBeNull()
  })

  it('says the service moves a dead account to its backup, and what to do when both are gone', () => {
    const { unmount } = renderApp(<BackupSessionCard account={detail({ has_backup_session: true, status: 'dead' })} />)
    expect(screen.getByText(/moves the account to the backup by itself/)).toBeTruthy()
    unmount()
    renderApp(<BackupSessionCard account={detail({ has_backup_session: false, status: 'dead', backup_error: 'AuthKeyUnregisteredError' })} />)
    expect(screen.getByText(/There is no backup session any more/)).toBeTruthy()
    expect(screen.getByRole('link', { name: /Connect the account again/ }).getAttribute('href')).toBe('/accounts')
  })
})

describe('accounts list', () => {
  it('marks accounts that have a backup and offers no backup actions', async () => {
    mockApi({
      'GET /api/v1/accounts': () =>
        page([account({ id: 1, has_backup_session: true, backup_confirmed: true }), account({ id: 2, first_name: 'Bob' })]),
    })
    renderApp(<AccountsPage />)
    await screen.findAllByText(/(^|· )Alice$/)
    expect(screen.getAllByLabelText('Backup session').length).toBeGreaterThan(0)
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByLabelText('Select all on the page'))
    expect(screen.queryByRole('button', { name: 'Create backup sessions' })).toBeNull()
  })
})
