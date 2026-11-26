import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { AccountsPage } from './AccountsPage'
import { ImportDialog, pairFiles } from './ImportDialog'
import { LoginDialog } from './LoginDialog'
import { canResume, spamView, statusView } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 50, offset: 0 })

beforeEach(async () => {
  authStore.reset()
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('status views', () => {
  const now = new Date('2026-11-07T12:00:00Z')
  it('shows an ended pause as active and a running one as paused', () => {
    expect(statusView({ status: 'paused', paused_until: '2026-11-07T11:00:00Z' }, now).key).toBe('active')
    expect(statusView({ status: 'paused', paused_until: '2026-11-07T13:00:00Z' }, now)).toMatchObject({
      key: 'paused',
      until: '2026-11-07T13:00:00Z',
    })
    expect(statusView({ status: 'dead', paused_until: null }, now).variant).toBe('danger')
    expect(statusView({ status: 'disconnected', paused_until: null }, now).variant).toBe('muted')
    // the worker cannot reach Telegram (a dead proxy): not shown as a healthy active account
    expect(statusView({ status: 'active', paused_until: null, last_error: 'NO_CONNECTION' }, now)).toMatchObject({ key: 'noConnection', variant: 'danger' })
    expect(statusView({ status: 'active', paused_until: null, last_error: 'FLOOD_WAIT' }, now).key).toBe('active')
    // frozen by Telegram (ADR-065): its own state, and "resume" is not offered (Telegram refuses every send)
    const frozen = { status: 'paused' as const, paused_until: '2036-01-01T00:00:00Z', last_error: 'FROZEN' }
    expect(statusView(frozen, now)).toMatchObject({ key: 'frozen', variant: 'danger', until: null })
    expect(canResume(frozen, now)).toBe(false)
  })

  it('offers to lift only a pause that is still in force and not the administration\'s', () => {
    const paused = { status: 'paused' as const, last_error: 'PEER_FLOOD' }
    expect(canResume({ ...paused, paused_until: '2026-11-07T13:00:00Z' }, now)).toBe(true)
    expect(canResume({ ...paused, paused_until: '2026-11-07T11:00:00Z' }, now)).toBe(false) // over: shown as working
    expect(canResume({ ...paused, paused_until: '2026-11-07T13:00:00Z', last_error: 'ADMIN_PAUSE' }, now)).toBe(false)
    expect(canResume({ status: 'active', paused_until: null, last_error: null }, now)).toBe(false)
  })
  it('tells @SpamBot answers apart', () => {
    expect(spamView({ spam_status: null }).key).toBe('never')
    expect(spamView({ spam_status: 'limited' }).variant).toBe('danger')
  })
})

describe('pairFiles', () => {
  it('matches .session with .json by name, ignoring case, and counts archives and junk', () => {
    const got = pairFiles([
      { name: 'a.session' },
      { name: 'A.JSON' },
      { name: 'b.session' },
      { name: 'pack.zip' },
      { name: 'notes.txt' },
    ])
    expect(got.pairs).toEqual([
      { name: 'a.session', hasJson: true },
      { name: 'b.session', hasJson: false },
    ])
    expect(got.archives).toBe(1)
    expect(got.ignored).toBe(1)
  })
})

describe('accounts list', () => {
  it('shows accounts with status, Premium and @SpamBot result', async () => {
    mockApi({
      'GET /api/v1/accounts': () =>
        page([
          account({ id: 1 }),
          account({ id: 2, first_name: 'Bob', username: 'bob', status: 'dead', is_premium: true, spam_status: 'limited' }),
        ]),
    })
    renderApp(<AccountsPage />)
    expect(await screen.findAllByText(/(^|· )Alice$/)).not.toHaveLength(0)
    expect(screen.getAllByText('Dead session').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Limited').length).toBeGreaterThan(0)
    expect(screen.getAllByLabelText('Premium').length).toBeGreaterThan(0)
  })

  it('shows the country, warns about another login country and filters by country', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () =>
        page([
          account({ id: 1, phone_country: 'UA', login_country: 'Germany', login_country_code: 'DE' }),
          account({ id: 2, first_name: 'Bob', phone_country: 'UA', login_country: 'Ukraine', login_country_code: 'UA' }),
        ]),
      'GET /api/v1/accounts/countries': () => json(200, [{ code: 'UA', accounts: 2 }, { code: null, accounts: 1 }]),
    })
    renderApp(<AccountsPage />)
    await screen.findAllByText(/(^|· )Alice$/)
    const table = screen.getAllByRole('table')[0]
    expect(within(table).getAllByText(/Ukraine/)).toHaveLength(2)
    expect(within(table).getAllByLabelText(/The login country \(Germany\) differs/)).toHaveLength(1) // only Alice
    const filter = screen.getByLabelText('Country')
    await waitFor(() => expect(within(filter).getByText(/Ukraine \(2\)/)).toBeTruthy())
    expect(within(filter).getByText('Unknown (1)')).toBeTruthy()
    await userEvent.selectOptions(filter, 'UA')
    await waitFor(() =>
      expect(calls.some((c) => new URL(c.url).searchParams.get('country') === 'UA')).toBe(true),
    )
  })

  it('explains an empty list', async () => {
    mockApi({ 'GET /api/v1/accounts': () => page([]) })
    renderApp(<AccountsPage />)
    expect(await screen.findByText('No accounts yet')).toBeTruthy()
  })

  it('runs a bulk action for the selected accounts and reports skipped ones', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () => page([account({ id: 1 }), account({ id: 2, first_name: 'Bob' })]),
      'POST /api/v1/accounts/actions': () =>
        json(200, { done: [1], skipped: [{ id: 2, code: 'ACCOUNT_NOT_ACTIVE' }], jobs: [{ id: 1, job_id: 'sc1' }] }),
      'GET /api/v1/jobs': () => json(200, [{ job_id: 'sc1', state: jobState, result: null }]),
    })
    let jobState = 'running'
    renderApp(<AccountsPage />)
    await screen.findAllByText(/(^|· )Alice$/)
    const table = screen.getAllByRole('table')[0]
    await userEvent.click(within(table).getByLabelText('Select all on the page'))
    expect(screen.getByText('Selected: 2')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Check @SpamBot' }))
    // The wait is visible: a bar that says what is going on, and the skipped account is explained at once.
    expect(await screen.findByRole('progressbar', { name: 'Checking with @SpamBot…' })).toBeTruthy()
    expect(screen.getByText('#2: The account is not active.')).toBeTruthy()
    jobState = 'done'
    expect(await screen.findByText('@SpamBot check finished.', {}, { timeout: 4000 })).toBeTruthy() // no reload needed
    const post = calls.find((c) => c.method === 'POST')!
    expect(await post.json()).toEqual({ action: 'spamcheck', ids: [1, 2], log_out: false, replace: false })
  })

  it('ends a pause of the selected accounts and says which were not paused', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () => page([account({ id: 1, status: 'paused', last_error: 'PEER_FLOOD', paused_until: '2099-01-01T00:00:00Z' }), account({ id: 2, first_name: 'Bob' })]),
      'POST /api/v1/accounts/actions': () => json(200, { done: [1], skipped: [{ id: 2, code: 'NOT_PAUSED' }], jobs: [] }),
    })
    renderApp(<AccountsPage />)
    await screen.findAllByText(/(^|· )Alice$/)
    await userEvent.click(within(screen.getAllByRole('table')[0]).getByLabelText('Select all on the page'))
    await userEvent.click(screen.getByRole('button', { name: 'End pause' }))
    const status = await screen.findByRole('status')
    expect(status.textContent).toContain('Pause ended: 1')
    expect(status.textContent).toContain('#2: The account is not paused.')
    expect(await calls.find((c) => c.method === 'POST')!.json()).toEqual({ action: 'resume', ids: [1, 2], log_out: false, replace: false })
  })

  it('sends the search text and filters to the API', async () => {
    const calls = mockApi({ 'GET /api/v1/accounts': () => page([account()]) })
    renderApp(<AccountsPage />)
    await screen.findAllByText(/(^|· )Alice$/)
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'dead')
    await userEvent.type(screen.getByLabelText('Search by name, @username, phone, note'), 'ali')
    await waitFor(() => {
      const last = new URL(calls[calls.length - 1].url).searchParams
      expect(last.get('status')).toBe('dead')
      expect(last.get('q')).toBe('ali')
    })
  })
})

