import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { CampaignFormPage } from './CampaignForm'
import { CampaignPage } from './CampaignPage'
import { CampaignsPage } from './CampaignsPage'
import { describeSchedule, formatDuration } from './labels'
import {
  emptyForm,
  firstBadStep,
  fromCampaign,
  estimateRuns,
  intervalSeconds,
  splitInterval,
  toScheduleCheck,
  stepProblems,
  toPayload,
  utcToZoned,
  zonedToUtc,
  type FormState,
} from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 20, offset: 0 })

const stats = { sent: 0, failed: 0, pending: 0, skipped: 0 }

const campaign = (over: Record<string, unknown> = {}) => ({
  id: 3,
  name: 'Spring',
  status: 'draft',
  target_mode: 'groups',
  sender_mode: 'any',
  schedule_type: 'interval',
  next_run_at: null,
  last_run_at: null,
  starts_at: null,
  ends_at: null,
  ai_mode: 'off',
  posts_count: 2,
  accounts_count: 2,
  targets_count: 3,
  pending_review: 0,
  stats,
  last_run: null,
  direct_enabled: false,
  recipients_total: 0,
  created_at: '2026-11-07T10:00:00Z',
  updated_at: '2026-11-07T10:00:00Z',
  ...over,
})

const detail = (over: Record<string, unknown> = {}) => ({
  ...campaign(),
  allow_fallback: true,
  post_rotation: 'sequential',
  run_at: null,
  interval_seconds: 7200,
  cron: null,
  timezone: 'Europe/Kyiv',
  comment_post_offset: 1,
  skip_already_commented: true,
  pin: false,
  silent: false,
  delete_previous: false,
  pause_min_seconds: null,
  pause_max_seconds: null,
  idle_activity: false,
  activity_scope: 'both',
  activity_reaction_chance: 15,
  activity_chat_ids: null,
  ai_template_id: null,
  ai_buffer: 2,
  posts: [{ post_id: 11, title: 'First', text_preview: 'Hello', media_count: 0 }],
  accounts: [{ account_id: 1, name: 'Alice', status: 'active', is_premium: false }],
  targets: [{ chat_id: 21, title: 'Alpha chat', username: null, type: 'supergroup', has_comments: false, enabled: true, account_id: null, comment_post_offset: null }],
  problems: [],
  ai: null,
  ...over,
})

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('time zones and intervals', () => {
  it('reads wall time in a zone as a UTC instant, with and without daylight saving', () => {
    expect(zonedToUtc('2026-12-01T10:00', 'UTC')).toBe('2026-12-01T10:00:00.000Z')
    expect(zonedToUtc('2026-12-01T10:00', 'Europe/Kyiv')).toBe('2026-12-01T08:00:00.000Z') // UTC+2 in winter
    expect(zonedToUtc('2026-07-01T10:00', 'Europe/Kyiv')).toBe('2026-07-01T07:00:00.000Z') // UTC+3 in summer
    expect(zonedToUtc('2026-12-01T10:00', 'America/New_York')).toBe('2026-12-01T15:00:00.000Z')
    expect(zonedToUtc('not a time', 'UTC')).toBeNull()
  })
  it('shows a UTC instant as wall time in the zone, and round-trips', () => {
    expect(utcToZoned('2026-12-01T08:00:00Z', 'Europe/Kyiv')).toBe('2026-12-01T10:00')
    expect(utcToZoned(null, 'UTC')).toBe('')
    for (const tz of ['UTC', 'Europe/Kyiv', 'Asia/Tokyo', 'America/Los_Angeles']) {
      expect(zonedToUtc(utcToZoned('2026-03-15T12:30:00Z', tz), tz)).toBe('2026-03-15T12:30:00.000Z')
    }
  })
  it('converts an interval to seconds and back to the biggest whole unit', () => {
    expect(intervalSeconds('2', 'hours')).toBe(7200)
    expect(intervalSeconds('1', 'days')).toBe(86400)
    expect(intervalSeconds('45', 'seconds')).toBe(45)
    expect(intervalSeconds('0.5', 'minutes')).toBe(30)
    expect(intervalSeconds('0', 'minutes')).toBeNull()
    expect(intervalSeconds('', 'minutes')).toBeNull()
    expect(intervalSeconds('-3', 'seconds')).toBeNull()
    expect(splitInterval(172800)).toEqual({ value: '2', unit: 'days' })
    expect(splitInterval(10800)).toEqual({ value: '3', unit: 'hours' })
    expect(splitInterval(2700)).toEqual({ value: '45', unit: 'minutes' })
    expect(splitInterval(30)).toEqual({ value: '30', unit: 'seconds' })
    expect(splitInterval(90)).toEqual({ value: '90', unit: 'seconds' })
  })
  it('counts how many runs fit between the start and the end', () => {
    const base = { scheduleType: 'interval', intervalValue: '30', intervalUnit: 'seconds', startsAt: '2026-12-01T10:00', endsAt: '2026-12-01T10:05', timezone: 'UTC' } as const
    expect(estimateRuns(base)).toBe(11) // 10:00:00, 10:00:30 ... 10:05:00
    expect(estimateRuns({ ...base, intervalValue: '1', intervalUnit: 'hours' })).toBe(1)
    expect(estimateRuns({ ...base, endsAt: '' })).toBeNull()
    expect(estimateRuns({ ...base, endsAt: '2026-11-30T10:00' })).toBeNull()
    expect(estimateRuns({ ...base, intervalValue: '10' })).toBeNull() // below the floor
    expect(estimateRuns({ ...base, scheduleType: 'cron' })).toBeNull()
  })
})

