import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore, bootstrapAuth } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { DiscoveryPage } from './DiscoveryPage'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 200, offset: 0 })

const limits = (over: Record<string, unknown> = {}) => ({
  searches_per_day: 5,
  used: 2,
  results_limit: 30,
  cooldowns: {},
  ...over,
})

const search = (over: Record<string, unknown> = {}) => ({
  id: 7,
  account_id: 1,
  topic: 'crypto',
  min_members: 0,
  mode: 'precise',
  status: 'running',
  stage: 'search',
  progress_done: 3,
  progress_total: 25,
  language: 'en',
  found_total: 0,
  results_limit: 30,
  error_code: null,
  error_text: null,
  created_at: '2026-11-14T10:00:00Z',
  finished_at: null,
  candidates: null,
  ...over,
})

const candidate = (over: Record<string, unknown> = {}) => ({
  id: 1,
  username: 'cryptohub',
  title: 'Crypto Hub',
  members_count: 4200,
  slowmode: false,
  relevance: 88,
  score: 80,
  measured: true,
  sample_size: 100,
  messages_24h: 120,
  messages_7d: 700,
  last_message_at: '2026-11-14T09:58:00Z',
  authors: 35,
  bot_share: 0,
  link_share: 0.1,
  channel_title: null,
  channel_username: null,
  accounts_in: 0,
  accounts_total: 2,
  ...over,
})

const done = (candidates: unknown[]) => search({ status: 'done', stage: 'done', found_total: candidates.length, candidates })

const routes = (extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/discovery/limits': () => json(200, limits()),
  'GET /api/v1/discovery/collections': () => json(200, []),
  'GET /api/v1/accounts': () => page([account(), account({ id: 2, first_name: 'Bob' })]),
  ...extra,
})

