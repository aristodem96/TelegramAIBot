import { Bitcoin, CheckCircle2, CreditCard, ExternalLink, Loader2 } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatDateTime, formatNumber } from '@/lib/format'

import {
  daysUntil,
  useCheckout,
  usePayment,
  usePayments,
  usePlans,
  useSubscription,
  type LimitKind,
  type PayMethod,
  type Plan,
  type Subscription,
} from './queries'

const CURRENCY_SIGN: Record<string, string> = { UAH: '₴', RUB: '₽' }

// Payou often sends the first opening of a fresh order straight to the fail URL: it has not picked the card details yet,
// and the next opening of the same order gets them (seen live 2026-11-19; its API docs say "retry in 2–5 s"). So the
// panel opens the order again by itself, a few times and only for a fresh order.
const PAYOU_RETRY_DELAY_MS = 3000
const PAYOU_RETRIES = 2
const PAYOU_RETRY_WINDOW_MS = 10 * 60_000

/** Count one more automatic retry of this order in this tab; false when it is used up or there is no storage (then no
 * retry at all, so a page that keeps failing never loops). */
function takePayouRetry(paymentId: number): boolean {
  const key = `payou-retry:${paymentId}`
  try {
    const done = Number(sessionStorage.getItem(key) ?? 0)
    if (done >= PAYOU_RETRIES) return false
    sessionStorage.setItem(key, String(done + 1))
    return true
  } catch {
    return false
  }
}

/** «1 899 ₴» for card prices, «39 USDT» for the rest. */
export function money(amount: number, currency: string) {
  const sign = CURRENCY_SIGN[currency]
  return sign ? `${formatNumber(amount)} ${sign}` : `${amount} ${currency}`
}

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

/** One payment being paid. A Payou link is opened only once: every opening is a new transaction at Payou (ADR-057), so
 * once the page is open (by the panel or by the button) the card only says how to start again. */
