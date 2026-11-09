import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

/** Global tasks of the service owner (ADR-036). */
export type OwnerTask = components['schemas']['OwnerTaskOut']
export type OwnerTaskDetail = components['schemas']['OwnerTaskDetail']
export type OwnerTaskBody = components['schemas']['OwnerTaskIn']
export type OwnerExecutors = components['schemas']['OwnerExecutors']
export type OwnerRun = components['schemas']['OwnerRunOut']
export type OwnerItem = components['schemas']['OwnerItemOut']
export type OwnerItemStatus = components['schemas']['OwnerItemStatus']

const KEY = ['admin', 'owner-tasks']

export function useOwnerTasks() {
  return useQuery({
    queryKey: KEY,
    refetchInterval: 15_000,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/owner-tasks')),
  })
}

export function useOwnerTask(id: number | null, live = true) {
  return useQuery({
    queryKey: [...KEY, id],
    enabled: id !== null,
    refetchInterval: live ? 10_000 : false,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/admin/owner-tasks/{task_id}', { params: { path: { task_id: id as number } } })),
  })
}

export function useRunItems(taskId: number, runId: number | null, status: OwnerItemStatus | '') {
  return useQuery({
    queryKey: [...KEY, taskId, 'runs', runId, status],
    enabled: runId !== null,
    refetchInterval: 10_000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/owner-tasks/{task_id}/runs/{run_id}/items', {
          params: { path: { task_id: taskId, run_id: runId as number }, query: { status: status || undefined } },
        }),
      ),
  })
}

export function useOwnerTaskOptions() {
  return useQuery({
    queryKey: [...KEY, 'options'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/owner-tasks/options')),
  })
}

export function usePreviewExecutors(executors: OwnerExecutors) {
  return useQuery({
    queryKey: [...KEY, 'preview', executors],
    queryFn: async () => unwrap(await api.POST('/api/v1/admin/owner-tasks/executors/preview', { body: executors })),
  })
}

export function useSaveOwnerTask(id: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: OwnerTaskBody) =>
      id === null
        ? unwrap(await api.POST('/api/v1/admin/owner-tasks', { body }))
        : unwrap(await api.PUT('/api/v1/admin/owner-tasks/{task_id}', { params: { path: { task_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export type OwnerTaskAction = 'pause' | 'resume' | 'stop'

export function useOwnerTaskActions(id: number) {
  const client = useQueryClient()
  const path = { params: { path: { task_id: id } } }
  const done = () => client.invalidateQueries({ queryKey: KEY })
  return {
    act: useMutation({
      mutationFn: async (action: OwnerTaskAction) => {
        if (action === 'pause') return unwrap(await api.POST('/api/v1/admin/owner-tasks/{task_id}/pause', path))
        if (action === 'resume') return unwrap(await api.POST('/api/v1/admin/owner-tasks/{task_id}/resume', path))
        return unwrap(await api.POST('/api/v1/admin/owner-tasks/{task_id}/stop', path))
      },
      onSuccess: done,
    }),
    remove: useMutation({
      mutationFn: async () => unwrap(await api.DELETE('/api/v1/admin/owner-tasks/{task_id}', path)),
      onSuccess: done,
    }),
  }
}

export function useStopAll() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/admin/owner-tasks/stop-all')),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
