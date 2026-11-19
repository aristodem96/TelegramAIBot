import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type Subscription = components['schemas']['SubscriptionOut']
export type Plan = components['schemas']['PlanOut']
export type Payment = components['schemas']['PaymentOut']
export type LimitKind = components['schemas']['LimitKind']
export type PayMethod = components['schemas']['PayMethodOut']
export type Term = components['schemas']['TermOut']

const KEY = ['billing'] as const

export function useSubscription() {
  return useQuery({
    queryKey: [...KEY, 'subscription'],
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/subscription')),
    refetchInterval: 5 * 60_000,
    retry: false,
  })
}

/** The tariffs are also written into the prerendered landing pages (read back from there on the first load). */
export const PLANS_KEY = [...KEY, 'plans'] as const

export function usePlans() {
  return useQuery({
    queryKey: PLANS_KEY,
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/plans')),
  })
}

export function usePayments() {
  return useQuery({
    queryKey: [...KEY, 'payments'],
    queryFn: async () => unwrap(await api.GET('/api/v1/billing/payments')),
  })
}

/** An invoice for the plan (`cryptobot` or a Payou system, ADR-057); the panel opens `pay_url` and then follows the
 * payment with `usePayment`. */
export function useCheckout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ plan_code, method = 'cryptobot', days }: { plan_code: string; method?: string; days?: number }) =>
      unwrap(await api.POST('/api/v1/billing/checkout', { body: { plan_code, method, ...(days ? { days } : {}) } })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'payments'] }),
  })
}

/** One payment, asked again every few seconds while it waits; the server checks Crypto Pay on every request.
 * When it settles, the rest of billing is refreshed once, without this query: invalidating it from its own fetch
 * would cancel that fetch and restart it without a pause. */
export function usePayment(id: number | null) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: [...KEY, 'payment', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/billing/payments/{payment_id}', { params: { path: { payment_id: id as number } } })),
    refetchInterval: (query) => (query.state.data?.status === 'pending' || !query.state.data ? 5000 : false),
  })
  const settled = query.data != null && query.data.status !== 'pending'
  useEffect(() => {
    if (settled) void client.invalidateQueries({ queryKey: KEY, predicate: (q) => q.queryKey[1] !== 'payment' })
  }, [settled, client])
  return query
}

/** Whole days until `iso` (rounded up); negative after it. */
export function daysUntil(iso: string | null | undefined, now: Date = new Date()): number | null {
  if (!iso) return null
  return Math.ceil((new Date(iso).getTime() - now.getTime()) / 86_400_000)
}
