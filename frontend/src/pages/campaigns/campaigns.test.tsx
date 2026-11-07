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
import { describeSchedule } from './labels'
import {
  emptyForm,
  firstBadStep,
  fromCampaign,
  intervalMinutes,
  splitInterval,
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
  created_at: '2026-11-07T10:00:00Z',
  updated_at: '2026-11-07T10:00:00Z',
  ...over,
})

const detail = (over: Record<string, unknown> = {}) => ({
  ...campaign(),
  allow_fallback: true,
  post_rotation: 'sequential',
  run_at: null,
  interval_minutes: 120,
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
  it('converts an interval to minutes and back to the biggest whole unit', () => {
    expect(intervalMinutes('2', 'hours')).toBe(120)
    expect(intervalMinutes('1', 'days')).toBe(1440)
    expect(intervalMinutes('0', 'minutes')).toBeNull()
    expect(intervalMinutes('', 'minutes')).toBeNull()
    expect(splitInterval(2880)).toEqual({ value: '2', unit: 'days' })
    expect(splitInterval(180)).toEqual({ value: '3', unit: 'hours' })
    expect(splitInterval(45)).toEqual({ value: '45', unit: 'minutes' })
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
    expect(once).toMatchObject({ name: 'Spring', run_at: '2026-12-01T08:00:00.000Z', interval_minutes: null, cron: null, starts_at: null, ends_at: null, timezone: 'Europe/Kyiv' })
    const interval = toPayload(filled({ scheduleType: 'interval', intervalValue: '3', intervalUnit: 'hours', startsAt: '2026-12-01T10:00' }))
    expect(interval).toMatchObject({ run_at: null, interval_minutes: 180, cron: null, starts_at: '2026-12-01T08:00:00.000Z' })
    const cron = toPayload(filled({ scheduleType: 'cron', cron: ' 0 9 * * 1-5 ' }))
    expect(cron).toMatchObject({ cron: '0 9 * * 1-5', interval_minutes: null })
    expect(toPayload(filled({ scheduleType: 'once', runAt: '' })).run_at).toBeNull() // start at once
  })

  it('sends a fixed sender and a channel offset only where they apply', () => {
    const fixed = toPayload(filled({ senderMode: 'fixed' }))
    expect(fixed.targets).toEqual([
      { chat_id: 21, enabled: true, account_id: 1, comment_post_offset: null },
      { chat_id: 22, enabled: false, account_id: 1, comment_post_offset: 2 },
    ])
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
    const form = fromCampaign(detail({ run_at: '2026-12-01T08:00:00Z', schedule_type: 'once', ai_mode: 'approval', ai_template_id: 4, interval_minutes: 180 }) as never)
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
    expect(stepProblems(filled({ startsAt: '2026-12-02T00:00', endsAt: '2026-12-01T00:00' })).schedule).toEqual(['END_BEFORE_START'])
    expect(stepProblems(filled({ pauseMin: '60', pauseMax: '30' })).options).toEqual(['PAUSE_RANGE'])
  })

  it('describes a schedule in words', () => {
    const t = i18n.t.bind(i18n)
    expect(describeSchedule({ schedule_type: 'interval', interval_minutes: 120 }, t)).toBe('Every 2 h')
    expect(describeSchedule({ schedule_type: 'cron', cron: '0 9 * * *', timezone: 'Europe/Kyiv' }, t)).toBe('On schedule 0 9 * * * (Europe/Kyiv)')
    expect(describeSchedule({ schedule_type: 'once', run_at: null }, t)).toBe('Once, right after the start')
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

    // schedule: every 2 hours
    await userEvent.click(screen.getByLabelText(/At an interval/))
    await userEvent.clear(screen.getByLabelText('Every', { selector: 'input' }))
    await userEvent.type(screen.getByLabelText('Every', { selector: 'input' }), '2')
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
      schedule_type: 'interval',
      interval_minutes: 120,
      ai_mode: 'off',
      sender_mode: 'any',
      target_mode: 'groups',
    })
    expect(body.targets.map((t: { chat_id: number }) => t.chat_id)).toEqual([21, 22])
    expect(calls.some((c) => c.url.endsWith('/campaigns/9/start'))).toBe(true)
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
    expect(await patch.json()).toMatchObject({ name: 'Autumn', post_ids: [11], account_ids: [1], interval_minutes: 120, timezone: 'Europe/Kyiv' })
  })
})