function PayingCard({ id, opened, onOpened, onClose }: { id: number; opened: boolean; onOpened: () => void; onClose: () => void }) {
  const { t } = useTranslation()
  const payment = usePayment(id)
  const p = payment.data
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('billing.paying.title')}</CardTitle>
        <CardDescription>
          {p ? t('billing.paying.for', { plan: p.plan_name, amount: money(p.amount, p.currency) }) : t('common.loading')}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {payment.error && <Alert>{errorMessage(t, payment.error)}</Alert>}
        {p?.status === 'pending' && (
          <>
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden /> {t(p.provider === 'payou' ? 'billing.paying.waitingCard' : 'billing.paying.waiting')}
            </p>
            {p.pay_url && (p.provider !== 'payou' || !opened) && (
              <Button asChild className="w-fit">
                <a href={p.pay_url} target="_blank" rel="noreferrer" onClick={onOpened}>
                  <ExternalLink /> {t(p.provider === 'payou' ? 'billing.paying.openCard' : 'billing.paying.open')}
                </a>
              </Button>
            )}
            {p.provider === 'payou' && opened && <p className="text-sm">{t('billing.paying.openedCard')}</p>}
            {p.provider === 'payou' && <CardRules />}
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

/** The rules Payou asks payers to follow, and the no-refund term (ADR-057). */
function CardRules() {
  const { t } = useTranslation()
  return (
    <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
      {(['exact', 'timer', 'fresh', 'receipt', 'refund'] as const).map((k) => (
        <li key={k}>{t(`billing.cardRules.${k}`)}</li>
      ))}
    </ul>
  )
}

/** «1 899 ₴ · 3 890 ₽»: one price per currency the plan is sold in by card. */
function cardPrices(plan: Plan) {
  const seen = new Map<string, number>()
  for (const m of plan.card_methods ?? []) if (!seen.has(m.currency)) seen.set(m.currency, m.amount)
  return [...seen].map(([currency, amount]) => money(amount, currency)).join(' · ')
}

/** How to pay a plan: USDT in @CryptoBot or a card through Payou. */
function MethodDialog({ plan, busy, error, onPay, onClose }: { plan: Plan; busy: boolean; error: unknown; onPay: (method: string) => void; onClose: () => void }) {
  const { t } = useTranslation()
  const option = (key: string, method: string, label: string, amount: string, icon: ReactNode) => (
    <Button key={key} variant="outline" className="h-auto justify-between gap-3 py-3 text-left" disabled={busy} onClick={() => onPay(method)}>
      <span className="flex items-center gap-2">
        {icon}
        <span className="whitespace-normal">{label}</span>
      </span>
      <span className="tabular-nums whitespace-nowrap">{amount}</span>
    </Button>
  )
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('billing.methodTitle', { plan: plan.name })}</DialogTitle>
          <DialogDescription>{t('billing.methodHint')}</DialogDescription>
        </DialogHeader>
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        <div className="flex flex-col gap-2">
          {option('cryptobot', 'cryptobot', t('billing.method.cryptobot'), `${plan.price_usdt} USDT`, <Bitcoin className="size-4" aria-hidden />)}
          {(plan.card_methods ?? []).map((m: PayMethod) =>
            option(m.code, m.code, t(`billing.method.${m.code}`, { defaultValue: m.code }), money(m.amount, m.currency), <CreditCard className="size-4" aria-hidden />),
          )}
        </div>
        <CardRules />
      </DialogContent>
    </Dialog>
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
        <CardDescription>
          {t('billing.price', { price: plan.price_usdt, days: plan.period_days })}
          {cardPrices(plan) && <span className="block">{t('billing.orCard', { prices: cardPrices(plan) })}</span>}
        </CardDescription>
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
                      {money(p.amount, p.currency)}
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
  const payments = usePayments()
  const [paying, setPaying] = useState<number | null>(null)
  const [opened, setOpened] = useState(false) // the Payou page of `paying` is already open: not offered again
  const [retrying, setRetrying] = useState(false) // Payou failed a fresh order: opening it again in a moment
  const [choosing, setChoosing] = useState<Plan | null>(null)
  const [params] = useSearchParams()
  const returned = params.get('payment') // back from the Payou page: success / failed
  const sub = subscription.data

  // Back from the Payou page: follow the newest unpaid card payment until it is confirmed.
  const waitingCard = payments.data?.find((p) => p.provider === 'payou' && p.status === 'pending')
  useEffect(() => {
    if (returned && waitingCard && paying === null) {
      setOpened(true) // the user comes back from that page
      setPaying(waitingCard.id)
    }
  }, [returned, waitingCard, paying])

  useEffect(() => {
    const url = waitingCard?.pay_url
    if (returned !== 'failed' || !waitingCard || !url) return
    if (Date.now() - new Date(waitingCard.created_at).getTime() > PAYOU_RETRY_WINDOW_MS) return
    if (!takePayouRetry(waitingCard.id)) return
    setRetrying(true)
    const timer = setTimeout(() => window.location.assign(url), PAYOU_RETRY_DELAY_MS)
    return () => clearTimeout(timer)
  }, [returned, waitingCard])

  function pay(code: string, method = 'cryptobot') {
    checkout.mutate(
      { plan_code: code, method },
      {
        onSuccess: (payment) => {
          setChoosing(null)
          setPaying(payment.id)
          if (!payment.pay_url) return
          if (payment.provider === 'payou') {
            // without 'noopener' window.open says whether the tab opened (a blocked pop-up gives null): then the card
            // offers the link once
            const tab = window.open(payment.pay_url, '_blank')
            if (tab) tab.opener = null
            setOpened(tab != null)
          } else window.open(payment.pay_url, '_blank', 'noopener')
        },
      },
    )
  }

  function choose(plan: Plan) {
    checkout.reset()
    if ((plan.card_methods ?? []).length === 0) pay(plan.code)
    else setChoosing(plan)
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">{t('billing.title')}</h1>
      {subscription.error && <Alert>{errorMessage(t, subscription.error)}</Alert>}
      {returned === 'success' && <Alert variant="info">{t('billing.returned.success')}</Alert>}
      {returned === 'failed' && retrying && (
        <Alert variant="info">
          <span className="flex items-center gap-2">
            <Loader2 className="size-4 animate-spin" aria-hidden /> {t('billing.returned.retrying')}
          </span>
        </Alert>
      )}
      {returned === 'failed' && !retrying && <Alert>{t('billing.returned.failed')}</Alert>}
      {checkout.error && <Alert>{errorMessage(t, checkout.error)}</Alert>}
      {choosing && (
        <MethodDialog plan={choosing} busy={checkout.isPending} error={checkout.error} onPay={(method) => pay(choosing.code, method)} onClose={() => setChoosing(null)} />
      )}
      {subscription.isPending && <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />}
      {sub && <StatusCard sub={sub} />}
      {paying !== null && <PayingCard id={paying} opened={opened} onOpened={() => setOpened(true)} onClose={() => setPaying(null)} />}
      {sub && (
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-semibold">{t('billing.plansTitle')}</h2>
          {sub.state === 'active' && <p className="text-sm text-muted-foreground">{t('billing.switchHint')}</p>}
          <div className="grid gap-4 md:grid-cols-3">
            {(plans.data ?? []).map((plan) => (
              <PlanCard key={plan.code} plan={plan} sub={sub} busy={checkout.isPending} onPay={() => choose(plan)} />
            ))}
          </div>
        </section>
      )}
      {sub && <LimitsCard sub={sub} />}
      <HistoryCard />
    </div>
  )
}
