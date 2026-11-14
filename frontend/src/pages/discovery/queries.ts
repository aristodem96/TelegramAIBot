import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Search = Schemas['SearchOut']
export type Candidate = Schemas['CandidateOut']
export type Collection = Schemas['CollectionOut']
export type DiscoveryLimits = Schemas['DiscoveryLimitsOut']

const KEY = ['discovery'] as const

export function useDiscoveryLimits() {
  return useQuery({
    queryKey: [...KEY, 'limits'],
    queryFn: async () => unwrap(await api.GET('/api/v1/discovery/limits')),
  })
}

export function useStartSearch() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['SearchCreate']) => unwrap(await api.POST('/api/v1/discovery/searches', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'limits'] }),
  })
}

/** A search, polled until it ends (the worker needs minutes); its candidates arrive with the finished search. */
export function useSearch(id: number | null) {
  return useQuery({
    queryKey: [...KEY, 'search', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/discovery/searches/{search_id}', { params: { path: { search_id: id as number } } })),
    refetchInterval: (q) => (q.state.data && ['done', 'failed'].includes(q.state.data.status) ? false : 2000),
  })
}

export function useRecentSearches() {
  return useQuery({
    queryKey: [...KEY, 'searches'],
    queryFn: async () => unwrap(await api.GET('/api/v1/discovery/searches')),
  })
}

export function useCreateCollection() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['CollectionCreate']) =>
      unwrap(await api.POST('/api/v1/discovery/collections', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'collections'] }),
  })
}

/** The user's collections; they refresh while one is still being built. */
export function useCollections() {
  return useQuery({
    queryKey: [...KEY, 'collections'],
    queryFn: async () => unwrap(await api.GET('/api/v1/discovery/collections')),
    refetchInterval: (q) => (q.state.data?.some((c) => ['joining', 'building', 'sharing'].includes(c.status)) ? 5000 : 30000),
  })
}

/** For admins (9.31e): the found groups / the folder links of a collection go into the catalog as hidden entries. */
export function useAddToCatalog() {
  const client = useQueryClient()
  const done = () => client.invalidateQueries({ queryKey: ['admin', 'catalog'] })
  return {
    fromSearch: useMutation({
      mutationFn: async (body: Schemas['CatalogFromSearchIn']) =>
        unwrap(await api.POST('/api/v1/admin/catalog/from-search', { body })),
      onSuccess: done,
    }),
    fromCollection: useMutation({
      mutationFn: async (body: Schemas['CatalogFromCollectionIn']) =>
        unwrap(await api.POST('/api/v1/admin/catalog/from-collection', { body })),
      onSuccess: done,
    }),
  }
}
