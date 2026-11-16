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
    mutationFn: async ({ accountIds, stopRenewal }: { accountIds: number[]; stopRenewal: boolean }) =>
      unwrap(await api.POST('/api/v1/premium/orders', { body: { account_ids: accountIds, stop_renewal: stopRenewal } })),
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

/** The price as the provider charges it, from the smallest unit of the currency: 18999 TRY -> "189.99 TRY", but
 * 2600 CLP -> "2,600 CLP" (the peso, like the yen, has no cents), in the language's format. */
export function money(amount: number | null, currency: string | null, locale: string): string {
  if (amount === null || !currency) return '—'
  try {
    const format = new Intl.NumberFormat(locale, { style: 'currency', currency })
    const digits = format.resolvedOptions().maximumFractionDigits ?? 2
    return format.format(amount / 10 ** digits)
  } catch {
    return `${(amount / 100).toFixed(2)} ${currency}`
  }
}

/** Switch the monthly renewal of a paid order off (ADR-056): `/stop` to @PremiumBot from the account. */
export function useStopRenewal() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.POST('/api/v1/premium/orders/{order_id}/stop-renewal', { params: { path: { order_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}

