import { useQuery } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type Problem = components['schemas']['ProblemOut']
export type ProblemSeverity = components['schemas']['ProblemSeverity']

const KEY = ['problems'] as const

export function useProblems() {
  return useQuery({
    queryKey: [...KEY, 'list'],
    queryFn: async () => unwrap(await api.GET('/api/v1/problems')),
    refetchInterval: 60_000,
  })
}

/** Counts by severity for the badge in the menu. */
export function useProblemSummary() {
  return useQuery({
    queryKey: [...KEY, 'summary'],
    queryFn: async () => unwrap(await api.GET('/api/v1/problems/summary')),
    refetchInterval: 60_000,
    retry: false,
  })
}
