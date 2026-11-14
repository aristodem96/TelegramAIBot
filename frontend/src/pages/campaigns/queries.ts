import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Campaign = Schemas['CampaignOut']
export type CampaignDetail = Schemas['CampaignDetailOut']
export type CampaignStatus = Schemas['CampaignStatus']
export type ChatOption = Schemas['ChatOptionOut']
export type TargetMode = Schemas['TargetMode']
export type AiPost = Schemas['AiPostOut']
export type CampaignPayload = Schemas['CampaignCreate']
export type ScheduleCheckBody = Schemas['ScheduleCheckIn']
export type ScheduleCheck = Schemas['ScheduleCheckOut']

const KEY = ['campaigns'] as const

export type CampaignFilters = { status?: CampaignStatus; q?: string; limit: number; offset: number }

/** Active campaigns change on their own (runs, sends): the list refreshes while one is running. */
export function useCampaigns(filters: CampaignFilters) {
  return useQuery({
    queryKey: [...KEY, 'list', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/campaigns', { params: { query: filters } })),
    refetchInterval: (query) => (query.state.data?.items.some((c) => c.status === 'active') ? 15000 : 60000),
    placeholderData: (previous) => previous,
  })
}

export function useCampaign(id: number | null) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/campaigns/{campaign_id}', { params: { path: { campaign_id: id as number } } })),
    refetchInterval: (query) => (query.state.data?.status === 'active' ? 15000 : false),
  })
}

export function useSaveCampaign(id: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: CampaignPayload) =>
      id === null
        ? unwrap(await api.POST('/api/v1/campaigns', { body }))
        : unwrap(await api.PATCH('/api/v1/campaigns/{campaign_id}', { params: { path: { campaign_id: id } }, body })),
    onSuccess: (campaign) => {
      client.setQueryData([...KEY, 'one', campaign.id], campaign)
      void client.invalidateQueries({ queryKey: [...KEY, 'list'] })
    },
  })
}

export type ControlAction = 'start' | 'pause' | 'stop'

export function useControl() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { id: number; action: ControlAction }) => {
      const params = { params: { path: { campaign_id: input.id } } }
      switch (input.action) {
        case 'start':
          return unwrap(await api.POST('/api/v1/campaigns/{campaign_id}/start', params))
        case 'pause':
          return unwrap(await api.POST('/api/v1/campaigns/{campaign_id}/pause', params))
        case 'stop':
          return unwrap(await api.POST('/api/v1/campaigns/{campaign_id}/stop', params))
      }
    },
    onSuccess: (result) => {
      client.setQueryData([...KEY, 'one', result.campaign.id], result.campaign)
      void client.invalidateQueries({ queryKey: [...KEY, 'list'] })
    },
  })
}

export function useDeleteCampaign() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.DELETE('/api/v1/campaigns/{campaign_id}', { params: { path: { campaign_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

// ---- chats to choose targets from ----

export type ChatOptionFilters = {
  account_id: number[]
  mode: TargetMode
  folder_id?: number
  q?: string
  limit: number
  offset: number
}

export function useChatOptions(filters: ChatOptionFilters, enabled = true) {
  return useQuery({
    queryKey: [...KEY, 'chat-options', filters],
    enabled: enabled && filters.account_id.length > 0,
    queryFn: async () => unwrap(await api.GET('/api/v1/campaigns/chat-options', { params: { query: filters } })),
    placeholderData: (previous) => previous,
  })
}

export function useAllChatOptions() {
  return useMutation({
    mutationFn: async (filters: Omit<ChatOptionFilters, 'limit' | 'offset'>) =>
      unwrap(await api.GET('/api/v1/campaigns/chat-options/all', { params: { query: filters } })),
  })
}

// ---- AI posts of a campaign ----

export function useAiPosts(id: number, review: Schemas['PostReview'], limit = 20) {
  return useQuery({
    queryKey: [...KEY, 'ai-posts', id, review, limit],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/campaigns/{campaign_id}/ai-posts', {
          params: { path: { campaign_id: id }, query: { review, limit } },
        }),
      ),
  })
}

export function useReviewAiPosts(id: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['ReviewIn']) =>
      unwrap(await api.POST('/api/v1/campaigns/{campaign_id}/ai-posts/review', { params: { path: { campaign_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function useGenerateAiPosts(id: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(await api.POST('/api/v1/campaigns/{campaign_id}/ai-posts/generate', { params: { path: { campaign_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

/** Does the schedule leave the accounts enough time between runs? Asked while the form is filled in (not saved). */
export function useScheduleCheck(body: ScheduleCheckBody | null) {
  const key = body === null ? null : JSON.stringify(body)
  const [settled, setSettled] = useState(key)
  useEffect(() => {
    const id = setTimeout(() => setSettled(key), 400)
    return () => clearTimeout(id)
  }, [key])
  return useQuery({
    queryKey: [...KEY, 'schedule-check', settled],
    enabled: settled !== null,
    queryFn: async () => unwrap(await api.POST('/api/v1/campaigns/schedule-check', { body: JSON.parse(settled as string) })),
    placeholderData: (previous) => previous,
    staleTime: 10_000,
  })
}

// ---- private messages: the list of people (ADR-044) ----

export type RecipientStatus = Schemas['RecipientStatus']
export type RecipientCounts = Schemas['RecipientCountsOut']
export type RecipientsAdded = Schemas['RecipientsAddOut']

const RECIPIENTS = (id: number) => [...KEY, 'recipients', id] as const

export function useRecipientCounts(id: number, active: boolean) {
  return useQuery({
    queryKey: [...RECIPIENTS(id), 'counts'],
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/campaigns/{campaign_id}/recipients/counts', { params: { path: { campaign_id: id } } })),
    refetchInterval: active ? 15000 : false,
  })
}

export function useRecipients(id: number, status: RecipientStatus | undefined, limit: number, offset: number, active: boolean) {
  return useQuery({
    queryKey: [...RECIPIENTS(id), 'list', status ?? 'all', limit, offset],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/campaigns/{campaign_id}/recipients', {
          params: { path: { campaign_id: id }, query: { status, limit, offset } },
        }),
      ),
    placeholderData: (previous) => previous,
    refetchInterval: active ? 15000 : false,
  })
}

/** Adds the pasted people; a list that was kept changes the campaign's own counter too. */
export function useAddRecipients() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, text }: { id: number; text: string }) =>
      unwrap(
        await api.POST('/api/v1/campaigns/{campaign_id}/recipients', {
          params: { path: { campaign_id: id } },
          body: { text },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function useClearRecipients(id: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(await api.DELETE('/api/v1/campaigns/{campaign_id}/recipients', { params: { path: { campaign_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