describe('import dialog', () => {
  const file = (name: string) => new File(['x'], name)

  it('previews pairs before uploading', async () => {
    mockApi({})
    renderApp(<ImportDialog open onOpenChange={() => {}} />)
    await userEvent.upload(screen.getByTestId('import-input'), [file('a.session'), file('a.json'), file('b.session')])
    expect(screen.getByText('Sessions found: 2')).toBeTruthy()
    expect(screen.getByText('.json found')).toBeTruthy()
    expect(screen.getByText('no .json')).toBeTruthy()
  })

  it('uploads as multipart with the options and shows progress per file', async () => {
    let polls = 0
    const batch = (items: unknown[], pending: number) => ({
      id: 7,
      created_at: '2026-11-07T10:00:00Z',
      total: items.length,
      pending,
      done: items.filter((i) => (i as { status: string }).status === 'done').length,
      failed: items.filter((i) => (i as { status: string }).status === 'failed').length,
      finished: pending === 0,
      items,
    })
    const item = (id: number, filename: string, status: string, error_code: string | null = null) => ({
      id, filename, has_json: false, status, account_id: null, error_code, error_text: null,
    })
    const calls = mockApi({
      'POST /api/v1/accounts/imports': () => json(201, batch([item(1, 'a.session', 'pending'), item(2, 'b.session', 'pending')], 2)),
      'GET /api/v1/accounts/imports/7': () => {
        polls += 1
        return json(200, batch([item(1, 'a.session', 'done'), item(2, 'b.session', 'failed', 'ACCOUNT_ERROR')], 0))
      },
      'GET /api/v1/accounts': () => page([]),
    })
    renderApp(<ImportDialog open onOpenChange={() => {}} />)
    await userEvent.upload(screen.getByTestId('import-input'), [file('a.session'), file('b.session')])
    await userEvent.click(screen.getByText('Options: api_id and proxy'))
    await userEvent.type(screen.getByLabelText('Own api_id'), '123')
    await userEvent.type(screen.getByLabelText('Own api_hash'), '0123456789abcdef')
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByText('Upload finished.')).toBeTruthy()
    expect(polls).toBeGreaterThan(0)
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(polls).toBeLessThanOrEqual(2) // a finished batch is not polled any more
    expect(screen.getByText('a.session')).toBeTruthy()
    expect(screen.getByText(/Telegram account error/)).toBeTruthy()

    const post = calls.find((c) => c.method === 'POST')!
    expect(post.headers.get('content-type')).toContain('multipart/form-data')
    const form = await post.formData()
    expect(form.getAll('files').map((f) => (f as File).name)).toEqual(['a.session', 'b.session'])
    expect(JSON.parse(form.get('options') as string)).toEqual({ api_id: 123, api_hash: '0123456789abcdef', proxy: null })
  })

  it('shows why an upload was refused', async () => {
    mockApi({ 'POST /api/v1/accounts/imports': () => failure(422, 'BAD_ZIP') })
    renderApp(<ImportDialog open onOpenChange={() => {}} />)
    await userEvent.upload(screen.getByTestId('import-input'), [file('pack.zip')])
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect((await screen.findByRole('alert')).textContent).toBe('The .zip archive is broken.')
  })
})

