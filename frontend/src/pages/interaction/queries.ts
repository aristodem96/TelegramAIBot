import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Group = Schemas['GroupOut']
export type GroupDetail = Schemas['GroupDetail']
export type Member = Schemas['MemberOut']
export type Intensity = Schemas['InteractionIntensity']
export type GroupStatus = Schemas['InteractionGroupStatus']
export type Dialog = Schemas['DialogOut']
export type PersonaOut = Schemas['PersonaOut']
export type PersonaUpdate = Schemas['PersonaUpdate']
export type GroupCreate = Schemas['GroupCreate']
export type GroupUpdate = Schemas['GroupUpdate']

const KEY = ['interaction'] as const

export function useGroups(limit: number, offset: number) {
  return useQuery({
    queryKey: [...KEY, 'list', limit, offset],
    queryFn: async () => unwrap(await api.GET('/api/v1/interaction/groups', { params: { query: { limit, offset } } })),
    refetchInterval: 15000,
    placeholderData: (previous) => previous,
  })
}

export function useGroup(id: number) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    queryFn: async () => unwrap(await api.GET('/api/v1/interaction/groups/{group_id}', { params: { path: { group_id: id } } })),
    refetchInterval: 15000,
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: KEY })
}

export function useCreateGroup() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: GroupCreate) => unwrap(await api.POST('/api/v1/interaction/groups', { body })),
    onSuccess: invalidate,
  })
}

export function useUpdateGroup(id: number) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: GroupUpdate) =>
      unwrap(await api.PATCH('/api/v1/interaction/groups/{group_id}', { params: { path: { group_id: id } }, body })),
    onSuccess: invalidate,
  })
}

export type GroupAction = 'start' | 'pause' | 'stop'

/** Start / pause / stop one group (also from the list, so the id is an argument). */
export function useGroupAction() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (input: { id: number; action: GroupAction }) => {
      const params = { params: { path: { group_id: input.id } } }
      if (input.action === 'start') return unwrap(await api.POST('/api/v1/interaction/groups/{group_id}/start', params))
      if (input.action === 'pause') return unwrap(await api.POST('/api/v1/interaction/groups/{group_id}/pause', params))
      return unwrap(await api.POST('/api/v1/interaction/groups/{group_id}/stop', params))
    },
    onSuccess: invalidate,
  })
}

export function useDeleteGroup() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.DELETE('/api/v1/interaction/groups/{group_id}', { params: { path: { group_id: id } } })),
    onSuccess: invalidate,
  })
}

export function useAddMembers(id: number) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (accountIds: number[]) =>
      unwrap(
        await api.POST('/api/v1/interaction/groups/{group_id}/members', {
          params: { path: { group_id: id } },
          body: { account_ids: accountIds },
        }),
      ),
    onSuccess: invalidate,
  })
}

export function useRemoveMember(id: number) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (accountId: number) =>
      unwrap(
        await api.DELETE('/api/v1/interaction/groups/{group_id}/members/{account_id}', {
          params: { path: { group_id: id, account_id: accountId } },
        }),
      ),
    onSuccess: invalidate,
  })
}

export function usePersona(accountId: number, enabled = true) {
  return useQuery({
    queryKey: [...KEY, 'persona', accountId],
    enabled,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/interaction/personas/{account_id}', { params: { path: { account_id: accountId } } })),
  })
}

export function useSavePersona(accountId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: PersonaUpdate) =>
      unwrap(await api.PATCH('/api/v1/interaction/personas/{account_id}', { params: { path: { account_id: accountId } }, body })),
    onSuccess: (persona) => {
      client.setQueryData([...KEY, 'persona', accountId], persona)
      return client.invalidateQueries({ queryKey: [...KEY, 'one'] })
    },
  })
}

export function useGeneratePersona(accountId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (hint: string) =>
      unwrap(
        await api.POST('/api/v1/interaction/personas/{account_id}/generate', {
          params: { path: { account_id: accountId } },
          body: { hint: hint.trim() || null },
        }),
      ),
    onSuccess: (persona) => {
      client.setQueryData([...KEY, 'persona', accountId], persona)
      return client.invalidateQueries({ queryKey: [...KEY, 'one'] })
    },
  })
}

export function useDialogs(groupId: number, accountId: number | null, status: 'active' | 'closed' | '', limit: number, offset: number) {
  return useQuery({
    queryKey: [...KEY, 'dialogs', groupId, accountId, status, limit, offset],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/interaction/groups/{group_id}/dialogs', {
          params: {
            path: { group_id: groupId },
            query: { account_id: accountId ?? undefined, status: status || undefined, limit, offset },
          },
        }),
      ),
    refetchInterval: 20000,
    placeholderData: (previous) => previous,
  })
}

export function useDialog(id: number, enabled: boolean) {
  return useQuery({
    queryKey: [...KEY, 'dialog', id],
    enabled,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/interaction/dialogs/{dialog_id}', { params: { path: { dialog_id: id } } })),
    refetchInterval: 20000,
  })
}
