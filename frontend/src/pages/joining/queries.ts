import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Preview = Schemas['PreviewOut']
export type PreviewItem = Schemas['PreviewItemOut']
export type JoinTask = Schemas['TaskOut']
export type JoinItem = Schemas['JoinItemOut']
export type JoinItemStatus = Schemas['JoinItemStatus']

const KEY = ['joining'] as const

export function useStartPreview() {
  return useMutation({
    mutationFn: async (body: Schemas['PreviewRequest']) => unwrap(await api.POST('/api/v1/joining/previews', { body })),
  })
}

/** The worker checks the links one by one: poll until it is finished (the result lives in Redis for 15 minutes). */
export function usePreview(id: string | null) {
  return useQuery({
    queryKey: [...KEY, 'preview', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/joining/previews/{preview_id}', { params: { path: { preview_id: id as string } } })),
    refetchInterval: (query) => (query.state.data?.finished ? false : 1500),
  })
}

export function useCreateTask() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['TaskCreate']) => unwrap(await api.POST('/api/v1/joining/tasks', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'tasks'] }),
  })
}

export function useTasks(limit: number, offset: number) {
  return useQuery({
    queryKey: [...KEY, 'tasks', limit, offset],
    queryFn: async () => unwrap(await api.GET('/api/v1/joining/tasks', { params: { query: { limit, offset } } })),
    // Active tasks move on their own: watch them closely, idle ones rarely.
    refetchInterval: (query) => (query.state.data?.items.some((t) => t.status === 'active') ? 4000 : 30000),
    placeholderData: (previous) => previous,
  })
}

export function useTaskItems(taskId: number, status: JoinItemStatus | '', limit: number, offset: number, live: boolean) {
  return useQuery({
    queryKey: [...KEY, 'items', taskId, status, limit, offset],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/joining/tasks/{task_id}/items', {
          params: { path: { task_id: taskId }, query: { status: status ? [status] : undefined, limit, offset } },
        }),
      ),
    refetchInterval: live ? 4000 : false,
    placeholderData: (previous) => previous,
  })
}

export function useCancelTask() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (taskId: number) =>
      unwrap(await api.POST('/api/v1/joining/tasks/{task_id}/cancel', { params: { path: { task_id: taskId } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
