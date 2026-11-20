import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { BatchPage } from './BatchPage'
import { NewProfilesPage } from './NewProfilesPage'
import { ProfilesPage } from './ProfilesPage'
import { customVariables, EMPTY_TEMPLATES, hasTemplates, progress, renderTemplate, sample } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

const item = (over: Record<string, unknown> = {}) => ({
  id: 11,
  account_id: 1,
  account_name: 'Alice',
  account_username: 'alice',
  account_first_name: 'Alice',
  account_status: 'active',
  is_premium: false,
  bio_limit: 70,
  status: 'draft',
  first_name: 'Acme #1',
  last_name: null,
  bio: null,
  username: null,
  avatar_media_id: null,
  old_first_name: null,
  old_last_name: null,
  old_bio: null,
  old_username: null,
  scheduled_at: null,
  applied_at: null,
  attempts: 0,
  error_code: null,
  error_text: null,
  problems: [],
  ...over,
})

const batch = (over: Record<string, unknown> = {}) => ({
  id: 5,
  status: 'draft',
  note: null,
  reverts_batch_id: null,
  reverted_by_batch_id: null,
  created_at: '2026-11-07T10:00:00Z',
  fields: ['first_name'],
  total: 1,
  pending: 0,
  done: 0,
  failed: 0,
  skipped: 0,
  warnings: 0,
  can_rollback: false,
  items: [item()],
  problems_count: 0,
  ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('template helpers', () => {
  it('finds only the variables the user has to fill in', () => {
    const t = { ...EMPTY_TEMPLATES, first_name: '{brand} #{n}', bio: 'From {city}, {first_name}, {brand}' }
    expect(customVariables(t)).toEqual(['brand', 'city'])
    expect(customVariables(EMPTY_TEMPLATES)).toEqual([])
  })
  it('renders like the server: unknown variables stay visible', () => {
    expect(renderTemplate('Support {brand} #{n}', { brand: 'Acme', n: 3 })).toBe('Support Acme #3')
    expect(renderTemplate('{brand} {city}', { brand: 'Acme' })).toBe('Acme {city}')
    const out = sample({ ...EMPTY_TEMPLATES, first_name: '{brand} #{n}' }, { brand: 'Acme' }, { first_name: 'Alice' })
    expect(out.first_name).toBe('Acme #1')
    expect(out.bio).toBe('')
  })
  it('knows when there is something to change and how far a batch is', () => {
    expect(hasTemplates(EMPTY_TEMPLATES)).toBe(false)
    expect(hasTemplates({ ...EMPTY_TEMPLATES, bio: ' x ' })).toBe(true)
    expect(progress({ total: 4, pending: 1 })).toBe(75)
    expect(progress({ total: 0, pending: 0 })).toBe(100)
  })
})

describe('new change wizard', () => {
  const accounts = () => page([account({ id: 1 }), account({ id: 2, first_name: 'Bob', username: 'bob' })])

  it('creates a draft from a template with the variables it uses and opens it', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': accounts,
      'POST /api/v1/profiles/batches': () => json(201, batch({ id: 9 })),
      'GET /api/v1/profiles/batches/9': () => json(200, batch({ id: 9 })),
    })
    renderApp(
      <Routes>
        <Route path="/profiles/new" element={<NewProfilesPage />} />
        <Route path="/profiles/:id" element={<BatchPage />} />
      </Routes>,
      '/profiles/new',
    )
    const next = screen.getByRole('button', { name: 'Next' })
    expect((next as HTMLButtonElement).disabled).toBe(true)
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice/))
    await userEvent.click(next)

    const create = screen.getByRole('button', { name: 'Create preview' }) as HTMLButtonElement
    expect(create.disabled).toBe(true) // nothing to change yet
    await userEvent.type(screen.getByLabelText('First name'), '{{brand} #{{n}')
    expect(screen.getByText('E.g.: {brand} #1')).toBeTruthy() // the variable is not filled yet
    await userEvent.type(await screen.findByLabelText('{brand}'), 'Acme')
    expect(screen.getByText('E.g.: Acme #1')).toBeTruthy()
    await userEvent.click(create)

    expect(await screen.findByText('Change #9')).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toMatchObject({
      account_ids: [1],
      templates: { first_name: '{brand} #{n}', last_name: '', bio: '', username: '' },
      variables: { brand: 'Acme' },
      avatar_media_ids: [],
    })
  })

  it('sends the AI description instead of templates', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': accounts,
      'POST /api/v1/profiles/batches': () => json(201, batch({ id: 9 })),
      'GET /api/v1/profiles/batches/9': () => json(200, batch({ id: 9 })),
    })
    renderApp(
      <Routes>
        <Route path="/profiles/new" element={<NewProfilesPage />} />
        <Route path="/profiles/:id" element={<BatchPage />} />
      </Routes>,
      '/profiles/new',
    )
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice/))
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    await userEvent.click(screen.getByRole('radio', { name: /By AI/ }))
    await userEvent.type(screen.getByLabelText('Who the accounts are'), 'Coffee shop managers')
    await userEvent.click(screen.getByLabelText('Suggest usernames too'))
    await userEvent.click(screen.getByRole('button', { name: 'Create preview' }))
    await screen.findByText('Change #9')
    const body = await calls.find((c) => c.method === 'POST')!.json()
    expect(body.ai).toEqual({ description: 'Coffee shop managers', language: null, with_username: true })
    expect(body.templates).toBeUndefined()
  })

  it('shows why the draft could not be made', async () => {
    mockApi({
      'GET /api/v1/accounts': accounts,
      'POST /api/v1/profiles/batches': () => failure(400, 'AI_BAD_OUTPUT'),
    })
    renderApp(<NewProfilesPage />)
    await userEvent.click(await screen.findByLabelText(/(^|· )Alice/))
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    await userEvent.click(screen.getByRole('radio', { name: /By AI/ }))
    await userEvent.type(screen.getByLabelText('Who the accounts are'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Create preview' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
  })
})

