import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { GroupPage } from './GroupPage'
import { InteractionPage } from './InteractionPage'
import { NewGroupPage } from './NewGroupPage'
import { emptyGroupForm, formProblems, hoursLabel, memberState, splitInterests, toFields } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const member = (over: Record<string, unknown> = {}) => ({
  account_id: 1,
  account_name: 'Alice',
  account_username: 'alice',
  account_status: 'active',
  account_paused_until: null,
  status: 'active',
  left_reason: null,
  paused_until: null,
  next_action_at: '2026-11-07T12:30:00Z',
  sent_24h: 3,
  dialogs_started_24h: 1,
  active_dialogs: 1,
  has_persona: true,
  browse_chats: null,
  browse_topics: [],
  ...over,
})

const group = (over: Record<string, unknown> = {}) => ({
  id: 4,
  name: 'Friends',
  status: 'paused',
  intensity: 'medium',
  active_from_hour: 9,
  active_to_hour: 23,
  timezone: 'Europe/Kyiv',
  language: null,
  ends_at: null,
  started_at: null,
  created_at: '2026-11-07T10:00:00Z',
  members_total: 2,
  members_active: 2,
  pair_actions: true,
  working_now: true,
  messages_24h: 5,
  dialogs_active: 1,
  browse_enabled: true,
  browse_scope: 'both',
  browse_reaction_chance: null,
  browse_reaction_default: 10,
  max_messages_per_day: 30,
  max_new_dialogs_per_day: 5,
  members: [member(), member({ account_id: 2, account_name: 'Bob', account_username: null })],
  ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('helpers', () => {
  it('describes working hours', () => {
    expect(hoursLabel(9, 23, 'around the clock')).toBe('09:00–23:00')
    expect(hoursLabel(8, 8, 'around the clock')).toBe('around the clock')
  })
  it('splits interests by comma, line or semicolon without repeats', () => {
    expect(splitInterests('chess, tea;\n chess ,  ')).toEqual(['chess', 'tea'])
  })
  it('says why a member does not act, the account problem first', () => {
    const now = new Date('2026-11-07T12:00:00Z')
    const base = { status: 'active', left_reason: null, paused_until: null, account_status: 'active', account_paused_until: null }
    expect(memberState(base, now).key).toBe('active')
    expect(memberState({ ...base, status: 'left', account_status: 'dead' }, now).key).toBe('left')
    expect(memberState({ ...base, account_status: 'dead' }, now).key).toBe('accountDead')
    expect(memberState({ ...base, account_status: 'paused', account_paused_until: '2026-11-07T13:00:00Z' }, now)).toEqual({ key: 'accountPaused', until: '2026-11-07T13:00:00Z' })
    expect(memberState({ ...base, account_status: 'paused', account_paused_until: '2026-11-07T11:00:00Z' }, now).key).toBe('active') // the pause is over
    expect(memberState({ ...base, paused_until: '2026-11-07T12:30:00Z' }, now).key).toBe('memberPaused')
  })
  it('turns the form into API fields and finds what is wrong', () => {
    const form = { ...emptyGroupForm('Europe/Kyiv'), name: ' Team ', language: 'uk', endsAt: '2030-01-01T10:00' }
    expect(toFields(form)).toMatchObject({ name: 'Team', language: 'uk', timezone: 'Europe/Kyiv', ends_at: '2030-01-01T08:00:00.000Z', active_from_hour: 9, active_to_hour: 23 })
    expect(toFields({ ...form, language: '', endsAt: '' })).toMatchObject({ language: null, ends_at: null })
    expect(formProblems(emptyGroupForm('Europe/Kyiv'))).toEqual(['name'])
    expect(formProblems({ ...form, timezone: 'Mars/Base' })).toEqual(['timezone'])
    expect(formProblems({ ...form, endsAt: '2020-01-01T10:00' })).toEqual(['endsAt'])
    expect(formProblems(form)).toEqual([])
    expect(toFields(form)).toMatchObject({ browse_enabled: true, browse_scope: 'both', browse_reaction_chance: null }) // as before
    expect(toFields({ ...form, browse: false, browseScope: 'channels', browseChance: '25' })).toMatchObject({
      browse_enabled: false, browse_scope: 'channels', browse_reaction_chance: 25,
    })
    expect(formProblems({ ...form, browseChance: '150' })).toEqual(['browseChance'])
    expect(formProblems({ ...form, browseChance: 'a lot' })).toEqual(['browseChance'])
  })
})

describe('groups list', () => {
  it('shows the state of each group and explains when pair actions are off', async () => {
    const calls = mockApi({
      'GET /api/v1/interaction/groups': () =>
        page([
          group({ status: 'active', messages_24h: 12 }),
          group({ id: 5, name: 'Solo', members_total: 1, members_active: 1, pair_actions: false }),
        ]),
      'POST /api/v1/interaction/groups/4/pause': () => json(200, group({ status: 'paused' })),
    })
    renderApp(<InteractionPage />)
    expect(await screen.findByText('Friends')).toBeTruthy()
    expect(screen.getAllByText(/09:00–23:00 Europe\/Kyiv/).length).toBe(2)
    expect(screen.getByText(/lines in 24 h: 12/)).toBeTruthy()
    expect(screen.getAllByText(/At least 2 accounts are needed/).length).toBe(1) // only for the single-account group
    await userEvent.click(screen.getAllByRole('button', { name: 'Pause' })[0])
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/4/pause'))).toBe(true))
  })

  it('asks before stopping a group', async () => {
    const calls = mockApi({
      'GET /api/v1/interaction/groups': () => page([group({ status: 'active' })]),
      'POST /api/v1/interaction/groups/4/stop': () => json(200, { closed_dialogs: 1, group: group({ status: 'stopped' }) }),
    })
    renderApp(<InteractionPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    expect(screen.getByText('Stop the group?')).toBeTruthy()
    expect(calls.some((c) => c.url.endsWith('/stop'))).toBe(false)
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/4/stop'))).toBe(true))
  })
})

describe('new group', () => {
  it('creates a paused group from the chosen accounts and settings, then opens it', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () => page([account({ id: 1 }), account({ id: 2, first_name: 'Bob', username: 'bob' })]),
      'POST /api/v1/interaction/groups': () => json(201, group()),
      'GET /api/v1/interaction/groups/4': () => json(200, group()),
      'GET /api/v1/interaction/groups/4/dialogs': () => page([]),
    })
    renderApp(
      <Routes>
        <Route path="/interaction/new" element={<NewGroupPage />} />
        <Route path="/interaction/:id" element={<GroupPage />} />
      </Routes>,
      '/interaction/new',
    )
    const create = screen.getByRole('button', { name: 'Create group' }) as HTMLButtonElement
    expect(create.disabled).toBe(true)
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice/))
    await userEvent.click(screen.getByLabelText(/(^|· )Bob/))
    expect(screen.queryByText(/At least 2 accounts/)).toBeNull()
    await userEvent.type(screen.getByLabelText('Name'), 'Friends')
    await userEvent.click(screen.getByRole('radio', { name: /High/ }))
    await userEvent.selectOptions(screen.getByLabelText('Dialog language'), 'uk')
    expect((screen.getByRole('checkbox', { name: /Scroll channels and groups/ }) as HTMLInputElement).checked).toBe(true)
    await userEvent.selectOptions(screen.getByLabelText('What to scroll'), 'channels')
    expect(screen.getByPlaceholderText('by intensity: 15')).toBeTruthy() // high
    await userEvent.type(screen.getByLabelText('Like chance, %'), '20')
    expect(create.disabled).toBe(false)
    await userEvent.click(create)

    expect(await screen.findByRole('heading', { name: 'Friends' })).toBeTruthy()
    const body = await calls.find((c) => c.method === 'POST')!.json()
    expect(body).toMatchObject({ name: 'Friends', account_ids: [1, 2], intensity: 'high', language: 'uk', active_from_hour: 9, active_to_hour: 23, ends_at: null })
    expect(body).toMatchObject({ browse_enabled: true, browse_scope: 'channels', browse_reaction_chance: 20 })
  })

  it('warns when a single account is chosen', async () => {
    mockApi({ 'GET /api/v1/accounts': () => page([account({ id: 1 })]) })
    renderApp(<NewGroupPage />)
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice/))
    expect(screen.getByText(/At least 2 accounts are needed/)).toBeTruthy()
  })
})

