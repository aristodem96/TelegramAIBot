import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, renderApp } from '@/test-utils'

import { ProfileSummaryCard } from './ProfileSummaryCard'
import type { AccountDetail } from './state'

const detail = (over: Record<string, unknown> = {}) =>
  ({
    ...account(),
    last_name: null,
    bio: null,
    photo_count: null,
    profile_read_at: null,
    avatar: null,
    ...over,
  }) as unknown as AccountDetail

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  await act(() => i18n.changeLanguage('uk'))
})

describe('profile card', () => {
  it('shows the photo, the full name, @username, bio and the number of photos', () => {
    const profile = detail({
      first_name: 'Anna',
      last_name: 'Koval',
      username: 'anna',
      bio: 'I sell tea',
      photo_count: 3,
      avatar: 'data:image/jpeg;base64,AAAA',
      profile_read_at: '2026-11-16T09:00:00Z',
    })
    renderApp(<ProfileSummaryCard account={profile} working={false} refreshing={false} onRefresh={() => {}} />)
    expect((screen.getByRole('img', { name: 'Anna Koval' }) as HTMLImageElement).src).toContain('data:image/jpeg')
    expect(screen.getByText('Anna Koval')).toBeTruthy()
    expect(screen.getByText('@anna')).toBeTruthy()
    expect(screen.getByText('I sell tea')).toBeTruthy()
    expect(screen.getByText('3')).toBeTruthy()
  })

  it('says it has not been read yet, and the refresh button asks for it', async () => {
    const onRefresh = vi.fn()
    renderApp(<ProfileSummaryCard account={detail()} working={false} refreshing={false} onRefresh={onRefresh} />)
    expect(screen.getByText(/has not been read from Telegram yet/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Refresh profile' }))
    expect(onRefresh).toHaveBeenCalled()
  })

  it('tells an empty profile from an unread one', () => {
    renderApp(
      <ProfileSummaryCard
        account={detail({ photo_count: 0, profile_read_at: '2026-11-16T09:00:00Z' })}
        working={false}
        refreshing={false}
        onRefresh={() => {}}
      />,
    )
    expect(screen.getByText('Empty')).toBeTruthy() // no bio
    expect(screen.getAllByText('No photo').length).toBeGreaterThan(0)
    expect(screen.queryByText(/has not been read/)).toBeNull()
  })

  it('does not let a second refresh start while one runs', () => {
    renderApp(<ProfileSummaryCard account={detail()} working refreshing onRefresh={() => {}} />)
    expect((screen.getByRole('button', { name: 'Refresh profile' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