describe('batch page', () => {
  it('saves an edited cell on blur, shows problems and blocks applying until they are fixed', async () => {
    let current = batch({
      items: [item({ bio: 'x'.repeat(80), problems: [{ field: 'bio', code: 'TOO_LONG', limit: 70 }] })],
      problems_count: 1,
    })
    const calls = mockApi({
      'GET /api/v1/profiles/batches/5': () => json(200, current),
      'PATCH /api/v1/profiles/batches/5/items/11': () => {
        current = batch({ items: [item({ bio: 'Short bio' })] })
        return json(200, current)
      },
    })
    renderApp(
      <Routes>
        <Route path="/profiles/:id" element={<BatchPage />} />
      </Routes>,
      '/profiles/5',
    )
    expect(await screen.findByText('Longer than 70 characters.')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Apply (1)' }) as HTMLButtonElement).disabled).toBe(true)

    const bio = screen.getByLabelText('Bio — Alice')
    await userEvent.clear(bio)
    await userEvent.type(bio, 'Short bio')
    await userEvent.tab()
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toEqual({ bio: 'Short bio' })
    await waitFor(() => expect((screen.getByRole('button', { name: 'Apply (1)' }) as HTMLButtonElement).disabled).toBe(false))
  })

  it('asks before applying, then shows the progress', async () => {
    let current = batch()
    const calls = mockApi({
      'GET /api/v1/profiles/batches/5': () => json(200, current),
      'POST /api/v1/profiles/batches/5/apply': () => {
        current = batch({ status: 'applying', pending: 1, items: [item({ status: 'pending', scheduled_at: '2026-11-07T10:01:00Z' })] })
        return json(200, current)
      },
    })
    renderApp(
      <Routes>
        <Route path="/profiles/:id" element={<BatchPage />} />
      </Routes>,
      '/profiles/5',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Apply (1)' }))
    expect(screen.getByText(/Profiles will really change in Telegram/)).toBeTruthy()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(await screen.findByRole('progressbar')).toBeTruthy()
    expect(screen.getByText('Queued')).toBeTruthy()
  })

  it('shows what changed, the previous values and the reason for a warning; rolls back after confirmation', async () => {
    const done = batch({
      status: 'done',
      done: 1,
      warnings: 1,
      can_rollback: true,
      items: [
        item({
          status: 'done',
          username: 'anna_taken',
          old_first_name: 'Alice',
          old_username: 'alice',
          first_name: 'Anna',
          applied_at: '2026-11-07T10:02:00Z',
          error_code: 'USERNAME_OCCUPIED',
        }),
      ],
    })
    const calls = mockApi({
      'GET /api/v1/profiles/batches/5': () => json(200, done),
      'POST /api/v1/profiles/batches/5/rollback': () => json(201, batch({ id: 6, status: 'applying', reverts_batch_id: 5 })),
      'GET /api/v1/profiles/batches/6': () => json(200, batch({ id: 6, status: 'applying', reverts_batch_id: 5, pending: 1 })),
    })
    renderApp(
      <Routes>
        <Route path="/profiles/:id" element={<BatchPage />} />
      </Routes>,
      '/profiles/5',
    )
    expect(await screen.findByText('Alice', { selector: 'span' })).toBeTruthy() // the old name, struck through
    expect(screen.getByText('Anna')).toBeTruthy()
    expect(screen.getByText('The username is taken — the other changes were applied.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Roll back' }))
    await userEvent.click(within_dialog('Roll back'))
    expect(await screen.findByText('Change #6')).toBeTruthy()
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/5/rollback'))).toBe(true)
  })
})

function within_dialog(name: string) {
  const buttons = screen.getAllByRole('button', { name })
  return buttons[buttons.length - 1]
}

describe('history page', () => {
  it('lists the changes and explains the state of each', async () => {
    mockApi({
      'GET /api/v1/profiles/batches': () =>
        page([
          { ...batch({ id: 7, status: 'done', done: 2, total: 2, fields: ['first_name', 'avatar'], note: 'Shop team' }), items: undefined, problems_count: undefined },
          { ...batch({ id: 6, status: 'draft', total: 3 }), items: undefined },
        ]),
    })
    renderApp(<ProfilesPage />)
    expect(await screen.findByText('Change #7')).toBeTruthy()
    expect(screen.getByText('Shop team')).toBeTruthy()
    expect(screen.getByText('Done')).toBeTruthy()
    expect(screen.getByText('Draft')).toBeTruthy()
    expect(screen.getByText('Changed 2 of 2 · failed 0 · skipped 0 · queued 0')).toBeTruthy()
  })
})
