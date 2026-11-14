import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { CampaignPage } from './CampaignPage'
import { emptyForm, hasPeople, stepProblems, toPayload } from './state'

const stats = { sent: 0, failed: 0, pending: 0, skipped: 0 }
const campaign = {
  id: 3, name: 'Spring', status: 'draft', target_mode: 'groups', sender_mode: 'any', schedule_type: 'once',
  next_run_at: null, last_run_at: null, starts_at: null, ends_at: null, ai_mode: 'off', posts_count: 1,
  accounts_count: 1, targets_count: 0, pending_review: 0, stats, last_run: null, direct_enabled: true,
  recipients_total: 2, created_at: '2026-11-07T10:00:00Z', updated_at: '2026-11-07T10:00:00Z',
  allow_fallback: true, post_rotation: 'sequential', run_at: null, interval_seconds: null, cron: null, timezone: 'UTC',
  comment_post_offset: 1, skip_already_commented: true, pin: false, silent: false, delete_previous: false,
  pause_min_seconds: null, pause_max_seconds: null, idle_activity: false, activity_scope: 'both',
  activity_reaction_chance: 15, activity_chat_ids: null, ai_template_id: null, ai_buffer: 2,
  posts: [{ post_id: 11, title: 'First', text_preview: 'Hello', media_count: 0 }],
  accounts: [{ account_id: 1, name: 'Alice', status: 'active', is_premium: false }],
  targets: [], problems: [], ai: null,
}
const row = (id: number, raw: string, status: string, over: Record<string, unknown> = {}) => ({
  id, kind: 'username', raw, status, account_id: null, account_name: null, scheduled_at: null, sent_at: null,
  error_code: null, error_text: null, ...over,
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('private messages: the form state', () => {
  const base = { ...emptyForm('UTC'), name: 'x', posts: [{ id: 1, title: null, preview: '' }], accountIds: [1] }
  it('people replace the groups, but a campaign still needs somebody to write to', () => {
    expect(stepProblems(base).targets).toEqual(['NO_TARGETS'])
    expect(stepProblems({ ...base, directEnabled: true }).targets).toEqual(['NO_TARGETS'])
    expect(stepProblems({ ...base, directEnabled: true, recipientsText: '@someone' }).targets).toEqual([])
    expect(stepProblems({ ...base, directEnabled: true, recipientsTotal: 3 }).targets).toEqual([])
    expect(hasPeople({ directEnabled: false, recipientsText: '@a', recipientsTotal: 5 })).toBe(false)
  })
  it('private messages need the campaign’s own posts, not AI', () => {
    const ai = { ...base, directEnabled: true, contentMode: 'ai' as const, aiTemplateId: 4 }
    expect(stepProblems(ai).content).toEqual(['DIRECT_NEEDS_POSTS'])
    expect(stepProblems({ ...ai, directEnabled: false }).content).toEqual([])
    expect(toPayload({ ...base, directEnabled: true }).direct_enabled).toBe(true)
  })
})

describe('private messages: the campaign page', () => {
  function open(routes: Record<string, () => Response | Promise<Response>> = {}) {
    const calls = mockApi({
      'GET /api/v1/campaigns/3': () => json(200, campaign),
      'GET /api/v1/campaigns/3/recipients/counts': () => json(200, { pending: 1, queued: 0, sent: 0, failed: 1, skipped: 0 }),
      'GET /api/v1/campaigns/3/recipients': () =>
        json(200, {
          items: [row(1, '@alpha_one', 'pending'), row(2, '@beta_two', 'failed', { error_code: 'PRIVACY', error_text: 'x' })],
          total: 2, limit: 20, offset: 0,
        }),
      ...routes,
    })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    return calls
  }

  it('shows the counts, each person with the reason and adds more people', async () => {
    const calls = open({
      'POST /api/v1/campaigns/3/recipients': () =>
        json(201, { added: 1, duplicates: 1, rejected: [{ raw: '777', code: 'ID_NOT_SUPPORTED' }], total: 3 }),
    })
    expect(await screen.findByText('Private messages (2)')).toBeTruthy()
    expect(await screen.findByText('@alpha_one')).toBeTruthy()
    expect(screen.getByText('closed private messages')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Failed: 1' })).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Add people'), '@gamma_three{enter}777')
    await userEvent.click(screen.getByRole('button', { name: 'Add to the list' }))
    expect(await screen.findByText(/Added: 1, duplicates: 1, not recognised: 1/)).toBeTruthy()
    expect(screen.getByText(/777 \(numeric id is not supported\)/)).toBeTruthy()
    const post = calls.find((r) => r.method === 'POST' && r.url.endsWith('/recipients'))
    expect(await post?.json()).toEqual({ text: '@gamma_three\n777' })
  })

  it('clears the people nothing was sent to', async () => {
    const calls = open({ 'DELETE /api/v1/campaigns/3/recipients': () => json(200, { removed: 1, total: 1 }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove unsent' }))
    await waitFor(() => expect(calls.some((r) => r.method === 'DELETE')).toBe(true))
  })

  it('is not there for a campaign without private messages', async () => {
    mockApi({ 'GET /api/v1/campaigns/3': () => json(200, { ...campaign, direct_enabled: false, recipients_total: 0 }) })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    expect(await screen.findByText('Spring')).toBeTruthy()
    expect(screen.queryByText(/Private messages/)).toBeNull()
  })
})
