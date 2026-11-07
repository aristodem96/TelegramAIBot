import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import { AppShell } from '@/components/AppShell'
import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'
import { SettingsPage } from '@/pages/SettingsPage'

const user = (over: Record<string, unknown> = {}) => ({
  id: 1,
  email: 'anna@example.com',
  username: null,
  role: 'user',
  timezone: 'UTC',
  auto_leave_forbidden_chats: false,
  terms_accepted_at: null,
  last_login_at: '2026-11-07T09:00:00Z',
  created_at: '2026-10-01T09:00:00Z',
  ...over,
})

const session = (u: ReturnType<typeof user>) => ({
  'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: u }),
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('settings page', () => {
  it('shows who is logged in', async () => {
    mockApi(session(user({ role: 'admin' })))
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    expect(screen.getByText('anna@example.com')).toBeTruthy()
    expect(screen.getByText('Administrator')).toBeTruthy()
  })

  it('saves the time zone and keeps the user in sync', async () => {
    const u = user()
    const calls = mockApi({
      ...session(u),
      'PATCH /api/v1/me': () => json(200, { ...u, timezone: 'Europe/Kyiv' }),
    })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    const save = screen.getAllByRole('button', { name: 'Save' })[0] as HTMLButtonElement
    expect(save.disabled).toBe(true) // nothing changed
    const input = screen.getByLabelText('Time zone')
    await userEvent.clear(input)
    await userEvent.type(input, 'Mars/Base')
    expect(screen.getByText(/Unknown time zone/)).toBeTruthy()
    expect(save.disabled).toBe(true)
    await userEvent.clear(input)
    await userEvent.type(input, 'Europe/Kyiv')
    expect(save.disabled).toBe(false)
    await userEvent.click(save)
    await waitFor(() => expect(authStore.getSnapshot().user?.timezone).toBe('Europe/Kyiv'))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toEqual({ timezone: 'Europe/Kyiv' })
    expect(await screen.findByText('Saved.')).toBeTruthy()
  })

  it('shows the reason when the server refuses the time zone', async () => {
    mockApi({ ...session(user()), 'PATCH /api/v1/me': () => failure(422, 'INVALID_TIMEZONE', { timezone: 'Europe/Kyiv' }) })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    const input = screen.getByLabelText('Time zone')
    await userEvent.clear(input)
    await userEvent.type(input, 'Europe/Kyiv')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[0])
    expect(await screen.findByText(/Unknown time zone: Europe\/Kyiv/)).toBeTruthy()
  })

  it('switches the language of the interface', async () => {
    mockApi(session(user()))
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    await userEvent.selectOptions(screen.getByLabelText('Language'), 'ru')
    expect(await screen.findByRole('heading', { name: 'Настройки' })).toBeTruthy()
  })

  it('turns the auto-leave setting on', async () => {
    const u = user()
    const calls = mockApi({ ...session(u), 'PATCH /api/v1/me': () => json(200, { ...u, auto_leave_forbidden_chats: true }) })
    await bootstrapAuth()
    renderApp(<SettingsPage />)
    await userEvent.click(screen.getByLabelText(/Automatically leave groups/))
    await waitFor(() => expect(authStore.getSnapshot().user?.auto_leave_forbidden_chats).toBe(true))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toEqual({ auto_leave_forbidden_chats: true })
  })
})

describe('navigation', () => {
  it('shows the admin entry (still "soon") only to admins and owners', async () => {
    mockApi(session(user({ role: 'owner' })))
    await bootstrapAuth()
    const { unmount } = renderApp(<AppShell />)
    const nav = screen.getAllByRole('navigation')[0]
    expect(within(nav).getByText('Admin')).toBeTruthy()
    expect(within(nav).getByRole('link', { name: 'Account profiles' })).toBeTruthy() // ready: a link, not "soon"

    expect(within(nav).getByRole('link', { name: 'Account interaction' })).toBeTruthy()
    unmount()

    authStore.reset()
    mockApi(session(user()))
    await bootstrapAuth()
    renderApp(<AppShell />)
    expect(within(screen.getAllByRole('navigation')[0]).queryByText('Admin')).toBeNull()
  })
})
