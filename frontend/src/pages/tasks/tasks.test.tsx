import { act, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { ActiveTasks } from './ActiveTasks'

const task = (over: Record<string, unknown>) => ({
  kind: 'search',
  id: 1,
  title: 'crypto',
  state: 'running',
  stage: null,
  done: null,
  total: null,
  started_at: '2026-11-14T10:00:00Z',
  next_at: null,
  to: '/discovery',
  ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('active tasks', () => {
  it('lists what is running with its step, progress and the page to follow it', async () => {
    mockApi({
      'GET /api/v1/tasks/active': () =>
        json(200, [
          task({ kind: 'search', title: 'crypto', stage: 'measure', done: 12, total: 40 }),
          task({ kind: 'collection', id: 2, title: 'SEO', state: 'sharing', done: 1, total: 3 }),
          task({ kind: 'join', id: 3, title: '@one_group, @two_group', state: 'joining', done: 47, total: 53, to: '/joining' }),
          task({ kind: 'campaign', id: 4, title: 'Spring', state: 'active', next_at: '2026-11-15T09:00:00Z', to: '/campaigns/4' }),
        ]),
    })
    renderApp(<ActiveTasks />)
    expect(await screen.findByText('Active tasks')).toBeTruthy()
    const items = await screen.findAllByRole('listitem')
    expect(items).toHaveLength(4)
    expect(within(items[0]).getByText('Checking how alive the groups are')).toBeTruthy() // the step of the search
    expect(within(items[0]).getByText('12 of 40')).toBeTruthy()
    expect(within(items[1]).getByText('Other accounts are joining')).toBeTruthy()
    expect(within(items[2]).getByRole('progressbar').getAttribute('aria-valuenow')).toBe('89') // 47 of 53
    expect(within(items[2]).getByRole('link', { name: '@one_group, @two_group' }).getAttribute('href')).toBe('/joining')
    expect(within(items[3]).getByText(/next run/)).toBeTruthy()
    expect(within(items[3]).queryByRole('progressbar')).toBeNull() // a campaign has no counter
  })

  it('shows a running interaction group and a Premium purchase, and does not spin for what only waits', async () => {
    mockApi({
      'GET /api/v1/tasks/active': () =>
        json(200, [
          task({ kind: 'interaction', id: 5, title: 'Warm-up', state: 'active', next_at: '2026-11-15T09:00:00Z', to: '/interaction/5' }),
          task({ kind: 'premium', id: 6, title: 'Alice', state: 'verification', to: '/premium' }),
          task({ kind: 'premium', id: 7, title: 'Bob', state: 'paying', to: '/premium' }),
        ]),
    })
    renderApp(<ActiveTasks />)
    const items = await screen.findAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(within(items[0]).getByText('Interaction')).toBeTruthy()
    expect(within(items[0]).getByRole('link', { name: 'Warm-up' }).getAttribute('href')).toBe('/interaction/5')
    expect(within(items[1]).getByText('Confirm in the bank')).toBeTruthy() // waits for the user, no spinner
    expect(items[1].querySelector('.animate-spin')).toBeNull()
    expect(items[2].querySelector('.animate-spin')).not.toBeNull() // a payment in progress does spin
  })

  it('says so when nothing is running', async () => {
    mockApi({ 'GET /api/v1/tasks/active': () => json(200, []) })
    renderApp(<ActiveTasks />)
    expect(await screen.findByText('Nothing is running right now.')).toBeTruthy()
  })
})
