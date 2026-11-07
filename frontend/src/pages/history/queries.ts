import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type PublicationRow = Schemas['PublicationRowOut']
export type PublicationStatus = Schemas['PublicationStatus']
export type RetryResult = Schemas['RetryResult']

export type HistoryFilters = {
  campaign_id?: number[]
  account_id?: number[]
  status?: PublicationStatus[]
  error_code?: string
  date_from?: string
  date_to?: string
  premium?: boolean
  q?: string
}

const KEY = ['publications'] as const

/** `fast`: sends were just queued again, so the list refreshes more often while the worker picks them up. */
export function usePublications(
  filters: HistoryFilters & { limit: number; offset: number },
  fast: boolean,
  enabled = true,
) {
  return useQuery({
    enabled,
    queryKey: [...KEY, 'list', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/publications', { params: { query: filters } })),
    refetchInterval: fast ? 3000 : 15000,
    placeholderData: (previous) => previous,
  })
}

/** Counts per status and the error codes seen. `status` / `error_code` are left out: they feed the filters themselves. */
export function usePublicationSummary(filters: Omit<HistoryFilters, 'error_code' | 'status'>) {
  return useQuery({
    queryKey: [...KEY, 'summary', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/publications/summary', { params: { query: filters } })),
    refetchInterval: 15000,
    placeholderData: (previous) => previous,
  })
}

export function useRetry() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (ids: number[]) => unwrap(await api.POST('/api/v1/publications/retry', { body: { ids } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