describe('form <-> API', () => {
  const filled = (over: Partial<FormState> = {}): FormState => ({
    ...emptyForm('Europe/Kyiv'),
    name: ' Spring ',
    posts: [{ id: 11, title: 'First', preview: 'Hello' }],
    accountIds: [1],
    targets: [
      { chatId: 21, title: 'Alpha', type: 'supergroup', hasComments: false, enabled: true, accountId: 1, offset: '' },
      { chatId: 22, title: 'News', type: 'channel', hasComments: true, enabled: false, accountId: 1, offset: '2' },
    ],
    ...over,
  })

  it('builds the whole body: schedule fields only for their type, times as UTC', () => {
    const once = toPayload(filled({ scheduleType: 'once', runAt: '2026-12-01T10:00', intervalValue: '5', cron: 'x', startsAt: '2026-11-01T00:00' }))
    expect(once).toMatchObject({ name: 'Spring', run_at: '2026-12-01T08:00:00.000Z', interval_seconds: null, cron: null, starts_at: null, ends_at: null, timezone: 'Europe/Kyiv' })
    const interval = toPayload(filled({ scheduleType: 'interval', intervalValue: '3', intervalUnit: 'hours', startsAt: '2026-12-01T10:00' }))
    expect(interval).toMatchObject({ run_at: null, interval_seconds: 10800, cron: null, starts_at: '2026-12-01T08:00:00.000Z' })
    const cron = toPayload(filled({ scheduleType: 'cron', cron: ' 0 9 * * 1-5 ' }))
    expect(cron).toMatchObject({ cron: '0 9 * * 1-5', interval_seconds: null })
    expect(toPayload(filled({ scheduleType: 'once', runAt: '' })).run_at).toBeNull() // start at once
  })

  it('sends the auto-reply template, none by default (ADR-038)', () => {
    expect(toPayload(filled()).auto_reply_template_id).toBeNull()
    expect(toPayload(filled({ autoReplyId: 7 })).auto_reply_template_id).toBe(7)
  })

  it('sends a fixed sender and a channel offset only where they apply', () => {
    const fixed = toPayload(filled({ senderMode: 'fixed' }))
    expect(fixed.targets).toEqual([
      { chat_id: 21, enabled: true, account_id: 1, comment_post_offset: null, comment_post_offset_to: null },
      { chat_id: 22, enabled: false, account_id: 1, comment_post_offset: 2, comment_post_offset_to: null },
    ])
    // A channel's own range "from 2 to 4"; a range that is backwards or longer than 10 posts stops the step.
    const ranged = filled({ targets: filled({}).targets.map((t) => (t.chatId === 22 ? { ...t, enabled: true, offsetTo: '4' } : t)) })
    expect(toPayload(ranged).targets?.[1]).toMatchObject({ comment_post_offset: 2, comment_post_offset_to: 4 })
    expect(stepProblems(filled({ commentPostOffset: '3', commentPostOffsetTo: '1' })).options).toEqual(['COMMENT_RANGE'])
    expect(stepProblems(filled({ commentPostOffset: '1', commentPostOffsetTo: '11' })).options).toEqual(['COMMENT_RANGE'])
    expect(stepProblems(filled({ commentPostOffset: '1', commentPostOffsetTo: '3' })).options).toEqual([])
    expect(toPayload(filled({ senderMode: 'any' })).targets?.map((t) => t.account_id)).toEqual([null, null])
  })

  it('posts mode or AI mode, never both', () => {
    expect(toPayload(filled({ contentMode: 'posts', aiTemplateId: 4 }))).toMatchObject({ post_ids: [11], ai_mode: 'off', ai_template_id: null })
    expect(toPayload(filled({ contentMode: 'ai', aiTemplateId: 4, aiMode: 'auto', aiBuffer: '3' }))).toMatchObject({ post_ids: [], ai_mode: 'auto', ai_template_id: 4, ai_buffer: 3 })
  })

  it('restricts idle activity to the campaign chats on request', () => {
    expect(toPayload(filled({ idleActivity: true, activityScope: 'selected' })).activity_chat_ids).toEqual([21])
    expect(toPayload(filled({ idleActivity: true, activityScope: 'both' })).activity_chat_ids).toBeNull()
  })

  it('fills the form from a saved campaign (times back in its zone)', () => {
    const form = fromCampaign(detail({ run_at: '2026-12-01T08:00:00Z', schedule_type: 'once', ai_mode: 'approval', ai_template_id: 4, interval_seconds: 10800 }) as never)
    expect(fromCampaign(detail({ schedule_type: 'interval', interval_seconds: 600 }) as never)).toMatchObject({ scheduleType: 'continuous', intervalValue: '10', intervalUnit: 'minutes' }) // legacy
    expect(form).toMatchObject({ name: 'Spring', runAt: '2026-12-01T10:00', contentMode: 'ai', aiMode: 'approval', aiTemplateId: 4, intervalValue: '3', intervalUnit: 'hours', timezone: 'Europe/Kyiv' })
    expect(form.posts).toEqual([{ id: 11, title: 'First', preview: 'Hello' }])
  })

  it('says what is missing in which step', () => {
    const p = stepProblems(emptyForm('UTC'))
    expect(p.basics).toEqual(['NAME'])
    expect(p.content).toEqual(['NO_POSTS'])
    expect(p.accounts).toEqual(['NO_ACCOUNTS'])
    expect(p.targets).toEqual(['NO_TARGETS'])
    expect(firstBadStep(p)).toBe('basics')
    expect(firstBadStep(stepProblems(filled()))).toBeNull()
    expect(stepProblems(filled({ contentMode: 'ai' })).content).toEqual(['AI_TEMPLATE'])
    expect(stepProblems(filled({ senderMode: 'fixed', targets: [{ chatId: 1, title: 'x', type: 'supergroup', hasComments: false, enabled: true, accountId: null, offset: '' }] })).targets).toEqual(['FIXED_WITHOUT_ACCOUNT'])
    expect(stepProblems(filled({ scheduleType: 'interval', intervalValue: '0' })).schedule).toEqual(['INTERVAL'])
    expect(stepProblems(filled({ scheduleType: 'interval', intervalValue: '29', intervalUnit: 'seconds' })).schedule).toEqual(['INTERVAL_TOO_SHORT'])
    expect(stepProblems(filled({ scheduleType: 'interval', intervalValue: '0.4', intervalUnit: 'minutes' })).schedule).toEqual(['INTERVAL_TOO_SHORT'])
    expect(stepProblems(filled({ scheduleType: 'interval', intervalValue: '30', intervalUnit: 'seconds' })).schedule).toEqual([])
    expect(stepProblems(filled({ startsAt: '2026-12-02T00:00', endsAt: '2026-12-01T00:00' })).schedule).toEqual(['END_BEFORE_START'])
    expect(stepProblems(filled({ pauseMin: '60', pauseMax: '30' })).schedule).toEqual(['PAUSE_RANGE']) // the pace is in the schedule step
  })

  it('asks the server about the schedule only when there is something to check', () => {
    const base = filled({ scheduleType: 'interval', intervalValue: '1', intervalUnit: 'minutes' })
    expect(toScheduleCheck(base)).toMatchObject({ schedule_type: 'interval', interval_seconds: 60, account_ids: [1], timezone: 'Europe/Kyiv' })
    expect(toScheduleCheck(filled({ scheduleType: 'once' }))).toBeNull()
    expect(toScheduleCheck({ ...base, intervalValue: '10', intervalUnit: 'seconds' })).toBeNull() // below the floor: the form says so itself
    expect(toScheduleCheck({ ...base, accountIds: [] })).toBeNull()
    expect(toScheduleCheck({ ...base, targets: base.targets.map((t) => ({ ...t, enabled: false })) })).toBeNull()
    expect(toScheduleCheck(filled({ scheduleType: 'cron', cron: ' ' }))).toBeNull()
    expect(toScheduleCheck(filled({ scheduleType: 'cron', cron: '* * * * *' }))).toMatchObject({ cron: '* * * * *', interval_seconds: null })
    expect(toScheduleCheck({ ...base, senderMode: 'fixed' })?.targets?.[0]?.account_id).toBe(1)
    expect(toScheduleCheck(base)?.targets?.[0]?.account_id).toBeNull() // only the fixed mode has a sender per target
  })
  it('writes seconds as hours, minutes and seconds', () => {
    const t = i18n.t.bind(i18n)
    expect(formatDuration(t, 45)).toBe('45 s')
    expect(formatDuration(t, 150)).toBe('2 min 30 s')
    expect(formatDuration(t, 3600)).toBe('1 h')
    expect(formatDuration(t, 3725)).toBe('1 h 2 min 5 s')
  })

  it('describes a schedule in words', () => {
    const t = i18n.t.bind(i18n)
    expect(describeSchedule({ schedule_type: 'interval', interval_seconds: 7200 }, t)).toBe('Every 2 h')
    expect(describeSchedule({ schedule_type: 'interval', interval_seconds: 45 }, t)).toBe('Every 45 s')
    expect(describeSchedule({ schedule_type: 'cron', cron: '0 9 * * *', timezone: 'Europe/Kyiv' }, t)).toBe('On schedule 0 9 * * * (Europe/Kyiv)')
    expect(describeSchedule({ schedule_type: 'once', run_at: null }, t)).toBe('Once, right after the start')
    expect(describeSchedule({ schedule_type: 'continuous', interval_seconds: 3600, pause_min_seconds: 45 }, t)).toBe(
      'Non-stop: each account once every 45 s, to one group at most once every 1 h',
    )
  })
})

