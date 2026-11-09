import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

/** The catalog of groups and folders (ADR-031). */
export type CatalogEntry = components['schemas']['CatalogEntryOut']
export type CatalogTab = 'groups' | 'folders'
export type CatalogFilters = { tab: CatalogTab; topic: string; q: string }

export function useCatalog(filters: CatalogFilters, enabled: boolean) {
  return useQuery({
    queryKey: ['catalog', filters],
    enabled,
    placeholderData: (previous) => previous,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/catalog', {
          params: { query: { tab: filters.tab, topic: filters.topic || undefined, q: filters.q || undefined } },
        }),
      ),
  })
}

export function useJoinCatalog() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: components['schemas']['CatalogJoinIn']) => unwrap(await api.POST('/api/v1/catalog/join', { body })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['catalog'] })
      void client.invalidateQueries({ queryKey: ['joining'] })
    },
  })
}

// ---- the administration ----

export type AdminCatalogEntry = components['schemas']['AdminCatalogEntryOut']
export type CatalogState = 'all' | 'published' | 'hidden' | 'needs_check'
const ADMIN_KEY = ['admin', 'catalog']

export function useAdminCatalog(state: CatalogState, q: string) {
  return useQuery({
    queryKey: [...ADMIN_KEY, state, q],
    refetchInterval: 5000, // link checks finish in the background
    placeholderData: (previous) => previous,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/catalog', { params: { query: { state, q: q || undefined } } })),
  })
}

export function useCatalogTopics() {
  return useQuery({
    queryKey: [...ADMIN_KEY, 'topics'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/catalog/topics')),
  })
}

export function useCatalogAdmin() {
  const client = useQueryClient()
  const done = () => client.invalidateQueries({ queryKey: ADMIN_KEY })
  return {
    add: useMutation({
      mutationFn: async (body: components['schemas']['CatalogAddIn']) => unwrap(await api.POST('/api/v1/admin/catalog', { body })),
      onSuccess: done,
    }),
    update: useMutation({
      mutationFn: async ({ id, body }: { id: number; body: components['schemas']['CatalogEntryUpdate'] }) =>
        unwrap(await api.PATCH('/api/v1/admin/catalog/{entry_id}', { params: { path: { entry_id: id } }, body })),
      onSuccess: done,
    }),
    check: useMutation({
      mutationFn: async (ids: number[]) => unwrap(await api.POST('/api/v1/admin/catalog/check', { body: { entry_ids: ids } })),
      onSuccess: done,
    }),
    remove: useMutation({
      mutationFn: async (id: number) => unwrap(await api.DELETE('/api/v1/admin/catalog/{entry_id}', { params: { path: { entry_id: id } } })),
      onSuccess: done,
    }),
  }
}
