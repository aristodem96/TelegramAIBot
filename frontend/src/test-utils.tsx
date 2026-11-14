import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'

export const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

export const failure = (status: number, code: string, params: Record<string, unknown> = {}) =>
  json(status, { code, message: code, params })

type Handler = (request: Request) => Response | Promise<Response>

/** Replaces `fetch`: routes are "METHOD /path" (query string ignored). Returns the requests that were made. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: Request[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      calls.push(request.clone())
      const handler = routes[`${request.method} ${new URL(request.url).pathname}`]
      if (!handler) throw new Error(`unexpected ${request.method} ${request.url}`)
      return handler(request)
    }),
  )
  return calls
}

export function renderApp(ui: ReactElement, route = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}

export const account = (over: Record<string, unknown> = {}) => ({
  id: 1,
  tg_user_id: 100,
  phone: '+380501112233',
  username: 'alice',
  first_name: 'Alice',
  is_premium: false,
  status: 'active',
  paused_until: null,
  last_error: null,
  spam_status: 'free',
  spam_until: null,
  spam_checked_at: null,
  premium_since: null,
  premium_until: null,
  phone_country: null,
  login_country: null,
  login_country_code: null,
  login_checked_at: null,
  has_own_api: false,
  has_proxy: false,
  has_backup_session: false,
  backup_created_at: null,
  backup_confirmed: false,
  backup_checked_at: null,
  backup_error: null,
  send_interval_seconds: null,
  max_messages_per_hour: null,
  max_messages_per_day: null,
  max_direct_per_hour: null,
  max_direct_per_day: null,
  max_comments_per_hour: null,
  max_comments_per_day: null,
  chats_count: 3,
  last_connected_at: null,
  chats_synced_at: null,
  created_at: '2026-01-01T00:00:00Z',
  ...over,
})
