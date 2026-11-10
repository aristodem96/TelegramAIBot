import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type AutoReplyTemplate = Schemas['AutoReplyTemplateOut']
export type AutoReplyTemplateIn = Schemas['AutoReplyTemplateIn']
export type AutoReplyRow = Schemas['AutoReplyOut']
export type AutoReplyStatus = Schemas['AutoReplyStatus']

const KEY = ['auto-replies'] as const

export function useAutoReplyTemplates() {
  return useQuery({
    queryKey: [...KEY, 'templates'],
    queryFn: async () => unwrap(await api.GET('/api/v1/auto-replies/templates')),
  })
}

export function useSaveAutoReplyTemplate(id: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: AutoReplyTemplateIn) =>
      id === null
        ? unwrap(await api.POST('/api/v1/auto-replies/templates', { body }))
        : unwrap(await api.PATCH('/api/v1/auto-replies/templates/{template_id}', { params: { path: { template_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function useDeleteAutoReplyTemplate() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.DELETE('/api/v1/auto-replies/templates/{template_id}', { params: { path: { template_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export type LogFilters = { status?: AutoReplyStatus; q?: string; limit: number; offset: number }

export function useAutoReplyLog(filters: LogFilters) {
  return useQuery({
    queryKey: [...KEY, 'log', filters],
    placeholderData: keepPreviousData,
    refetchInterval: 30_000,
    queryFn: async () => unwrap(await api.GET('/api/v1/auto-replies/log', { params: { query: filters } })),
  })
}
