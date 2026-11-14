import { CheckCircle2, ExternalLink, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime, formatNumber } from '@/lib/format'

import {
  daysUntil,
  useCheckout,
  usePayment,
  usePayments,
  usePlans,
  useSubscription,
  type LimitKind,
  type Plan,
  type Subscription,
} from './queries'

const STATE_BADGE = { trial: 'default', active: 'success', grace: 'warning', expired: 'danger' } as const
const PLAN_LIMITS: [keyof Plan, LimitKind | 'search_results'][] = [
  ['max_accounts', 'accounts'],
  ['max_chats_per_account', 'chats_per_account'],
  ['max_publications_per_day', 'publications_per_day'],
  ['max_ai_generations', 'ai_generations'],
  ['max_active_campaigns', 'active_campaigns'],
  ['max_searches_per_day', 'searches_per_day'],
  ['max_direct_per_day', 'direct_per_day'],
  ['max_search_results', 'search_results'],
]

function useLimitValue() {
  const { t } = useTranslation()
  return (value: number | null | undefined) => (value == null ? t('billing.unlimited') : formatNumber(value))
}

function StatusCard({ sub }: { sub: Subscription }) {
  const { t } = useTranslation()
  const days = daysUntil(sub.active_until)
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{t('billing.currentPlan', { plan: sub.plan.name })}</CardTitle>
          <Badge variant={STATE_BADGE[sub.state]}>{t(`billing.state.${sub.state}`)}</Badge>
        </div>
        <CardDescription>
          {sub.active_until
            ? t(`billing.until.${sub.state}`, { date: formatDateTime(sub.active_until), grace: formatDateTime(sub.grace_until), days: Math.max(days ?? 0, 0) })
            : t('billing.until.none')}
        </CardDescription>
      </CardHeader>
      {(sub.state === 'grace' || sub.state === 'expired') && (
        <CardContent>
          <Alert>{t(`billing.notice.${sub.state}`)}</Alert>
        </CardContent>
      )}
    </Card>
  )
}

function LimitsCard({ sub }: { sub: Subscription }) {
  const { t } = useTranslation()
  const value = useLimitValue()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('billing.usageTitle')}</CardTitle>
        <CardDescription>{t('billing.usageHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="flex flex-col gap-4">
          {sub.limits.map((l) => {
            const percent = l.limit ? Math.min(100, Math.round((l.used / l.limit) * 100)) : 0
            const full = l.limit != null && l.used >= l.limit
            return (
              <li key={l.kind}>
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span>{t(`billing.limit.${l.kind}`)}</span>
                  <span className={`tabular-nums ${l.over ? 'font-medium text-destructive' : ''}`}>
                    {formatNumber(l.used)} / {value(l.limit)}
                  </span>
                </div>
                {l.limit != null && (
                  <div
                    className="mt-1 h-2 overflow-hidden rounded-full bg-muted"
                    role="progressbar"
                    aria-label={t(`billing.limit.${l.kind}`)}
                    aria-valuenow={percent}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <div className={`h-full ${l.over ? 'bg-destructive' : full ? 'bg-amber-500' : 'bg-primary'}`} style={{ width: `${percent}%` }} />
                  </div>
                )}
                {l.over && <p className="mt-1 text-xs text-destructive">{t('billing.overHint')}</p>}
              </li>
            )
          })}
        </ul>
      </CardContent>
    </Card>
  )
}