describe('group page', () => {
  const routes = (extra: Parameters<typeof mockApi>[0] = {}) => ({
    'GET /api/v1/interaction/groups/4': () => json(200, group()),
    'GET /api/v1/interaction/groups/4/dialogs': () => page([]),
    ...extra,
  })
  const open = () =>
    renderApp(
      <Routes>
        <Route path="/interaction/:id" element={<GroupPage />} />
        <Route path="/interaction" element={<p>list</p>} />
      </Routes>,
      '/interaction/4',
    )

  it('shows who takes part and why someone does not', async () => {
    mockApi(
      routes({
        'GET /api/v1/interaction/groups/4': () =>
          json(
            200,
            group({
              status: 'active',
              members_active: 1,
              pair_actions: false,
              members: [
                member(),
                member({ account_id: 2, account_name: 'Bob', status: 'left', left_reason: 'ACCOUNT_DEAD', next_action_at: null }),
                member({ account_id: 3, account_name: 'Carol', account_status: 'dead', browse_chats: 0 }),
                member({ account_id: 4, account_name: 'Dan', browse_chats: 3, browse_topics: ['football', 'coffee'], dialogs_started_24h: 5 }),
              ],
            }),
          ),
      }),
    )
    open()
    expect((await screen.findAllByText('Taking part')).length).toBe(2) // Alice and Dan
    expect(screen.getByText('Left')).toBeTruthy()
    expect(screen.getByText(/The account session became invalid/)).toBeTruthy()
    expect(screen.getByText('Session dead')).toBeTruthy()
    expect(screen.getAllByText(/Fewer than two accounts take part now/).length).toBeGreaterThan(0)
    // browsing by persona: not picked yet / nothing fits (with where to add groups) / own chats and topics
    expect(screen.getAllByText(/Own chats not picked yet/).length).toBe(2)
    expect(screen.getByText(/No chat fits the persona’s interests/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Catalog' }).getAttribute('href')).toBe('/catalog')
    expect(screen.getByText('own chats: 3 · football, coffee')).toBeTruthy()
    // per-account daily limits are visible: Dan started 5 of 5 new dialogs today
    expect(screen.getAllByText(/new dialogs in 24 h: 1 of 5/).length).toBeGreaterThan(0)
    expect(screen.getByText(/daily limit of new dialogs is used up/)).toBeTruthy()
  })

  it('says how the last step of each account ended, so a silent account tells why', async () => {
    mockApi(
      routes({
        'GET /api/v1/interaction/groups/4': () =>
          json(
            200,
            group({
              status: 'active',
              members: [
                member({ last_step_at: '2026-11-27T12:05:00Z', last_step: 'no_peer', last_step_note: '@bob' }),
                member({ account_id: 2, account_name: 'Bob', last_step_at: '2026-11-27T12:06:00Z', last_step: 'idle', last_step_note: 'NEW_DIALOGS_DAY' }),
                member({ account_id: 3, account_name: 'Carol', last_step_at: '2026-11-27T12:07:00Z', last_step: 'sent', last_step_note: 'Alice' }),
              ],
            }),
          ),
      }),
    )
    open()
    const lost = await screen.findByText(/could not find @bob in Telegram: it has no username/)
    expect(lost.className).toContain('text-destructive') // a problem to fix, with what to do
    expect(screen.getByText(/did nothing — the daily limit of new dialogs is used up/).className).toContain('text-amber')
    expect(screen.getByText(/wrote to Alice/).className).toContain('text-muted-foreground')
  })

  it('reads a dialog from the journal', async () => {
    mockApi(
      routes({
        'GET /api/v1/interaction/groups/4/dialogs': () =>
          page([
            {
              id: 9, account_a_id: 1, account_a_name: 'Alice', account_b_id: 2, account_b_name: 'Bob', status: 'active',
              topic: 'coffee', language: null, messages_count: 2, last_message_at: '2026-11-07T11:00:00Z',
              created_at: '2026-11-07T10:00:00Z', closed_at: null,
            },
          ]),
        'GET /api/v1/interaction/dialogs/9': () =>
          json(200, {
            dialog: { id: 9, account_a_id: 1, account_a_name: 'Alice', account_b_id: 2, account_b_name: 'Bob', status: 'active', topic: 'coffee', language: null, messages_count: 2, last_message_at: null, created_at: '2026-11-07T10:00:00Z', closed_at: null },
            messages: [
              { id: 1, sender_account_id: 1, sender_name: 'Alice', text: 'Morning! Coffee?', ai_tokens: 21, created_at: '2026-11-07T10:05:00Z' },
              { id: 2, sender_account_id: 2, sender_name: 'Bob', text: 'Always.', ai_tokens: 18, created_at: '2026-11-07T10:07:00Z' },
            ],
          }),
      }),
    )
    open()
    await userEvent.click(await screen.findByRole('button', { name: /Alice ↔ Bob/ }))
    expect(await screen.findByText('Morning! Coffee?')).toBeTruthy()
    expect(screen.getByText('Always.')).toBeTruthy()
    expect(screen.getByText(/topic: coffee/)).toBeTruthy()
  })

  it('edits a persona by hand and generates one with a wish', async () => {
    let persona: Record<string, unknown> | null = { language: 'uk', style: 'calm', interests: ['books'], message_length: 'short', emoji: 'rarely', quirks: '' }
    const calls = mockApi(
      routes({
        'GET /api/v1/interaction/personas/1': () => json(200, { account_id: 1, account_name: 'Alice', persona, default_language: 'uk' }),
        'PATCH /api/v1/interaction/personas/1': async (req) => {
          persona = { ...persona, ...(await req.json()) }
          return json(200, { account_id: 1, account_name: 'Alice', persona, default_language: 'uk' })
        },
        'POST /api/v1/interaction/personas/1/generate': () => {
          persona = { language: 'uk', style: 'lively', interests: ['chess'], message_length: 'medium', emoji: 'often', quirks: 'haha' }
          return json(200, { account_id: 1, account_name: 'Alice', persona, default_language: 'uk' })
        },
      }),
    )
    open()
    await userEvent.click((await screen.findAllByRole('button', { name: /Persona/ }))[0])
    const dialog = await screen.findByRole('dialog')
    const interests = await within(dialog).findByLabelText('Interests')
    expect((interests as HTMLInputElement).value).toBe('books')

    await userEvent.type(within(dialog).getByLabelText(/Wishes for the persona/), 'a chess fan')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate again' }))
    await waitFor(() => expect((within(dialog).getByLabelText('Style') as HTMLInputElement).value).toBe('lively'))
    const generate = calls.find((c) => c.url.endsWith('/generate'))!
    expect(await generate.json()).toEqual({ hint: 'a chess fan' })

    await userEvent.clear(within(dialog).getByLabelText('Interests'))
    await userEvent.type(within(dialog).getByLabelText('Interests'), 'chess, tea')
    await userEvent.selectOptions(within(dialog).getByLabelText('Emoji'), 'never')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toMatchObject({ language: 'uk', style: 'lively', interests: ['chess', 'tea'], emoji: 'never', message_length: 'medium' })
  })

  it('adds and removes accounts', async () => {
    const calls = mockApi(
      routes({
        'GET /api/v1/accounts': () => page([account({ id: 1 }), account({ id: 3, first_name: 'Dave', username: 'dave' })]),
        'POST /api/v1/interaction/groups/4/members': () => json(200, group()),
        'DELETE /api/v1/interaction/groups/4/members/2': () => json(200, group()),
      }),
    )
    open()
    await userEvent.click(await screen.findByRole('button', { name: 'Add accounts' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText(/(^|· )Alice/)).toBeNull() // already in the group
    await userEvent.click(await within(dialog).findByLabelText(/(^|· )Dave/))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add (1)' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/members'))).toBe(true))
    expect(await calls.find((c) => c.url.endsWith('/members'))!.json()).toEqual({ account_ids: [3] })

    await userEvent.click(await screen.findByRole('button', { name: 'Remove Bob' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('saves changed settings and refuses to delete a running group', async () => {
    const calls = mockApi(
      routes({
        'GET /api/v1/interaction/groups/4': () => json(200, group({ status: 'active' })),
        'PATCH /api/v1/interaction/groups/4': () => json(200, group({ status: 'active', intensity: 'low' })),
      }),
    )
    open()
    const save = (await screen.findByRole('button', { name: 'Save' })) as HTMLButtonElement
    expect(save.disabled).toBe(true) // nothing changed yet
    await userEvent.click(screen.getByRole('radio', { name: /Low/ }))
    expect(save.disabled).toBe(false)
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toMatchObject({ intensity: 'low', language: null, ends_at: null })

    await userEvent.click(screen.getByRole('button', { name: 'Delete group' }))
    const dialog = screen.getByRole('dialog')
    expect((within(dialog).getByRole('button', { name: 'Delete group' }) as HTMLButtonElement).disabled).toBe(true)
    expect(within(dialog).getByText('Pause or stop the group first.')).toBeTruthy()
  })

  it('shows the reason when the API refuses to start', async () => {
    mockApi(routes({ 'POST /api/v1/interaction/groups/4/start': () => failure(409, 'GROUP_EMPTY') }))
    open()
    await userEvent.click(await screen.findByRole('button', { name: 'Start' }))
    expect(await screen.findByText('The group has no members that can act.')).toBeTruthy()
  })
})

describe('typing a time zone', () => {
  it('keeps the page alive while the name is empty or unfinished, and flags it', async () => {
    mockApi({
      'GET /api/v1/interaction/groups/4': () => json(200, group()),
      'GET /api/v1/interaction/groups/4/dialogs': () => page([]),
    })
    renderApp(
      <Routes>
        <Route path="/interaction/:id" element={<GroupPage />} />
      </Routes>,
      '/interaction/4',
    )
    const tz = (await screen.findByLabelText('Time zone')) as HTMLInputElement
    await userEvent.clear(tz) // Delete on the keyboard used to blank the whole page
    expect(screen.getByLabelText('Time zone')).toBeTruthy()
    expect(screen.getByText(/Unknown time zone/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true)
    await userEvent.type(tz, 'Київ')
    expect(screen.getByText(/Unknown time zone/)).toBeTruthy()
    await userEvent.clear(tz)
    await userEvent.type(tz, 'Europe/Kyiv')
    expect(screen.queryByText(/Unknown time zone/)).toBeNull()
  })
})