describe('phone login dialog', () => {
  it('goes phone -> code -> two-step password', async () => {
    let complete = 0
    const calls = mockApi({
      'POST /api/v1/accounts/login/start': () => json(200, { login_id: 'L1' }),
      'POST /api/v1/accounts/login/complete': () => {
        complete += 1
        return complete === 1 ? failure(400, 'PASSWORD_REQUIRED') : json(201, account())
      },
      'GET /api/v1/accounts': () => page([]),
    })
    const onOpenChange = vi.fn()
    renderApp(<LoginDialog open onOpenChange={onOpenChange} />)
    await userEvent.type(screen.getByLabelText('Phone number'), '+380501112233')
    await userEvent.click(screen.getByRole('button', { name: 'Send code' }))
    await userEvent.type(await screen.findByLabelText('Code from Telegram'), '12345')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    // two-step verification is a normal step: no error banner
    await userEvent.type(await screen.findByLabelText('Two-step verification password'), 'secret')
    expect(screen.queryByRole('alert')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))

    const bodies = await Promise.all(calls.filter((c) => c.method === 'POST').map((c) => c.json()))
    expect(bodies[0]).toMatchObject({ phone: '+380501112233' })
    expect(bodies[1]).toEqual({ login_id: 'L1', code: '12345' })
    expect(bodies[2]).toEqual({ login_id: 'L1', password: 'secret' })
  })

  it('shows a wrong code', async () => {
    mockApi({
      'POST /api/v1/accounts/login/start': () => json(200, { login_id: 'L1' }),
      'POST /api/v1/accounts/login/complete': () => failure(400, 'ACCOUNT_ERROR'),
    })
    renderApp(<LoginDialog open onOpenChange={() => {}} />)
    await userEvent.type(screen.getByLabelText('Phone number'), '+380501112233')
    await userEvent.click(screen.getByRole('button', { name: 'Send code' }))
    await userEvent.type(await screen.findByLabelText('Code from Telegram'), '00000')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Telegram account error')
  })
})
