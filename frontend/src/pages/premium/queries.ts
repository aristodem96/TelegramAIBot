import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type PremiumOrder = Schemas['PremiumOrderOut']
export type OrderStatus = Schemas['PremiumOrderStatus']

const KEY = ['premium', 'orders'] as const

/** Statuses where the worker or the bank is still working: the list refreshes quickly while one of them exists. */
export const WORKING: OrderStatus[] = ['quoting', 'paying', 'checking']
export const OPEN: OrderStatus[] = ['quoting', 'ready', 'paying', 'verification', 'checking']

export function useOrders() {
  return useQuery({
    queryKey: KEY,
    queryFn: async () => unwrap(await api.GET('/api/v1/premium/orders')),
    refetchInterval: (q) => (q.state.data?.some((o) => WORKING.includes(o.status)) ? 2000 : 15000),
  })
}

export function useCreateOrders() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (accountIds: number[]) =>
      unwrap(await api.POST('/api/v1/premium/orders', { body: { account_ids: accountIds } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function usePayOrder() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { id: number; token: string }) =>
      unwrap(
        await api.POST('/api/v1/premium/orders/{order_id}/pay', {
          params: { path: { order_id: input.id } },
          body: { token: input.token },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

export function useOrderAction(action: 'check' | 'cancel') {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(
        await api.POST(action === 'check' ? '/api/v1/premium/orders/{order_id}/check' : '/api/v1/premium/orders/{order_id}/cancel', {
          params: { path: { order_id: id } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

/** The price as the provider charges it: 18999 TRY -> "189.99 TRY" in the language's format. */
export function money(amount: number | null, currency: string | null, locale: string): string {
  if (amount === null || !currency) return '—'
  try {
    return new Intl.NumberFormat(locale, { style: 'currency', currency }).format(amount / 100)
  } catch {
    return `${(amount / 100).toFixed(2)} ${currency}`
  }
}
