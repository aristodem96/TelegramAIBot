import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { AutoRepliesPage } from './AutoRepliesPage'

const template = (over: Record<string, unknown> = {}) => ({
  id: 1, name: 'Hello', mode: 'text', post_ids: [11], instruction: null, about: null, delay_min_seconds: 60,
  delay_max_seconds: 240, skip_contacts: true, campaigns: 2, replies_24h: 5, created_at: '2026-11-10T10:00:00Z', ...over,
}) // fmt: skip

const post = (id: number, text: string) => ({
  id, title: null, text_preview: text, text_length: text.length, media: [], has_premium_content: false,
  premium_fallback: false, source: 'editor', is_blocked: false, created_at: '2026-11-10T10:00:00Z', updated_at: '2026-11-10T10:00:00Z',
}) // fmt: skip

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('auto-replies page', () => {
  it('lists templates and creates a text one from chosen posts', async () => {
    const calls = mockApi({
      'GET /api/v1/auto-replies/templates': () => json(200, [template(), template({ id: 2, name: 'Sales', mode: 'ai', post_ids: [], instruction: 'Invite to @shop' })]),
      'GET /api/v1/posts': () => json(200, { items: [post(11, 'Details in our channel'), post(12, 'Price list')], total: 2, limit: 30, offset: 0 }),
      'POST /api/v1/auto-replies/templates': () => json(201, template({ id: 3, name: 'New' })),
    })
    renderApp(<AutoRepliesPage />)
    expect(await screen.findByText('Hello')).toBeTruthy()
    expect(screen.getByText('Invite to @shop')).toBeTruthy()
    expect(screen.getAllByText(/after 1–4 min · campaigns: 2 · replies in 24 h: 5/)).toHaveLength(2)

    await userEvent.click(screen.getByRole('button', { name: 'New template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name'), 'New')
    await userEvent.click(await within(dialog).findByLabelText('Price list'))
    await userEvent.clear(within(dialog).getByLabelText('Delay from, min'))
    await userEvent.type(within(dialog).getByLabelText('Delay from, min'), '2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const body = await calls.find((c) => c.method === 'POST')!.json()
    expect(body).toMatchObject({ name: 'New', mode: 'text', post_ids: [12], delay_min_seconds: 120, delay_max_seconds: 240, skip_contacts: true })
  })

  it('creates an AI template with an instruction', async () => {
    const calls = mockApi({
      'GET /api/v1/auto-replies/templates': () => json(200, []),
      'GET /api/v1/posts': () => json(200, { items: [], total: 0, limit: 30, offset: 0 }),
      'POST /api/v1/auto-replies/templates': () => json(201, template({ id: 4, mode: 'ai' })),
    })
    renderApp(<AutoRepliesPage />)
    expect(await screen.findByText(/No templates yet/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'New template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Sales')
    await userEvent.click(within(dialog).getByRole('radio', { name: /AI by instruction/ }))
    await userEvent.type(within(dialog).getByLabelText('Instruction for the AI'), 'Invite to @shop')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(await calls.find((c) => c.method === 'POST')!.json()).toMatchObject({ mode: 'ai', instruction: 'Invite to @shop' })
  })

  it('shows who wrote and what they got, with filters', async () => {
    const row = (over: Record<string, unknown>) => ({
      id: 1, account_id: 3, account_name: 'Alice', template_id: 1, template_name: 'Hello', campaign_id: 9,
      campaign_name: 'Spring', peer_tg_id: '9000000000001', peer_name: 'Ivan', peer_username: 'ivan',
      incoming_text: 'how much?', reply_text: 'Details in our channel', status: 'sent', error_code: null,
      created_at: '2026-11-10T10:00:00Z', ...over,
    }) // fmt: skip
    const calls = mockApi({
      'GET /api/v1/auto-replies/log': () =>
        json(200, { items: [row({}), row({ id: 2, peer_name: 'Olga', peer_username: null, reply_text: null, status: 'failed', error_code: 'USERISBLOCKED' })], total: 2, limit: 50, offset: 0 }),
    })
    renderApp(<AutoRepliesPage />, '/auto-replies?tab=incoming')
    expect(await screen.findByText('Ivan')).toBeTruthy()
    expect(screen.getByRole('link', { name: '@ivan' }).getAttribute('href')).toBe('https://t.me/ivan')
    expect(screen.getAllByText('«how much?»')).toHaveLength(2) // both people asked
    expect(screen.getByText('↳ Details in our channel')).toBeTruthy()
    expect(screen.getByText('the person blocked the account')).toBeTruthy()
    expect(screen.getAllByRole('link', { name: 'Spring' })[0].getAttribute('href')).toBe('/campaigns/9')
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'failed')
    await waitFor(() => expect(calls.some((c) => new URL(c.url).searchParams.get('status') === 'failed')).toBe(true))
  })
})