function PayingCard({ id, onClose }: { id: number; onClose: () => void }) {
  const { t } = useTranslation()
  const payment = usePayment(id)
  const p = payment.data
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('billing.paying.title')}</CardTitle>
        <CardDescription>
          {p ? t('billing.paying.for', { plan: p.plan_name, amount: p.amount, currency: p.currency }) : t('common.loading')}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {payment.error && <Alert>{errorMessage(t, payment.error)}</Alert>}
        {p?.status === 'pending' && (
          <>
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden /> {t('billing.paying.waiting')}
            </p>
            {p.pay_url && (
              <Button asChild className="w-fit">
                <a href={p.pay_url} target="_blank" rel="noreferrer">
                  <ExternalLink /> {t('billing.paying.open')}
                </a>
              </Button>
            )}
          </>
        )}
        {p?.status === 'paid' && (
          <p role="status" className="flex items-center gap-2 text-sm text-primary">
            <CheckCircle2 className="size-4" aria-hidden /> {t('billing.paying.paid', { date: formatDateTime(p.applied_until) })}
          </p>
        )}
        {p?.status === 'expired' && <Alert variant="info">{t('billing.paying.expired')}</Alert>}
        {p && p.status !== 'pending' && (
          <Button variant="outline" className="w-fit" onClick={onClose}>
            {t('common.close')}
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

function PlanCard({ plan, sub, busy, onPay }: { plan: Plan; sub: Subscription; busy: boolean; onPay: () => void }) {
  const { t } = useTranslation()
  const value = useLimitValue()
  const running = sub.state === 'active'
  const current = sub.plan.code === plan.code
  const label = current && running ? t('billing.extend') : running ? t('billing.switch') : t('billing.pay')
  return (
    <Card className={current ? 'border-primary' : undefined}>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle>{plan.name}</CardTitle>
          {current && <Badge>{t('billing.yourPlan')}</Badge>}
        </div>
        <CardDescription>{t('billing.price', { price: plan.price_usdt, days: plan.period_days })}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ul className="flex flex-col gap-1 text-sm">
          {PLAN_LIMITS.map(([field, kind]) => (
            <li key={kind} className="flex justify-between gap-2">
              <span className="text-muted-foreground">{t(`billing.limit.${kind}`)}</span>
              <span className="tabular-nums">{value(plan[field] as number | null)}</span>
            </li>
          ))}
          <li className="flex justify-between gap-2">
            <span className="text-muted-foreground">{t('billing.analytics')}</span>
            <span>{t(`billing.analyticsLevel.${plan.analytics}`)}</span>
          </li>
          <li className="flex justify-between gap-2">
            <span className="text-muted-foreground">{t('billing.catalog')}</span>
            <span>{plan.catalog ? t('common.yes') : t('billing.catalogNo')}</span>
          </li>
        </ul>
        <Button onClick={onPay} disabled={busy}>
          {label}
        </Button>
      </CardContent>
    </Card>
  )
}

function HistoryCard() {
  const { t } = useTranslation()
  const payments = usePayments()
  const rows = payments.data ?? []
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('billing.history.title')}</CardTitle>
      </CardHeader>
      <CardContent>
        {payments.error && <Alert>{errorMessage(t, payments.error)}</Alert>}
        {payments.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('billing.history.none')}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-muted-foreground">
                <tr>
                  <th className="py-1 pr-3 font-medium">{t('billing.history.date')}</th>
                  <th className="py-1 pr-3 font-medium">{t('billing.history.plan')}</th>
                  <th className="py-1 pr-3 font-medium">{t('billing.history.amount')}</th>
                  <th className="py-1 pr-3 font-medium">{t('billing.history.status')}</th>
                  <th className="py-1 font-medium">{t('billing.history.until')}</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {rows.map((p) => (
                  <tr key={p.id}>
                    <td className="py-2 pr-3 whitespace-nowrap">{formatDateTime(p.created_at)}</td>
                    <td className="py-2 pr-3">{p.plan_name}</td>
                    <td className="py-2 pr-3 whitespace-nowrap tabular-nums">
                      {p.amount} {p.currency}
                    </td>
                    <td className="py-2 pr-3">
                      <Badge variant={p.status === 'paid' ? 'success' : p.status === 'expired' ? 'muted' : 'warning'}>
                        {t(`billing.payStatus.${p.status}`)}
                      </Badge>
                    </td>
                    <td className="py-2 whitespace-nowrap">{p.applied_until ? formatDateTime(p.applied_until) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function BillingPage() {
  const { t } = useTranslation()
  const subscription = useSubscription()
  const plans = usePlans()
  const checkout = useCheckout()
  const [paying, setPaying] = useState<number | null>(null)
  const sub = subscription.data

  function pay(code: string) {
    checkout.mutate(code, {
      onSuccess: (payment) => {
        setPaying(payment.id)
        if (payment.pay_url) window.open(payment.pay_url, '_blank', 'noopener')
      },
    })
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">{t('billing.title')}</h1>
      {subscription.error && <Alert>{errorMessage(t, subscription.error)}</Alert>}
      {checkout.error && <Alert>{errorMessage(t, checkout.error)}</Alert>}
      {subscription.isPending && <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />}
      {sub && <StatusCard sub={sub} />}
      {paying !== null && <PayingCard id={paying} onClose={() => setPaying(null)} />}
      {sub && (
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-semibold">{t('billing.plansTitle')}</h2>
          {sub.state === 'active' && <p className="text-sm text-muted-foreground">{t('billing.switchHint')}</p>}
          <div className="grid gap-4 md:grid-cols-3">
            {(plans.data ?? []).map((plan) => (
              <PlanCard key={plan.code} plan={plan} sub={sub} busy={checkout.isPending} onPay={() => pay(plan.code)} />
            ))}
          </div>
        </section>
      )}
      {sub && <LimitsCard sub={sub} />}
      <HistoryCard />
    </div>
  )
}