describe('campaign list', () => {
  it('shows status, counters, skipped targets and posts to approve, and starts a draft', async () => {
    const calls = mockApi({
      'GET /api/v1/campaigns': () =>
        page([
          campaign({ pending_review: 2, ai_mode: 'approval', last_run: { at: '2026-11-07T10:00:00Z', created: 1, skipped: [], skipped_total: 3 }, stats: { sent: 5, failed: 1, pending: 0, skipped: 0 } }),
          campaign({ id: 4, name: 'Active one', status: 'active', next_run_at: '2026-11-08T10:00:00Z' }),
        ]),
      'POST /api/v1/campaigns/3/start': () => json(200, { campaign: detail({ status: 'active' }), skipped_sends: 0 }),
    })
    renderApp(<CampaignsPage />)
    expect((await screen.findAllByText('Spring')).length).toBeGreaterThan(0)
    // each status is also an option of the filter, so look for the badge (a <span>)
    expect(screen.getAllByText('Draft').some((e) => e.tagName === 'SPAN')).toBe(true)
    expect(screen.getAllByText('Running').some((e) => e.tagName === 'SPAN')).toBe(true)
    expect(screen.getByText('Targets skipped: 3')).toBeTruthy()
    expect(screen.getByText('Posts to review: 2')).toBeTruthy()
    expect(screen.getByText('sent: 5')).toBeTruthy()
    expect(screen.getByText('failed: 1')).toBeTruthy()
    expect(screen.getByText(/Posts waiting for approval: 2\./)).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('Campaign started.')).toBeTruthy()
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/campaigns/3/start'))).toBe(true)
  })

  it('stopping asks first', async () => {
    const calls = mockApi({
      'GET /api/v1/campaigns': () => page([campaign({ status: 'active' })]),
      'POST /api/v1/campaigns/3/stop': () => json(200, { campaign: detail({ status: 'finished' }), skipped_sends: 4 }),
    })
    renderApp(<CampaignsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Stop' }))
    expect(await screen.findByText('Paused; queued sends skipped: 4')).toBeTruthy()
  })

  it('says why a campaign could not start', async () => {
    mockApi({
      'GET /api/v1/campaigns': () => page([campaign()]),
      'POST /api/v1/campaigns/3/start': () => failure(422, 'CAMPAIGN_NOT_READY', { problems: ['NO_POSTS'] }),
    })
    renderApp(<CampaignsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Start' }))
    expect((await screen.findByRole('alert')).textContent).toContain('The campaign cannot start')
  })

  it('filters and explains an empty list', async () => {
    const calls = mockApi({ 'GET /api/v1/campaigns': () => page([]) })
    renderApp(<CampaignsPage />)
    expect(await screen.findByText('No campaigns yet')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'paused')
    await userEvent.type(screen.getByLabelText('Search by name'), 'spr')
    await waitFor(() => {
      const last = new URL(calls[calls.length - 1].url).searchParams
      expect(last.get('status')).toBe('paused')
      expect(last.get('q')).toBe('spr')
    })
  })
})

describe('campaign page', () => {
  const ai = { template_name: 'Cafe', ready: 1, pending: 2 }
  const aiPost = (id: number, text: string) => ({
    id, title: 'AI: Cafe', html: text, text, entities: [], length: text.length, has_premium_content: false,
    review_status: 'pending', source: 'ai', used_at: null, created_at: '2026-11-07T10:00:00Z',
  })

  it('shows why targets were skipped in the last run, with the chats', async () => {
    mockApi({
      'GET /api/v1/campaigns/3': () =>
        json(
          200,
          detail({
            status: 'active',
            last_run: {
              at: '2026-11-07T10:00:00Z',
              created: 1,
              skipped_total: 2,
              skipped: [
                { chat_id: 21, chat_title: 'Alpha chat', reason: 'NO_AVAILABLE_ACCOUNT' },
                { chat_id: 22, chat_title: 'Beta chat', reason: 'NO_AVAILABLE_ACCOUNT' },
              ],
            },
          }),
        ),
    })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    expect((await screen.findAllByText('Last run')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('No free account').length).toBeGreaterThan(0)
    expect(screen.getByText(/None of the campaign's accounts can write/)).toBeTruthy()
    expect(screen.getByText('Alpha chat, Beta chat')).toBeTruthy()
  })

  it('lists posts to approve and approves or rejects them', async () => {
    let decided = false
    const calls = mockApi({
      'GET /api/v1/campaigns/3': () => json(200, detail({ ai_mode: 'approval', ai_template_id: 4, ai, posts: [] })),
      'GET /api/v1/campaigns/3/ai-posts': () => page(decided ? [] : [aiPost(31, 'First AI text'), aiPost(32, 'Second AI text')]),
      'POST /api/v1/campaigns/3/ai-posts/review': () => {
        decided = true
        return json(200, { changed: 1 })
      },
    })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    expect(await screen.findByText('First AI text')).toBeTruthy()
    expect(screen.getByText('Template: Cafe · ready: 1 · waiting for approval: 2')).toBeTruthy()
    await userEvent.click(screen.getAllByRole('button', { name: 'Approve' })[0])
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review'))).toBe(true))
    const review = calls.find((c) => c.url.endsWith('/review'))!
    expect(await review.json()).toEqual({ post_ids: [31], action: 'approve' })
    expect(await screen.findByText('No posts are waiting for approval.')).toBeTruthy()
  })

  it('generates posts now and approves all', async () => {
    const calls = mockApi({
      'GET /api/v1/campaigns/3': () => json(200, detail({ ai_mode: 'approval', ai_template_id: 4, ai, posts: [] })),
      'GET /api/v1/campaigns/3/ai-posts': () => page([aiPost(31, 'One'), aiPost(32, 'Two')]),
      'POST /api/v1/campaigns/3/ai-posts/generate': () => json(201, { created: 2, ready: 1, pending: 4 }),
      'POST /api/v1/campaigns/3/ai-posts/review': () => json(200, { changed: 2 }),
    })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    await screen.findByText('One')
    await userEvent.click(screen.getByRole('button', { name: 'Generate now' }))
    expect(await screen.findByText('New posts: 2')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Approve all' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review'))).toBe(true))
    expect(await calls.find((c) => c.url.endsWith('/review'))!.json()).toEqual({ post_ids: [31, 32], action: 'approve' })
  })

  it('does not delete a running campaign, and deleting asks first', async () => {
    const calls = mockApi({
      'GET /api/v1/campaigns/3': () => json(200, detail()),
      'DELETE /api/v1/campaigns/3': () => new Response(null, { status: 204 }),
    })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
        <Route path="/campaigns" element={<div>campaign list</div>} />
      </Routes>,
      '/campaigns/3',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText('campaign list')).toBeTruthy()
  })

  it('tells a draft what it still needs', async () => {
    mockApi({ 'GET /api/v1/campaigns/3': () => json(200, detail({ problems: ['NO_POSTS', 'NO_TARGETS'] })) })
    renderApp(
      <Routes>
        <Route path="/campaigns/:id" element={<CampaignPage />} />
      </Routes>,
      '/campaigns/3',
    )
    expect(await screen.findByText(/To start it needs: posts; targets/)).toBeTruthy()
  })
})

