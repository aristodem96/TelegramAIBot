import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'
import { updateUser } from '@/auth/store'

type Schemas = components['schemas']
export type ChatLink = Schemas['ChatLinkOut']
export type ChatActionKind = Schemas['ChatActionRequest']['action']
export type ChatState = 'active' | 'excluded' | 'problem' | 'left'

export type ChatFilters = {
  account_id?: number[]
  type?: Schemas['ChatType'][]
  folder_id?: number
  state?: ChatState
  can_write?: boolean
  q?: string
  limit: number
  offset: number
}

const KEY = ['chats'] as const

/** `fast`: a background action (leaving groups) is running, so the list refreshes more often for a while. */
export function useChats(filters: ChatFilters, fast: boolean) {
  return useQuery({
    queryKey: [...KEY, 'list', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/chats', { params: { query: filters } })),
    refetchInterval: fast ? 3000 : 15000,
    placeholderData: (previous) => previous,
  })
}

export function useFolders(accountIds: number[]) {
  return useQuery({
    queryKey: [...KEY, 'folders', accountIds],
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/chats/folders', { params: { query: { account_id: accountIds } } })),
  })
}

export function useChatAction() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['ChatActionRequest']) =>
      unwrap(await api.POST('/api/v1/chats/actions', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function useAutoLeave() {
  return useMutation({
    mutationFn: async (enabled: boolean) =>
      unwrap(await api.PATCH('/api/v1/me', { body: { auto_leave_forbidden_chats: enabled } })),
    onSuccess: (user) => updateUser(user),
  })
}
