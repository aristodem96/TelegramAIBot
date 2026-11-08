import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { StopWordsPage } from './StopWordsPage'

const word = (over: Record<string, unknown> = {}) => ({
  id: 1, kind: 'word', pattern: 'casino', note: 'gambling', created_by: 2, created_by_email: 'admin@x.io', created_at: '2026-11-08T10:00:00Z', ...over,
}) // fmt: skip

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('stop words page', () => {
  it('lists the words and domains', async () => {
    mockApi({ 'GET /api/v1/admin/stop-words': () => json(200, [word(), word({ id: 2, kind: 'domain', pattern: 'scam.io', note: null })]) })
    renderApp(<StopWordsPage />)
    expect(await screen.findByText('casino')).toBeTruthy()
    expect(screen.getByText('scam.io')).toBeTruthy()
    expect(screen.getByText('gambling')).toBeTruthy()
    expect(screen.getByText('Domain', { selector: 'span' })).toBeTruthy()
  })

  it('adds a domain and shows the server error for a duplicate', async () => {
    let list = [word()]
    const calls = mockApi({
      'GET /api/v1/admin/stop-words': () => json(200, list),
      'POST /api/v1/admin/stop-words': async (r) => {
        const body = await r.json()
        if (body.pattern === 'casino') return failure(409, 'STOP_WORD_EXISTS')
        list = [word({ id: 2, kind: body.kind, pattern: body.pattern, note: body.note }), ...list]
        return json(201, list[0])
      },
    })
    renderApp(<StopWordsPage />)
    await screen.findByText('gambling')
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'domain')
    await userEvent.type(screen.getByLabelText('Value'), 'scam.io')
    await userEvent.type(screen.getByLabelText('Note'), 'phishing')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText('scam.io')).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')
    expect(await post?.json()).toEqual({ kind: 'domain', pattern: 'scam.io', note: 'phishing' })

    await userEvent.selectOptions(screen.getByLabelText('Type'), 'word')
    await userEvent.type(screen.getByLabelText('Value'), 'casino')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText('This stop word is already in the list.')).toBeTruthy()
  })

  it('removes a word after a confirmation', async () => {
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    const calls = mockApi({
      'GET /api/v1/admin/stop-words': () => json(200, [word()]),
      'DELETE /api/v1/admin/stop-words/1': () => new Response(null, { status: 204 }),
    })
    renderApp(<StopWordsPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Remove “casino”' }))
    expect(confirm).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('tries a text against the list', async () => {
    mockApi({
      'GET /api/v1/admin/stop-words': () => json(200, [word()]),
      'POST /api/v1/admin/stop-words/test': async (r) => {
        const { html } = await r.json()
        return json(200, { hit: html.includes('casino') ? { kind: 'word', pattern: 'casino' } : null })
      },
    })
    renderApp(<StopWordsPage />)
    await screen.findByText('gambling')
    const box = screen.getByLabelText('Check a text')
    await userEvent.type(box, 'Play casino')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Found: “casino”. Such a post will not pass.')).toBeTruthy()
    await userEvent.clear(box)
    await userEvent.type(box, 'Coffee')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('No forbidden words.')).toBeTruthy()
  })
})