describe('campaign wizard', () => {
  const option = (id: number, title: string, over: Record<string, unknown> = {}) => ({
    chat_id: id, title, username: null, type: 'supergroup', members_count: 100, has_comments: false, accounts: 1, usable_accounts: 1, ...over,
  })
  const wizardApi = (extra: Parameters<typeof mockApi>[0] = {}) => ({
    'GET /api/v1/accounts': () => page([account({ id: 1, first_name: 'Alice' })]),
    'GET /api/v1/posts': () => page([{ id: 11, title: 'First', text_preview: 'Hello', text_length: 5, media: [], has_premium_content: false, premium_fallback: false, source: 'editor', is_blocked: false, created_at: '2026-11-07T10:00:00Z', updated_at: '2026-11-07T10:00:00Z' }]),
    'GET /api/v1/ai/templates': () => json(200, []),
    'GET /api/v1/chats/folders': () => json(200, []),
    'GET /api/v1/campaigns/chat-options': () => page([option(21, 'Alpha chat'), option(22, 'Beta chat')]),
    'GET /api/v1/campaigns/chat-options/all': () => json(200, [option(21, 'Alpha chat'), option(22, 'Beta chat')]),
    'POST /api/v1/campaigns/schedule-check': () =>
      json(200, { repeating: true, required_seconds: 10, current_seconds: 7200, sends_per_account: 2, pause_seconds: 5, wanted_seconds: 5, limit_per_hour: 0, limit_per_day: 0, account_id: 1, account_name: 'Alice' }),
    ...extra,
  })
  const renderWizard = (path = '/campaigns/new') =>
    renderApp(
      <Routes>
        <Route path="/campaigns/new" element={<CampaignFormPage />} />
        <Route path="/campaigns/:id/edit" element={<CampaignFormPage />} />
        <Route path="/campaigns/:id" element={<div>campaign opened</div>} />
      </Routes>,
      path,
    )

  it('walks the steps, creates the campaign and starts it', async () => {
    const calls = mockApi(
      wizardApi({
        'POST /api/v1/campaigns': () => json(201, detail({ id: 9 })),
        'POST /api/v1/campaigns/9/start': () => json(200, { campaign: detail({ id: 9, status: 'active' }), skipped_sends: 0 }),
      }),
    )
    renderWizard()
    expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(false)
    await userEvent.type(screen.getByLabelText('Name'), 'Spring')
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    // content: one post
    await userEvent.click(await screen.findByRole('button', { name: 'Add post: First' }))
    expect(screen.getByText('In the campaign: 1')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    // accounts
    await userEvent.click(await screen.findByLabelText(/Alice/))
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    // targets: all matching chats at once
    await userEvent.click(await screen.findByRole('button', { name: 'Add all (2)' }))
    expect(await screen.findByText('Campaign targets: 2')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    // schedule: non-stop, a group at most every 2 hours
    await userEvent.click(screen.getByLabelText(/Non-stop/))
    await userEvent.clear(screen.getByLabelText(/To one group/, { selector: 'input' }))
    await userEvent.type(screen.getByLabelText(/To one group/, { selector: 'input' }), '2')
    await userEvent.selectOptions(screen.getByLabelText('Unit'), 'hours')
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    // options, then review
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Targets on: 2 (off: 0)')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Save and start' }))
    expect(await screen.findByText('campaign opened')).toBeTruthy()

    const create = calls.find((c) => c.method === 'POST' && new URL(c.url).pathname === '/api/v1/campaigns')!
    const body = await create.json()
    expect(body).toMatchObject({
      name: 'Spring',
      post_ids: [11],
      account_ids: [1],
      schedule_type: 'continuous',
      interval_seconds: 7200,
      pause_min_seconds: 45,
      pause_max_seconds: 55,
      ai_mode: 'off',
      sender_mode: 'all', // non-stop starts with every account writing to all its groups
      target_mode: 'groups',
    })
    expect(body.targets.map((t: { chat_id: number }) => t.chat_id)).toEqual([21, 22])
    expect(calls.some((c) => c.url.endsWith('/campaigns/9/start'))).toBe(true)
  })

  it('allows a frequent schedule and shows how long one round takes', async () => {
    // The owner's case: 173 groups, 45 s asked, the account's limit of 30 an hour makes it once every 2 min.
    const dense = { repeating: true, required_seconds: 20760, current_seconds: 60, sends_per_account: 173, pause_seconds: 120, wanted_seconds: 45, limit_per_hour: 30, limit_per_day: 200, account_id: 1, account_name: 'Alice' }
    const calls = mockApi(wizardApi({ 'POST /api/v1/campaigns/schedule-check': () => json(200, dense) }))
    renderWizard()
    await userEvent.type(screen.getByLabelText(/^Name/), 'Spring')
    await userEvent.click(screen.getByRole('button', { name: /Content|What to post/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add post: First' }))
    await userEvent.click(screen.getByRole('button', { name: /Accounts/ }))
    await userEvent.click(await screen.findByLabelText(/Alice/))
    await userEvent.click(screen.getByRole('button', { name: /Where/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add all (2)' }))
    await userEvent.click(screen.getByRole('button', { name: /Schedule/ }))
    await userEvent.click(screen.getByLabelText(/Non-stop/))
    await userEvent.clear(screen.getByLabelText(/To one group/, { selector: 'input' }))
    await userEvent.type(screen.getByLabelText(/To one group/, { selector: 'input' }), '1')

    const notice = await screen.findByText(/One round over all groups/, {}, { timeout: 3000 })
    expect(notice.textContent).toContain('account Alice — 173 sends, one every 2 min, ≈ 5 h 46 min in all')
    expect(notice.textContent).toContain('Each group gets a post about once every 5 h 46 min')
    expect(screen.getByText(/Once every 2 min, not 45 s: that is the account's limit — 30 messages an hour/)).toBeTruthy()
    expect(screen.getByRole('note').textContent).toBe('With its limit of 30 an hour, account Alice writes at most once every 2 min.')
    expect(screen.queryByText(/more than the limit of 200 a day/)).toBeNull() // 173 fit into a day
    const check = calls.filter((c) => new URL(c.url).pathname.endsWith('/schedule-check')).at(-1)!
    expect(await check.json()).toMatchObject({ schedule_type: 'continuous', interval_seconds: 60, account_ids: [1], sender_mode: 'all' })

    await userEvent.click(screen.getByRole('button', { name: /Review/ }))
    expect((screen.getByRole('button', { name: 'Save and start' }) as HTMLButtonElement).disabled).toBe(false)
    expect(screen.queryByText('Fix before saving:')).toBeNull()
  })

  it('keeps Next available but blocks saving until everything is filled in', async () => {
    mockApi(wizardApi())
    renderWizard()
    await userEvent.click(screen.getByRole('button', { name: /Review/ }))
    expect(await screen.findByText('Fix before saving:')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Save and start' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Save as a draft' }) as HTMLButtonElement).disabled).toBe(true)
    await userEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Basics' }))
    expect(screen.getByText('Give it a name.')).toBeTruthy()
  })

  it('needs accounts before targets can be chosen', async () => {
    mockApi(wizardApi())
    renderWizard()
    await userEvent.click(screen.getByRole('button', { name: /Where/ }))
    expect(await screen.findByText('Pick accounts first: targets are chosen from their chats.')).toBeTruthy()
  })

  it('offers a sender per target in fixed mode', async () => {
    mockApi(wizardApi())
    renderWizard()
    await userEvent.click(screen.getByRole('button', { name: /Options/ }))
    await userEvent.click(screen.getByLabelText(/Fixed/))
    await userEvent.click(screen.getByRole('button', { name: /Accounts/ }))
    await userEvent.click(await screen.findByLabelText(/Alice/))
    await userEvent.click(screen.getByRole('button', { name: /Where/ }))
    await userEvent.click(await screen.findByLabelText('Alpha chat'))
    await userEvent.click(screen.getByRole('button', { name: /Add ticked \(1\)/ }))
    const sender = await screen.findByLabelText('Sender: Alpha chat')
    await userEvent.selectOptions(sender, '1')
    expect((sender as HTMLSelectElement).value).toBe('1')
  })

  it('edits a saved campaign: loads it, saves it in full, and shows the server error', async () => {
    const calls = mockApi(
      wizardApi({
        'GET /api/v1/campaigns/3': () => json(200, detail()),
        'PATCH /api/v1/campaigns/3': () => failure(422, 'INVALID_SCHEDULE', { message: 'bad cron' }),
      }),
    )
    renderWizard('/campaigns/3/edit')
    const name = (await screen.findByLabelText('Name')) as HTMLInputElement
    expect(name.value).toBe('Spring')
    await userEvent.clear(name)
    await userEvent.type(name, 'Autumn')
    await userEvent.click(screen.getByRole('button', { name: /Review/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findByRole('alert')).textContent).toContain('The schedule is wrong')
    const patch = calls.find((c) => c.method === 'PATCH')!
    expect(await patch.json()).toMatchObject({ name: 'Autumn', post_ids: [11], account_ids: [1], interval_seconds: 7200, timezone: 'Europe/Kyiv' })
  })
})
