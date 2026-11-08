import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { CampaignChatPage } from './CampaignChatPage'

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

const at = '2026-11-09T10:00:00Z'
const chat = (over: Record<string, unknown> = {}) => ({
  id: 7, title: 'Cars', turns: 1, max_turns: 30, campaign_ids: [5], pending_start_campaign_id: 5,
  created_at: at, updated_at: at,
  items: [
    { kind: 'user', text: 'Post Sale to car groups', at },
    { kind: 'campaign', campaign_id: 5, at },
    { kind: 'confirm_start', campaign_id: 5, at },
    { kind: 'assistant', text: 'Draft “Cars” is ready. Are you sure?', at },
  ],
  ...over,
}) // fmt: skip
const campaign = { id: 5, name: 'Cars', status: 'draft', accounts_count: 1, targets_count: 2, posts_count: 1, schedule_type: 'once' }

function page(route: string) {
  return renderApp(
    <Routes>
      <Route path="/campaigns/ai" element={<CampaignChatPage />} />
      <Route path="/campaigns/ai/:chatId" element={<CampaignChatPage />} />
    </Routes>,
    route,
  )
}

describe('AI campaign chat', () => {
  it('starts a chat, shows the draft card and answers the start question with a button', async () => {
    const calls = mockApi({
      'GET /api/v1/ai/chats': () => json(200, []),
      'POST /api/v1/ai/chats': () => json(201, chat()),
      'GET /api/v1/ai/chats/7': () => json(200, chat()),
      'GET /api/v1/campaigns/5': () => json(200, campaign),
      'POST /api/v1/ai/chats/7/messages': () => json(200, chat({ turns: 2, pending_start_campaign_id: null })),
    })
    page('/campaigns/ai')
    expect(screen.getByText('Describe the campaign you need')).toBeTruthy()
    await userEvent.type(screen.getByLabelText(/Write a message/), 'Post Sale to car groups{Enter}')
    expect(await screen.findByText('Draft “Cars” is ready. Are you sure?')).toBeTruthy()
    const sent = calls.find((c) => c.method === 'POST' && c.url.endsWith('/api/v1/ai/chats'))!
    expect(await sent.json()).toEqual({ text: 'Post Sale to car groups', language: 'en' })
    expect(await screen.findByText('Accounts: 1 · groups: 2 · posts: 1 · Once')).toBeTruthy()
    expect(screen.getByText('Start the campaign “Cars”? Are you sure?')).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: 'Yes, start it' }))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/ai/chats/7/messages'))).toBe(true))
    const answer = calls.find((c) => c.url.endsWith('/ai/chats/7/messages'))!
    expect((await answer.json()).text).toBe('Yes, start it')
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Yes, start it' })).toBeNull()) // answered
  })

  it('gives the text back when the AI fails', async () => {
    mockApi({
      'GET /api/v1/ai/chats': () => json(200, []),
      'POST /api/v1/ai/chats': () => failure(400, 'AI_UNAVAILABLE'),
    })
    page('/campaigns/ai')
    await userEvent.type(screen.getByLabelText(/Write a message/), 'hello{Enter}')
    expect(await screen.findByText(/AI is temporarily unavailable|unavailable/i)).toBeTruthy()
    expect((screen.getByLabelText(/Write a message/) as HTMLTextAreaElement).value).toBe('hello')
  })

  it('stops at the message limit', async () => {
    mockApi({
      'GET /api/v1/ai/chats': () => json(200, [{ id: 7, title: 'Cars', turns: 30, campaign_ids: [], updated_at: at }]),
      'GET /api/v1/ai/chats/7': () => json(200, chat({ turns: 30, items: [{ kind: 'assistant', text: 'Hi', at }], pending_start_campaign_id: null })),
    })
    page('/campaigns/ai/7')
    expect(await screen.findByText(/reached its message limit/)).toBeTruthy()
    expect(screen.queryByLabelText(/Write a message/)).toBeNull()
  })
})
