import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type ActionKind = Schemas['ActionRequest']['action']
export type ImportBatch = Schemas['ImportBatchOut']
export type ProxyInput = Schemas['ProxyIn']
/** Sent as a JSON form field, so the API schema does not list it; mirrors `ImportOptions` of the backend. */
export type ImportOptions = { api_id?: number | null; api_hash?: string | null; proxy?: ProxyInput | null }

export type AccountFilters = {
  status?: Schemas['AccountStatus']
  premium?: boolean
  q?: string
  country?: string
  premium_expiring?: boolean
  sort?: 'id' | 'health'
  limit: number
  offset: number
}

const KEY = ['accounts'] as const

/** The list refreshes itself: background work (sync, @SpamBot, import) finishes without the user asking. */
export function useAccounts(filters: AccountFilters, fast: boolean) {
  return useQuery({
    queryKey: [...KEY, 'list', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/accounts', { params: { query: filters } })),
    refetchInterval: fast ? 3000 : 15000,
    placeholderData: (previous) => previous,
  })
}

/** The user's accounts per phone country, for the filter. */
export function useAccountCountries() {
  return useQuery({
    queryKey: [...KEY, 'countries'],
    queryFn: async () => unwrap(await api.GET('/api/v1/accounts/countries')),
    staleTime: 60_000,
  })
}

export function useAccount(id: number) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    queryFn: async () => unwrap(await api.GET('/api/v1/accounts/{account_id}', { params: { path: { account_id: id } } })),
    refetchInterval: 15000,
  })
}

export function useEvents(id: number, types: Schemas['AccountEventType'][], limit: number, offset: number) {
  return useQuery({
    queryKey: [...KEY, 'events', id, types, limit, offset],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/accounts/{account_id}/events', {
          params: { path: { account_id: id }, query: { type: types.length ? types : undefined, limit, offset } },
        }),
      ),
    placeholderData: (previous) => previous,
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: KEY })
}

export function useAction() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['ActionRequest']) =>
      unwrap(await api.POST('/api/v1/accounts/actions', { body })),
    onSuccess: invalidate,
  })
}

export function useSetLimits() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['LimitsUpdate']) => unwrap(await api.POST('/api/v1/accounts/limits', { body })),
    onSuccess: invalidate,
  })
}

export function useUpdateConnection(id: number) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['AccountUpdate']) =>
      unwrap(await api.PATCH('/api/v1/accounts/{account_id}', { params: { path: { account_id: id } }, body })),
    onSuccess: invalidate,
  })
}

export function useStartImport() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (input: { files: File[]; options: ImportOptions | null }) =>
      unwrap(
        await api.POST('/api/v1/accounts/imports', {
          // The schema calls the files "string[]" (binary); the real body is multipart form data.
          body: { files: input.files as unknown as string[], options: input.options && JSON.stringify(input.options) },
          bodySerializer: (body) => {
            const form = new FormData()
            for (const file of body?.files ?? []) form.append('files', file as unknown as Blob)
            if (body?.options) form.append('options', body.options)
            return form
          },
        }),
      ),
    onSuccess: invalidate,
  })
}

/** The progress of a bulk import, polled until it finishes; then the account lists are refreshed once.
 * The refresh must not touch this query: invalidating it from its own fetch cancelled that fetch, so the dialog kept
 * an old state while the poll restarted without a pause (thousands of requests). */
export function useImportBatch(id: number | null) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: [...KEY, 'import', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/accounts/imports/{batch_id}', { params: { path: { batch_id: id as number } } })),
    refetchInterval: (query) => (query.state.data?.finished ? false : 2000),
  })
  const finished = query.data?.finished === true
  useEffect(() => {
    if (finished) void client.invalidateQueries({ queryKey: KEY, predicate: (q) => q.queryKey[1] !== 'import' })
  }, [finished, client])
  return query
}

export function useStartLogin() {
  return useMutation({
    mutationFn: async (body: Schemas['LoginStart']) => unwrap(await api.POST('/api/v1/accounts/login/start', { body })),
  })
}

export function useCompleteLogin() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['LoginComplete']) =>
      unwrap(await api.POST('/api/v1/accounts/login/complete', { body })),
    onSuccess: invalidate,
  })
}

// ---- photos and privacy of an account (hide the number, forbid calls, clear photos) ----

export function usePrivacy() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['PrivacyRequest']) => unwrap(await api.POST('/api/v1/accounts/privacy', { body })),
    onSuccess: invalidate,
  })
}

export function useClearPhotos() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (ids: number[]) => unwrap(await api.POST('/api/v1/accounts/photos/clear', { body: { ids } })),
    onSuccess: invalidate,
  })
}

// ---- trying a proxy before an account is put behind it ----

export type ProxyCheckResult = Schemas['ProxyCheckOut']

export function useProxyCheck() {
  return useMutation({
    mutationFn: async (body: Schemas['ProxyCheckRequest']) => unwrap(await api.POST('/api/v1/accounts/proxy-check', { body })),
  })
}
