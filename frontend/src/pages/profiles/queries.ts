import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Batch = Schemas['BatchOut']
export type BatchDetail = Schemas['BatchDetail']
export type BatchItem = Schemas['ItemOut']
export type BatchStatus = Schemas['ProfileBatchStatus']
export type ItemStatus = Schemas['ProfileItemStatus']
export type ItemProblem = Schemas['ItemProblemOut']
export type ItemUpdate = Schemas['ItemUpdate']
export type AiProfile = Schemas['AiProfileIn']

const KEY = ['profiles'] as const

export function useBatches(limit: number, offset: number, accountId?: number) {
  return useQuery({
    queryKey: [...KEY, 'list', limit, offset, accountId],
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/profiles/batches', { params: { query: { limit, offset, account_id: accountId } } })),
    // A running batch moves on its own: watch it closely, idle history rarely.
    refetchInterval: (query) => (query.state.data?.items.some((b) => b.status === 'applying') ? 4000 : 30000),
    placeholderData: (previous) => previous,
  })
}

export function useBatch(id: number) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    queryFn: async () => unwrap(await api.GET('/api/v1/profiles/batches/{batch_id}', { params: { path: { batch_id: id } } })),
    refetchInterval: (query) => (query.state.data?.status === 'applying' ? 3000 : false),
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: KEY })
}

export function useCreateBatch() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: Schemas['BatchCreate']) => unwrap(await api.POST('/api/v1/profiles/batches', { body })),
    onSuccess: invalidate,
  })
}

/** Saves the edited cells of the preview; the answer is the whole batch, so the table never drifts from the server. */
export function useUpdateItem(batchId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { itemId: number; body: ItemUpdate }) =>
      unwrap(
        await api.PATCH('/api/v1/profiles/batches/{batch_id}/items/{item_id}', {
          params: { path: { batch_id: batchId, item_id: input.itemId } },
          body: input.body,
        }),
      ),
    onSuccess: (batch) => client.setQueryData([...KEY, 'one', batchId], batch),
  })
}

export function useAiFill(batchId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: AiProfile) =>
      unwrap(await api.POST('/api/v1/profiles/batches/{batch_id}/ai-fill', { params: { path: { batch_id: batchId } }, body })),
    onSuccess: (batch) => client.setQueryData([...KEY, 'one', batchId], batch),
  })
}

export type BatchAction = 'apply' | 'cancel' | 'rollback'

export function useBatchAction(batchId: number) {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (action: BatchAction) => {
      const params = { params: { path: { batch_id: batchId } } }
      if (action === 'apply') return unwrap(await api.POST('/api/v1/profiles/batches/{batch_id}/apply', params))
      if (action === 'cancel') return unwrap(await api.POST('/api/v1/profiles/batches/{batch_id}/cancel', params))
      return unwrap(await api.POST('/api/v1/profiles/batches/{batch_id}/rollback', params))
    },
    onSuccess: invalidate,
  })
}

export function useDeleteDraft() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (batchId: number) =>
      unwrap(await api.DELETE('/api/v1/profiles/batches/{batch_id}', { params: { path: { batch_id: batchId } } })),
    onSuccess: invalidate,
  })
}
