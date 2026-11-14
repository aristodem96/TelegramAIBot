import { useQuery } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

import type { StatsQuery } from './period'

type Schemas = components['schemas']
export type Overview = Schemas['OverviewOut']
export type Totals = Schemas['Totals']
export type SeriesPoint = Schemas['SeriesPoint']
export type AccountStats = Schemas['AccountStatsOut']
export type AccountDetail = Schemas['AccountStatsDetailOut']
export type ChatStats = Schemas['ChatStatsOut']
export type ChatDetail = Schemas['ChatStatsDetailOut']
export type CampaignStats = Schemas['CampaignStatsOut']
export type CampaignDetail = Schemas['CampaignStatsDetailOut']
export type ErrorGroup = Schemas['ErrorGroup']
export type ErrorSummary = Schemas['ErrorSummaryOut']
export type AccountActivity = Schemas['AccountActivityOut']
export type ActivityPoint = Schemas['ActivityPoint']
export type Incident = Schemas['IncidentOut']
export type ActionAmounts = Schemas['ActionAmounts']
export type ActionKind = keyof ActionAmounts
export type IncidentKind = Incident['kind']
export type Limits = Schemas['LimitsOut']
export type Spread = Schemas['Spread']

const KEY = ['analytics'] as const
const POLL = 30_000
const options = { refetchInterval: POLL, placeholderData: <T,>(previous: T | undefined) => previous }

export function useOverview(filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'overview', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/overview', { params: { query: filters } })),
    ...options,
  })
}

export type AccountListFilters = StatsQuery & {
  status?: Schemas['AccountStatus'][]
  q?: string
  sort?: 'problems' | 'name' | 'sent' | 'success_rate'
  limit: number
  offset: number
}

export function useAccountStats(filters: AccountListFilters) {
  return useQuery({
    queryKey: [...KEY, 'accounts', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/accounts', { params: { query: filters } })),
    ...options,
  })
}

export function useAccountDetail(id: number, filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'account', id, filters],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/analytics/accounts/{account_id}', {
          params: { path: { account_id: id }, query: { date_from: filters.date_from, date_to: filters.date_to } },
        }),
      ),
    ...options,
  })
}

export function useAccountActivity(id: number, filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'activity', id, filters],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/analytics/accounts/{account_id}/activity', {
          params: { path: { account_id: id }, query: { date_from: filters.date_from, date_to: filters.date_to } },
        }),
      ),
    ...options,
  })
}

export function useLimits(filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'limits', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/limits', { params: { query: filters } })),
    ...options,
  })
}

export type ChatListFilters = StatsQuery & {
  type?: Schemas['ChatType'][]
  q?: string
  sort?: 'failed' | 'sent' | 'title'
  limit: number
  offset: number
}

export function useChatStats(filters: ChatListFilters) {
  return useQuery({
    queryKey: [...KEY, 'chats', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/chats', { params: { query: filters } })),
    ...options,
  })
}

export function useChatDetail(id: number, filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'chat', id, filters],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/analytics/chats/{chat_id}', {
          params: { path: { chat_id: id }, query: { date_from: filters.date_from, date_to: filters.date_to } },
        }),
      ),
    ...options,
  })
}

export function useCampaignStats(filters: StatsQuery & { limit: number; offset: number }) {
  return useQuery({
    queryKey: [...KEY, 'campaigns', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/campaigns', { params: { query: filters } })),
    ...options,
  })
}

export function useCampaignDetail(id: number, filters: StatsQuery) {
  return useQuery({
    queryKey: [...KEY, 'campaign', id, filters],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/analytics/campaigns/{campaign_id}', {
          params: { path: { campaign_id: id }, query: { date_from: filters.date_from, date_to: filters.date_to } },
        }),
      ),
    ...options,
  })
}

export function useErrorSummary(filters: StatsQuery & { code?: string }) {
  return useQuery({
    queryKey: [...KEY, 'errors', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/analytics/errors', { params: { query: filters } })),
    ...options,
  })
}
