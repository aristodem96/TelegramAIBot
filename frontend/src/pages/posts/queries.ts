import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Post = Schemas['PostOut']
export type PostDetail = Schemas['PostDetailOut']
export type PostMedia = Schemas['PostMediaOut']
export type Media = Schemas['MediaOut']
export type MediaKind = Media['kind']
export type Issue = Schemas['IssueOut']
export type DraftReport = Schemas['DraftReport']
export type Draft = Schemas['DraftIn']
export type ValidationVerdict = Schemas['ValidationOut']

const KEY = ['posts'] as const
const MEDIA_KEY = ['media'] as const

// ---- posts ----

export type PostFilters = {
  q?: string
  source?: Schemas['PostSource']
  has_media?: boolean
  premium?: boolean
  limit: number
  offset: number
}

export function usePosts(filters: PostFilters) {
  return useQuery({
    queryKey: [...KEY, 'list', filters],
    queryFn: async () => unwrap(await api.GET('/api/v1/posts', { params: { query: filters } })),
    placeholderData: (previous) => previous,
  })
}

export function usePost(id: number | null) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    enabled: id !== null,
    queryFn: async () => unwrap(await api.GET('/api/v1/posts/{post_id}', { params: { path: { post_id: id as number } } })),
  })
}

export function useSavePost(id: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['PostCreate']) =>
      id === null
        ? unwrap(await api.POST('/api/v1/posts', { body }))
        : unwrap(await api.PATCH('/api/v1/posts/{post_id}', { params: { path: { post_id: id } }, body })),
    onSuccess: (post) => {
      client.setQueryData([...KEY, 'one', post.id], post)
      void client.invalidateQueries({ queryKey: [...KEY, 'list'] })
    },
  })
}

export function useDeletePost() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { id: number; withHistory: boolean }) =>
      unwrap(
        await api.DELETE('/api/v1/posts/{post_id}', {
          params: { path: { post_id: input.id }, query: { with_history: input.withHistory } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

/** The live check while typing: parsed text and the verdict for accounts without and with Premium. */
export function useDraftReport(draft: Draft, enabled: boolean) {
  return useQuery({
    queryKey: [...KEY, 'draft', draft.html, draft.media_ids, draft.premium_fallback],
    enabled,
    queryFn: async () => unwrap(await api.POST('/api/v1/posts/validate', { body: draft })),
    placeholderData: (previous) => previous,
    staleTime: 60_000,
  })
}

export function useEmoji() {
  return useQuery({
    queryKey: [...KEY, 'emoji'],
    queryFn: async () => unwrap(await api.GET('/api/v1/posts/emoji')),
  })
}

export function useCheckPost(id: number) {
  return useMutation({
    mutationFn: async (body: Schemas['CheckIn']) =>
      unwrap(await api.POST('/api/v1/posts/{post_id}/check', { params: { path: { post_id: id } }, body })),
  })
}

export function useSendPost(id: number) {
  return useMutation({
    mutationFn: async (body: Schemas['SendIn']) =>
      unwrap(await api.POST('/api/v1/posts/{post_id}/send', { params: { path: { post_id: id } }, body })),
  })
}

/** A publication is followed until the worker has sent it, failed it or given up. */
export function usePublication(id: number | null) {
  return useQuery({
    queryKey: ['publications', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/publications/{publication_id}', { params: { path: { publication_id: id as number } } })),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'pending' || status === 'retry' ? 2000 : false
    },
  })
}

// ---- media ----

export type MediaFilters = { kind?: MediaKind[]; q?: string; limit: number; offset: number }

export function useMediaList(filters: MediaFilters, enabled = true) {
  return useQuery({
    queryKey: [...MEDIA_KEY, 'list', filters],
    enabled,
    queryFn: async () => unwrap(await api.GET('/api/v1/media', { params: { query: filters } })),
    placeholderData: (previous) => previous,
  })
}

export function useUploadMedia() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { files: File[]; asDocument: boolean }) =>
      unwrap(
        await api.POST('/api/v1/media', {
          // The schema calls the files "string[]" (binary); the real body is multipart form data.
          body: { files: input.files as unknown as string[], as_document: input.asDocument },
          bodySerializer: (body) => {
            const form = new FormData()
            for (const file of body?.files ?? []) form.append('files', file as unknown as Blob)
            form.append('as_document', String(Boolean(body?.as_document)))
            return form
          },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: MEDIA_KEY }),
  })
}

export function useDeleteMedia() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.DELETE('/api/v1/media/{media_id}', { params: { path: { media_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: MEDIA_KEY }),
  })
}

/** The picture of a library file. The API wants the access token, so an <img src> cannot fetch it: load it as a blob. */
export function useMediaPreview(id: number, enabled: boolean) {
  return useQuery({
    queryKey: [...MEDIA_KEY, 'blob', id],
    enabled,
    staleTime: Infinity,
    gcTime: 10 * 60_000,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/media/{media_id}/file', {
        params: { path: { media_id: id } },
        parseAs: 'blob',
      })
      if (error !== undefined || !data) throw new Error(`HTTP ${response.status}`)
      return URL.createObjectURL(data as Blob)
    },
  })
}

// ---- Saved Messages ----

export function useStartSavedList() {
  return useMutation({
    mutationFn: async (accountId: number) =>
      unwrap(await api.POST('/api/v1/saved/lists', { body: { account_id: accountId } })),
  })
}

export function useSavedList(id: string | null) {
  return useQuery({
    queryKey: [...KEY, 'saved-list', id],
    enabled: id !== null,
    queryFn: async () => unwrap(await api.GET('/api/v1/saved/lists/{result_id}', { params: { path: { result_id: id as string } } })),
    refetchInterval: (query) => (query.state.data?.status === 'pending' ? 1500 : false),
  })
}

export function useStartSavedImport() {
  return useMutation({
    mutationFn: async (body: Schemas['SavedImportIn']) => unwrap(await api.POST('/api/v1/saved/imports', { body })),
  })
}

export function useSavedImport(id: string | null) {
  const client = useQueryClient()
  return useQuery({
    queryKey: [...KEY, 'saved-import', id],
    enabled: id !== null,
    queryFn: async () => {
      const result = unwrap(
        await api.GET('/api/v1/saved/imports/{result_id}', { params: { path: { result_id: id as string } } }),
      )
      if (result.status === 'done') {
        void client.invalidateQueries({ queryKey: [...KEY, 'list'] })
        void client.invalidateQueries({ queryKey: MEDIA_KEY })
      }
      return result
    },
    refetchInterval: (query) => (query.state.data?.status === 'pending' ? 1500 : false),
  })
}