beforeEach(async () => {
  authStore.reset()
  localStorage.clear()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('discovery page', () => {
  it('shows what the plan allows and starts a search with the chosen account', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, search()),
      }),
    )
    renderApp(<DiscoveryPage />)
    expect(await screen.findByText(/Searches today: 2 of 5/)).toBeTruthy()
    expect(screen.getByText(/up to 30 groups shown/)).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Topic'), '  crypto ')
    await userEvent.selectOptions(screen.getByLabelText('Account for the search'), '2')
    await userEvent.type(screen.getByLabelText('Min. members'), '500')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ topic: 'crypto', account_id: 2, min_members: 500, fresh: false, mode: 'precise', kind: 'chats' })
    expect(await screen.findByText('Searching Telegram')).toBeTruthy() // the progress of the running search
    expect(screen.getByText('3 of 25')).toBeTruthy()
  })

  it('starts a precise search by default, a broad one when chosen, and offers it after a thin precise result', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate()])),
      }),
    )
    renderApp(<DiscoveryPage />)
    expect((screen.getByLabelText(/Precise/) as HTMLInputElement).checked).toBe(true) // the quick one is the default
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('Crypto Hub')
    const posts = () => calls.filter((c) => c.method === 'POST')
    expect(await posts()[0].json()).toMatchObject({ mode: 'precise' })
    await userEvent.click(await screen.findByRole('button', { name: 'Broad search' })) // one group: the precise result is thin
    await waitFor(() => expect(posts()).toHaveLength(2))
    expect(await posts()[1].json()).toMatchObject({ mode: 'broad', topic: 'crypto' })
    expect((screen.getByLabelText(/^Broad/) as HTMLInputElement).checked).toBe(true)
  })

  it('shows the finished search again when the user leaves while it runs and comes back', async () => {
    let finished = false
    mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search({ topic: 'crypto', min_members: 500, account_id: 2 })),
        'GET /api/v1/discovery/searches/7': () =>
          json(200, finished ? { ...done([candidate()]), min_members: 500, account_id: 2 } : search({ topic: 'crypto', min_members: 500, account_id: 2 })),
      }),
    )
    const first = renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Searching Telegram')).toBeTruthy()
    first.unmount() // another page of the panel: the search goes on in the worker
    finished = true
    renderApp(<DiscoveryPage />) // back on the search page
    expect(await screen.findByText('Crypto Hub')).toBeTruthy() // the result and the way to build a folder are there
    expect(screen.queryByText('Searching Telegram')).toBeNull()
    expect((screen.getByLabelText('Topic') as HTMLInputElement).value).toBe('crypto') // the form is filled again
    expect((screen.getByLabelText('Min. members') as HTMLInputElement).value).toBe('500')
  })

  it('opens the search named in the link (from the active tasks) and forgets a search that is gone', async () => {
    mockApi(routes({ 'GET /api/v1/discovery/searches/7': () => json(200, done([candidate()])) }))
    const first = renderApp(<DiscoveryPage />, '/discovery?search=7')
    expect(await screen.findByText('Crypto Hub')).toBeTruthy()
    first.unmount()
    mockApi(routes({ 'GET /api/v1/discovery/searches/7': () => failure(404, 'NOT_FOUND') }))
    renderApp(<DiscoveryPage />)
    await waitFor(() => expect(localStorage.getItem('discovery.search.anon')).toBeNull())
    expect(screen.queryByText('Crypto Hub')).toBeNull()
  })

  it('can ask for a fresh search without the cache', async () => {
    const calls = mockApi(routes({ 'POST /api/v1/discovery/searches': () => json(201, search({ stage: 'similar' })), 'GET /api/v1/discovery/searches/7': () => json(200, search({ stage: 'similar' })) }))
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByLabelText('Fresh search, no cache'))
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await calls.find((c) => c.method === 'POST')!.json()).toMatchObject({ fresh: true })
    expect(await screen.findByText('Looking at similar channels')).toBeTruthy()
  })

  it('lists the groups by how alive they are and hides the dead ones until asked', async () => {
    mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () =>
          json(
            200,
            done([
              candidate(),
              candidate({ id: 2, username: 'quietchat', title: 'Quiet Chat', messages_24h: 4, authors: 3, score: 40 }),
              candidate({ id: 3, username: 'ghosttown', title: 'Ghost Town', messages_24h: 0, authors: 0, score: 10, last_message_at: '2026-09-01T00:00:00Z' }),
              candidate({ id: 4, username: 'adsboard', title: 'Ads Board', link_share: 0.9, score: 30 }),
              candidate({ id: 5, username: 'closedlist', title: 'Closed List', measured: false, messages_24h: 0, sample_size: 0, authors: 0, last_message_at: null }),
            ]),
          ),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Crypto Hub')).toBeTruthy()
    expect(screen.getByText('Groups found: 5, shown: 5')).toBeTruthy()
    expect(screen.getByText(/Groups found \(precise search\): 5/)).toBeTruthy() // fewer than the plan's 30
    expect(screen.getAllByText('Alive')).toHaveLength(2) // the hub and the ads board: busy is not the same as useful
    expect(screen.getByText('Quiet')).toBeTruthy()
    expect(screen.getByText('ads / bots')).toBeTruthy() // links in most messages
    expect(screen.queryByText('Ghost Town')).toBeNull() // dead: nothing written
    expect(screen.getByText('Closed List')).toBeTruthy() // not measured is not "dead": it stays, marked as not checked
    expect(screen.getByText('Dead groups hidden: 1')).toBeTruthy()
    await userEvent.click(screen.getByLabelText('Show dead groups'))
    expect(screen.getByText('Ghost Town')).toBeTruthy()
  })

  it('marks the comments group of a channel and filters chats from comments', async () => {
    mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () =>
          json(200, done([candidate(), candidate({ id: 2, username: 'newsgroup', title: 'News Discussion', channel_title: 'Crypto News', channel_username: 'cryptonews' })])),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('Crypto Hub')
    expect(screen.getByText('Comments of the channel “Crypto News”')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'chats')
    expect(screen.queryByText('News Discussion')).toBeNull()
    expect(screen.getByText('Crypto Hub')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'comments')
    expect(screen.getByText('News Discussion')).toBeTruthy()
    expect(screen.queryByText('Crypto Hub')).toBeNull()
  })

  it('keeps two different things apart: Unselect drops the ticks only, Clear results removes the found groups', async () => {
    mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate()])),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('Crypto Hub')
    expect(localStorage.getItem('discovery.search.anon')).toBe('7')
    await userEvent.click(screen.getByLabelText('Crypto Hub'))
    expect(screen.getByText('Selected: 1')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Unselect' })) // acts on the ticked groups, like Join
    expect(screen.queryByText('Selected: 1')).toBeNull()
    expect(screen.getByText('Crypto Hub')).toBeTruthy() // the found groups stay
    await userEvent.click(screen.getByLabelText('Crypto Hub'))
    await userEvent.click(screen.getByRole('button', { name: 'Clear results' })) // always in the header, also with a selection
    expect(screen.queryByText('Crypto Hub')).toBeNull()
    expect(screen.queryByText('Selected: 1')).toBeNull()
    expect(localStorage.getItem('discovery.search.anon')).toBeNull() // coming back does not bring them back
  })

  it('joins the chosen groups: accounts in the order of choice, an optional folder name', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate(), candidate({ id: 2, username: 'second', title: 'Second' })])),
        'POST /api/v1/discovery/collections': () => json(201, { id: 1 }),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('Crypto Hub')
    await userEvent.click(screen.getByLabelText('Crypto Hub'))
    await userEvent.click(screen.getByLabelText('Second'))
    expect(screen.getByText('Selected: 2')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Join and make a folder' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('lead')).toBeTruthy() // the account of the search leads by default
    await userEvent.click(within(dialog).getByLabelText(/(^|· )Bob$/))
    await userEvent.type(within(dialog).getByLabelText('Folder name'), 'Crypto')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Join' }))
    expect(await screen.findByText(/the account is joining the groups/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/collections'))!
    expect(await post.json()).toEqual({ search_id: 7, candidate_ids: [1, 2], account_ids: [1, 2], title: 'Crypto', folder_id: null })
  })

  it('says why a search is refused', async () => {
    mockApi(
      routes({
        'GET /api/v1/discovery/limits': () => json(200, limits({ used: 5 })),
        'POST /api/v1/discovery/searches': () => failure(402, 'PLAN_LIMIT', { kind: 'searches_per_day', limit: 5, used: 5 }),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect((await screen.findByRole('alert')).textContent).toContain('5 of 5')
  })

  it('blocks searching with an account Telegram asked to wait, and shows a failed search', async () => {
    mockApi(
      routes({
        'GET /api/v1/discovery/limits': () => json(200, limits({ cooldowns: { 1: 90 } })),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    expect(await screen.findByText(/wait 90 s more/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Search' }) as HTMLButtonElement).disabled).toBe(true)
    await userEvent.selectOptions(screen.getByLabelText('Account for the search'), '2')
    await waitFor(() => expect((screen.getByRole('button', { name: 'Search' }) as HTMLButtonElement).disabled).toBe(false))
  })

  it('adds the chosen groups to an existing folder of the first account and shows the room left', async () => {
    const calls = mockApi(
      routes({
        'GET /api/v1/discovery/limits': () => json(200, limits({ folder_chats: 100, folder_chats_premium: 200 })),
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate(), candidate({ id: 2, username: 'second', title: 'Second' })])),
        'GET /api/v1/chats/folders': () =>
          json(200, [
            { id: 11, account_id: 1, account_name: 'Alice', title: 'Crypto', emoticon: null, is_chatlist: false, chats_count: 50, members_count: 50, chats: [], synced_at: null },
            { id: 12, account_id: 1, account_name: 'Alice', title: 'Full', emoticon: null, is_chatlist: false, chats_count: 100, members_count: 100, chats: [], synced_at: null },
          ]),
        'POST /api/v1/discovery/collections': () => json(201, { id: 1 }),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByText('Crypto Hub')
    await userEvent.click(screen.getByLabelText('Crypto Hub'))
    await userEvent.click(screen.getByLabelText('Second'))
    await userEvent.click(screen.getByRole('button', { name: 'Join and make a folder' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('radio', { name: /Add to an existing one/ }))
    expect(within(dialog).queryByLabelText('Folder name')).toBeNull() // the name is the folder's own
    const select = await within(dialog).findByLabelText(/A folder of/)
    expect((within(dialog).getByRole('option', { name: 'Full (100/100)' }) as HTMLOptionElement).disabled).toBe(true) // no room
    expect((within(dialog).getByRole('button', { name: 'Join' }) as HTMLButtonElement).disabled).toBe(true) // none picked
    await userEvent.selectOptions(select, '11')
    expect(within(dialog).getByText(/Room in the folder: 50, groups chosen: 2/)).toBeTruthy()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Join' }))
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/collections'))!
    expect(await post.json()).toMatchObject({ search_id: 7, account_ids: [1], folder_id: 11, title: null })
  })

  it('shows the collections being built with their folders', async () => {
    mockApi(
      routes({
        'GET /api/v1/discovery/collections': () =>
          json(200, [
            {
              id: 1, topic: 'crypto', title: '', language: 'en', status: 'sharing', lead_account_id: 1, account_ids: [1, 2],
              chats: [{ username: 'cryptohub', title: 'Crypto Hub' }],
              folders: [{ account_id: 1, title: 'Crypto', link: 'https://t.me/addlist/abc', chats_count: 1 }],
              join_task_id: 3, share_task_id: 4, join: { total: 2, done: 1, failed: 0 }, error_code: 'NO_SHARE_LINK', error_text: null,
              created_at: '2026-11-14T10:00:00Z', finished_at: null,
            },
          ]),
      }),
    )
    renderApp(<DiscoveryPage />)
    expect(await screen.findByText('Other accounts are joining')).toBeTruthy()
    expect(screen.getByText('Joining: 1 of 2, failed: 0')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'folder link' }).getAttribute('href')).toBe('https://t.me/addlist/abc')
    expect(screen.getByText(/gave no share link/)).toBeTruthy()
  })
})

const staffUser = {
  id: 1, email: 'a@x.io', username: null, role: 'admin', timezone: 'UTC', auto_leave_forbidden_chats: false,
  terms_accepted_at: null, last_login_at: null, created_at: '2026-01-01T00:00:00Z',
}

const asAdmin = (extra: Parameters<typeof mockApi>[0] = {}) =>
  routes({
    'POST /api/v1/auth/refresh': () => json(200, { access_token: 't', token_type: 'bearer', expires_in: 900, user: staffUser }),
    ...extra,
  })

describe('discovery for the catalog (admins)', () => {
  it('has no catalog button for an ordinary user', async () => {
    mockApi(
      routes({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate()])),
      }),
    )
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByLabelText('Crypto Hub'))
    expect(screen.getByRole('button', { name: 'Join and make a folder' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Add to the catalog' })).toBeNull()
  })

  it('puts the chosen groups into the catalog under a topic', async () => {
    const calls = mockApi(
      asAdmin({
        'POST /api/v1/discovery/searches': () => json(201, search()),
        'GET /api/v1/discovery/searches/7': () => json(200, done([candidate(), candidate({ id: 2, username: 'second', title: 'Second' })])),
        'POST /api/v1/admin/catalog/from-search': () => json(201, { added: [{ id: 1 }], skipped: [] }),
      }),
    )
    await bootstrapAuth()
    renderApp(<DiscoveryPage />)
    await userEvent.type(await screen.findByLabelText('Topic'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    await userEvent.click(await screen.findByLabelText('Crypto Hub'))
    await userEvent.click(screen.getByLabelText('Second'))
    await userEvent.click(screen.getByRole('button', { name: 'Add to the catalog' }))
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByLabelText('Catalog topic') as HTMLInputElement).value).toBe('crypto') // the search topic
    await userEvent.clear(within(dialog).getByLabelText('Catalog topic'))
    await userEvent.type(within(dialog).getByLabelText('Catalog topic'), 'Crypto chats')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add' }))
    expect(await screen.findByText(/Added to the catalog \(hidden\)/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/from-search'))!
    expect(await post.json()).toEqual({ search_id: 7, candidate_ids: [1, 2], topic: 'Crypto chats' })
  })

  it('adds the folder links of a collection to the catalog', async () => {
    const calls = mockApi(
      asAdmin({
        'GET /api/v1/discovery/collections': () =>
          json(200, [
            {
              id: 5, topic: 'crypto', title: '', language: 'en', status: 'done', lead_account_id: 1, account_ids: [1],
              chats: [], folders: [{ account_id: 1, title: 'Crypto', link: 'https://t.me/addlist/abc', chats_count: 3 }],
              join_task_id: 3, share_task_id: null, join: null, error_code: null, error_text: null,
              created_at: '2026-11-14T10:00:00Z', finished_at: null,
            },
          ]),
        'POST /api/v1/admin/catalog/from-collection': () => json(201, { added: [{ id: 9 }], skipped: [] }),
      }),
    )
    await bootstrapAuth()
    renderApp(<DiscoveryPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Add the folders to the catalog' }))
    expect(await screen.findByText(/Folders added to the catalog: 1, skipped/)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/from-collection'))!
    expect(await post.json()).toEqual({ collection_id: 5 })
  })
})
