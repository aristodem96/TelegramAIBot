import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type Subscription = components['schemas']['SubscriptionOut']
export type Plan = components['schemas']['PlanOut']
export type Payment = components['schemas']['PaymentOut']
export type LimitKind = components['schemas']['LimitKind']

const KEY = ['billing'] as const

export function useSubscription() {
  return useQuery({
    queryKey: [...KEY, 'subscription'],
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/subscription')),
    refetchInterval: 5 * 60_000,
    retry: false,
  })
}

export function usePlans() {
  return useQuery({
    queryKey: [...KEY, 'plans'],
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/plans')),
  })
}

export function usePayments() {
  return useQuery({
    queryKey: [...KEY, 'payments'],
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/payments')),
  })
}

/** An invoice for the plan; the panel opens `pay_url` and then follows the payment with `usePayment`. */
export function useCheckout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (plan_code: string) => unwrap(await api.POST('/api/v1/billing/checkout', { body: { plan_code } })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'payments'] }),
  })
}

/** One payment, asked again every few seconds while it waits; the server checks Crypto Pay on every request. */
export function usePayment(id: number | null) {
  const client = useQueryClient()
  return useQuery({
    queryKey: [...KEY, 'payment', id],
    enabled: id !== null,
    queryFn: async () => {
      const payment = await unwrap(
        await api.GET('/api/v1/billing/payments/{payment_id}', { params: { path: { payment_id: id as number } } }),
      )
      if (payment.status !== 'pending') void client.invalidateQueries({ queryKey: KEY })
      return payment
    },
    refetchInterval: (query) => (query.state.data?.status === 'pending' || !query.state.data ? 5000 : false),
  })
}

/** Whole days until `iso` (rounded up); negative after it. */
export function daysUntil(iso: string | null | undefined, now: Date = new Date()): number | null {
  if (!iso) return null
  return Math.ceil((new Date(iso).getTime() - now.getTime()) / 86_400_000)
}
