import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'
import { updateUser } from '@/auth/store'

type Schemas = components['schemas']
export type ChatLink = Schemas['ChatLinkOut']
export type ChatGroup = Schemas['ChatGroupOut']
export type ChatAccount = Schemas['ChatAccountOut']
export type ActivityCheck = Schemas['ActivityCheckOut']
export type ActivityFilter = 'alive' | 'quiet' | 'dead' | 'unchecked'
export type Folder = Schemas['FolderOut']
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

/** `refetchMs`: the "Folders" tab keeps the list fresh (leaving runs in the background); the filter does not need it. */
export function useFolders(accountIds: number[], refetchMs: number | false = false) {
  return useQuery({
    queryKey: [...KEY, 'folders', accountIds],
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/chats/folders', { params: { query: { account_id: accountIds } } })),
    refetchInterval: refetchMs,
  })
}

export function useLeaveFolders() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['FolderLeaveRequest']) =>
      unwrap(await api.POST('/api/v1/chats/folders/leave', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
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

export type ChatGroupFilters = Omit<ChatFilters, 'limit' | 'offset'> & {
  activity?: ActivityFilter
  alive_from?: number
  min_members?: number
  limit: number
  offset: number
}

/** One row per chat with the user's accounts in it (ADR-039). */
export function useChatGroups(filters: ChatGroupFilters, fast: boolean) {
  return useQuery({
    queryKey: [...KEY, 'grouped', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/chats/grouped', { params: { query: filters } })),
    refetchInterval: fast ? 3000 : 15000,
    placeholderData: (previous) => previous,
  })
}

export function useStartActivityCheck() {
  return useMutation({
    mutationFn: async (chatIds: number[]) =>
      unwrap(await api.POST('/api/v1/chats/activity-check', { body: { chat_ids: chatIds } })),
  })
}

/** The progress of an activity check, polled until it finishes; then the chat lists are refreshed once
 * (not from inside the query itself: invalidating it there would cancel the fetch and loop). */
export function useActivityCheck(id: string | null) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['chat-activity', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/chats/activity-check/{check_id}', { params: { path: { check_id: id as string } } })),
    refetchInterval: (q) => (q.state.data?.finished ? false : 2000),
  })
  const finished = query.data?.finished === true
  useEffect(() => {
    if (finished) void client.invalidateQueries({ queryKey: KEY })
  }, [finished, client])
  return query
}

/** A share link (t.me/addlist/...) of a folder: its account makes it in the background; follow the job. */
export function useCreateFolderLink() {
  return useMutation({
    mutationFn: async (folderId: number) =>
      unwrap(await api.POST('/api/v1/chats/folders/{folder_id}/link', { params: { path: { folder_id: folderId } } })),
  })
}

/** A shared folder's new chats reach the other accounts: the owner refreshes the links, the others join (jobs). */
export function useShareFolderUpdate() {
  return useMutation({
    mutationFn: async (folderId: number) =>
      unwrap(await api.POST('/api/v1/chats/folders/{folder_id}/share-update', { params: { path: { folder_id: folderId } } })),
  })
}
