import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type TelegramCodes = components['schemas']['TelegramCodesOut']
export type Sessions = components['schemas']['SessionsOut']
export type SessionItem = components['schemas']['SessionOut']
export type SessionReset = components['schemas']['SessionResetOut']

/** `own`: the user's account; `owner`: the owner of the service reaches any account through the admin API. */
export type AccessScope = 'own' | 'owner'

const POLL_MS = 1500

async function startCodes(scope: AccessScope, id: number) {
  const path = { params: { path: { account_id: id } } }
  return scope === 'owner'
    ? unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/telegram/codes', path))
    : unwrap(await api.POST('/api/v1/accounts/{account_id}/telegram/codes', path))
}

async function startSessions(scope: AccessScope, id: number) {
  const path = { params: { path: { account_id: id } } }
  return scope === 'owner'
    ? unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/telegram/sessions', path))
    : unwrap(await api.POST('/api/v1/accounts/{account_id}/telegram/sessions', path))
}

async function startReset(scope: AccessScope, id: number, hash: string) {
  const args = { params: { path: { account_id: id } }, body: { hash } }
  return scope === 'owner'
    ? unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/telegram/sessions/reset', args))
    : unwrap(await api.POST('/api/v1/accounts/{account_id}/telegram/sessions/reset', args))
}

/** One worker job: started by `run`, then polled until it is done or failed. */
function useJob<T extends { status: string }, A = void>(
  key: string,
  start: (arg: A) => Promise<T & { id: string }>,
  read: (id: string) => Promise<T>,
) {
  const [resultId, setResultId] = useState<string | null>(null)
  const client = useQueryClient()
  const started = useMutation({
    mutationFn: start,
    onSuccess: (data) => {
      client.setQueryData([key, data.id], data)
      setResultId(data.id)
    },
  })
  const result = useQuery({
    queryKey: [key, resultId],
    enabled: resultId !== null,
    queryFn: () => read(resultId!),
    refetchInterval: (query) => (query.state.data?.status === 'pending' ? POLL_MS : false),
  })
  return {
    run: (arg: A) => started.mutate(arg),
    data: result.data,
    busy: started.isPending || result.data?.status === 'pending',
    error: started.error ?? result.error,
  }
}

export function useTelegramCodes(scope: AccessScope, accountId: number) {
  return useJob<TelegramCodes>(
    `tg-codes-${scope}-${accountId}`,
    () => startCodes(scope, accountId),
    async (id) => unwrap(await api.GET('/api/v1/accounts/telegram/codes/{result_id}', { params: { path: { result_id: id } } })),
  )
}

export function useSessions(scope: AccessScope, accountId: number) {
  return useJob<Sessions>(
    `tg-sessions-${scope}-${accountId}`,
    () => startSessions(scope, accountId),
    async (id) => unwrap(await api.GET('/api/v1/accounts/telegram/sessions/{result_id}', { params: { path: { result_id: id } } })),
  )
}

export function useSessionReset(scope: AccessScope, accountId: number) {
  return useJob<SessionReset, string>(
    `tg-reset-${scope}-${accountId}`,
    (hash) => startReset(scope, accountId, hash),
    async (id) =>
      unwrap(await api.GET('/api/v1/accounts/telegram/session-resets/{result_id}', { params: { path: { result_id: id } } })),
  )
}

/** The end of the account's Premium: `months` from when it appeared, a date, or nothing (unknown). */
export function usePremiumTerm(accountId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: { months?: number; until?: string | null }) =>
      unwrap(await api.PUT('/api/v1/accounts/{account_id}/premium', { params: { path: { account_id: accountId } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: ['accounts'] }),
  })
}
