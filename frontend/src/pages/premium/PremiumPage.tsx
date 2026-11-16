import { Crown, ExternalLink, Loader2, ShieldCheck } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Countdown } from '@/components/Countdown'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { formatDateTime } from '@/lib/format'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { cardProblems, formatExpiry, formatNumber, tokenizeCard, TokenizeError, type Card as CardData } from './card'
import {
  money,
  OPEN,
  useCreateOrders,
  useOrderAction,
  useOrders,
  usePayOrder,
  useStopRenewal,
  type OrderStatus,
  type PremiumOrder,
} from './queries'

/** Pauses of the batch: one card paying for many accounts in a burst looks like fraud to the bank. Tests shorten them. */
export const timing = { between: 15_000, poll: 1500, give_up: 120_000 }
const MAX_ACCOUNTS = 10
const VARIANT: Record<OrderStatus, 'default' | 'muted' | 'success' | 'warning' | 'danger'> = {
  quoting: 'muted',
  ready: 'default',
  paying: 'warning',
  verification: 'warning',
  checking: 'warning',
  paid: 'success',
  failed: 'danger',
  cancelled: 'muted',
}
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
const EMPTY: CardData = { number: '', expiry: '', cvc: '' }

/** Why an account waits before Premium can be bought, and for how long (ADR-055). The day of Telegram is mentioned
 * only when the wait is long: an old session gets its backup within minutes. */
function WaitBackup({ until }: { until: string | null | undefined }) {
  const { t } = useTranslation()
  const long = !!until && new Date(until).getTime() - Date.now() > 10 * 60_000
  return (
    <>
      {t('premiumBuy.waitBackup')}{' '}
      {t('premiumBuy.waitBackupIn')} {until ? <Countdown until={until} /> : t('countdown.soon')}.
      {long && <> {t('premiumBuy.waitBackupWhy')}</>}
    </>
  )
}

/** Whether a paid order will charge the card again next month (ADR-056), and a way to stop it. */
function Renewal({ order }: { order: PremiumOrder }) {
  const { t } = useTranslation()
  const stop = useStopRenewal()
  const state = order.renewal ?? 'on' // never asked to stop (paid before ADR-056, or the user kept the renewal)
  return (
    <div className="flex flex-col gap-1 text-xs">
      <p className={state === 'stopped' ? 'text-muted-foreground' : state === 'stopping' ? 'text-muted-foreground' : 'text-destructive'}>
        {state === 'stopping' && <Loader2 className="mr-1 inline size-3 animate-spin" aria-hidden />}
        {t(`premiumBuy.renewal.${state}`)}
      </p>
      {state === 'failed' && order.renewal_note && (
        <p className="text-muted-foreground">
          {t('premiumBuy.telegramSays')} «{order.renewal_note}»
        </p>
      )}
      {(state === 'failed' || state === 'on') && (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" variant="outline" disabled={stop.isPending} onClick={() => stop.mutate(order.id)}>
            {t('premiumBuy.renewal.stop')}
          </Button>
          <span className="text-muted-foreground">{t('premiumBuy.renewal.manual')}</span>
        </div>
      )}
      {stop.error && <Alert>{errorMessage(t, stop.error)}</Alert>}
    </div>
  )
}

/** The card form is below the list of purchases: take the user there. */
function toCardForm() {
  const input = document.getElementById('premium-card-number')
  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  input?.focus({ preventScroll: true })
}

function Orders({ orders }: { orders: PremiumOrder[] }) {
  const { t, i18n } = useTranslation()
  const check = useOrderAction('check')
  const cancel = useOrderAction('cancel')
  return (
    <ul className="divide-y text-sm">
      {orders.map((o) => (
        <li key={o.id} className="flex flex-col gap-1 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 flex-1 truncate font-medium">{o.account_name ?? `#${o.account_id}`}</span>
            <span className="text-muted-foreground">{money(o.amount, o.currency, i18n.language)}</span>
            <Badge variant={VARIANT[o.status]}>{t(`premiumBuy.status.${o.status}`)}</Badge>
          </div>
          {o.status === 'ready' && (
            <div className="flex flex-wrap gap-2">
              {o.supported && (
                <Button type="button" size="sm" onClick={toCardForm}>
                  {t('premiumBuy.payByCard')}
                </Button>
              )}
              <Button type="button" size="sm" variant="ghost" onClick={() => cancel.mutate(o.id)}>
                {t('premiumBuy.cancel')}
              </Button>
            </div>
          )}
          {o.status === 'checking' && (
            <div>
              <Button type="button" size="sm" variant="outline" disabled={check.isPending} onClick={() => check.mutate(o.id)}>
                {t('premiumBuy.checkAgain')}
              </Button>
              {o.error_code === 'PAY_ON_PAGE' && (
                <Button type="button" size="sm" variant="ghost" onClick={() => cancel.mutate(o.id)}>
                  {t('premiumBuy.cancel')}
                </Button>
              )}
            </div>
          )}
          {o.status === 'paid' && <Renewal order={o} />}
          {o.status === 'paid' && o.paid_until && (
            <p className="text-xs text-muted-foreground">{t('premiumBuy.paidUntil', { date: formatDateTime(o.paid_until) })}</p>
          )}
          {o.status === 'verification' && (
            <div className="flex flex-col gap-2 rounded-md border p-3">
              <p>{o.error_code === 'PAY_ON_PAGE' ? t('premiumBuy.payOnPage') : t('premiumBuy.verify')}</p>
              {o.error_code === 'NOT_CONFIRMED_YET' && <p className="text-xs text-destructive">{t('premiumBuy.error.NOT_CONFIRMED_YET')}</p>}
              <div className="flex flex-wrap gap-2">
                {o.verification_url && (
                  <Button asChild size="sm">
                    <a href={o.verification_url} target="_blank" rel="noreferrer noopener">
                      <ExternalLink />
                      {o.error_code === 'PAY_ON_PAGE' ? t('premiumBuy.payButton') : t('premiumBuy.openBank')}
                    </a>
                  </Button>
                )}
                <Button type="button" size="sm" variant="outline" disabled={check.isPending} onClick={() => check.mutate(o.id)}>
                  {o.error_code === 'PAY_ON_PAGE' ? t('premiumBuy.paidCheck') : t('premiumBuy.confirmed')}
                </Button>
                {o.error_code === 'PAY_ON_PAGE' && (
                  <Button type="button" size="sm" variant="ghost" onClick={() => cancel.mutate(o.id)}>
                    {t('premiumBuy.cancel')}
                  </Button>
                )}
              </div>
            </div>
          )}
          {o.status === 'failed' && o.error_code === 'PAYMENT_SESSION_NOT_READY' ? (
            <p className="text-xs text-muted-foreground">
              <WaitBackup until={o.error_text} />
            </p>
          ) : o.status === 'failed' && (
            <p className="text-xs text-destructive">
              {t(`premiumBuy.error.${o.error_code}`, { defaultValue: o.error_text ?? o.error_code ?? '' })}
              {o.error_code === 'UNSUPPORTED_PROVIDER' && o.error_text ? ` (${o.error_text})` : ''}
            </p>
          )}
          {o.status === 'failed' && o.error_code === 'PAYMENT_UNSUPPORTED' && o.error_text && (
            <p className="text-xs text-muted-foreground">
              {t('premiumBuy.telegramSays')} «{o.error_text}»
            </p>
          )}
        </li>
      ))}
    </ul>
  )
}

export function PremiumPage() {
  const { t, i18n } = useTranslation()
  const accountsQuery = useAccounts({ limit: 200, offset: 0 }, false)
  const orders = useOrders()
  const create = useCreateOrders()
  const pay = usePayOrder()
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [stopRenewal, setStopRenewal] = useState(true) // ADR-056: no monthly charge unless the user wants it
  const [card, setCard] = useState<CardData>(EMPTY)
  const [agreed, setAgreed] = useState(false)
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [payError, setPayError] = useState<string | null>(null)
  const [skipped, setSkipped] = useState<{ account_id: number; reason: string }[]>([])
  const latest = useRef<PremiumOrder[]>([])
  latest.current = orders.data ?? []
  const stop = useRef(false)
  useEffect(
    () => () => {
      stop.current = true // leaving the page stops a batch that has not started its next payment
    },
    [],
  )

  const accounts = useMemo(
    () => (accountsQuery.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected'),
    [accountsQuery.data],
  )
  const names = new Map(accounts.map((a) => [a.id, accountTitle(a)]))
  const list = (orders.data ?? []).filter((o) => o.status !== 'cancelled')
  const ready = list.filter((o) => o.status === 'ready' && o.supported)
  const problems = cardProblems(card)
  const totals = new Map<string, number>()
  for (const o of ready) if (o.currency && o.amount !== null) totals.set(o.currency, (totals.get(o.currency) ?? 0) + o.amount)
  const totalText = [...totals].map(([currency, amount]) => money(amount, currency, i18n.language)).join(' + ')
  const paying = progress !== null

  function toggle(id: number) {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }

  function start() {
    setPayError(null)
    create.mutate({ accountIds: [...picked], stopRenewal }, {
      onSuccess: (r) => {
        setPicked(new Set())
        setSkipped(r.skipped)
      },
    })
  }

  async function waitDone(id: number): Promise<void> {
    const until = Date.now() + timing.give_up
    while (Date.now() < until && !stop.current) {
      await sleep(timing.poll)
      const o = latest.current.find((x) => x.id === id)
      if (o && o.status !== 'paying') return
    }
  }

  async function payAll() {
    setPayError(null)
    const batch = [...ready]
    stop.current = false
    setProgress({ done: 0, total: batch.length })
    try {
      for (const [index, order] of batch.entries()) {
        if (stop.current) break
        try {
          const token = await tokenizeCard(order, card) // browser -> payment provider; only the token comes back
          await pay.mutateAsync({ id: order.id, token })
        } catch (error) {
          const code = error instanceof TokenizeError ? error.code : null
          setPayError(code ? t(`premiumBuy.tokenize.${code}`) : errorMessage(t, error))
          break
        }
        await waitDone(order.id)
        setProgress({ done: index + 1, total: batch.length })
        if (index < batch.length - 1) await sleep(timing.between)
      }
    } finally {
      setCard(EMPTY) // the card is not kept a second longer than the payments need
      setAgreed(false)
      setProgress(null)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold">
          <Crown className="size-6 text-primary" />
          {t('nav.premium')}
        </h1>
        <p className="text-sm text-muted-foreground">{t('premiumBuy.subtitle')}</p>
      </div>

      <Alert>
        <strong>{t('premiumBuy.subscriptionTitle')}</strong> {t('premiumBuy.subscription')}
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>{t('premiumBuy.pickTitle')}</CardTitle>
          <CardDescription>{t('premiumBuy.pickHint', { max: MAX_ACCOUNTS })}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {accountsQuery.isPending ? (
            <Loader2 className="size-4 animate-spin" />
          ) : accounts.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t('premiumBuy.noAccounts')} <Link to="/accounts" className="underline">{t('nav.accounts')}</Link>
            </p>
          ) : (
            <ul className="max-h-80 divide-y overflow-y-auto rounded-md border">
              {accounts.map((a) => {
                const busy = list.some((o) => o.account_id === a.id && OPEN.includes(o.status))
                const waits = a.pays_via_backup && !a.payment_ready // ADR-055: its backup session is not made yet
                const off = a.is_premium || busy || waits
                return (
                  <li key={a.id} className="flex flex-wrap items-center gap-2 p-2 text-sm">
                    <Checkbox
                      aria-label={accountTitle(a)}
                      disabled={off || (!picked.has(a.id) && picked.size >= MAX_ACCOUNTS)}
                      checked={picked.has(a.id)}
                      onChange={() => toggle(a.id)}
                    />
                    <span className="min-w-0 flex-1 truncate">{accountTitle(a)}</span>
                    {a.is_premium && (
                      <Badge variant="success">
                        {a.premium_until ? t('premiumBuy.premiumUntil', { date: formatDateTime(a.premium_until) }) : t('premiumBuy.hasPremium')}
                      </Badge>
                    )}
                    {busy && <Badge variant="warning">{t('premiumBuy.inProgress')}</Badge>}
                    {waits && !a.is_premium && (
                      <p className="w-full pl-6 text-xs text-muted-foreground">
                        <WaitBackup until={a.backup_ready_at} />
                      </p>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
          {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
          {skipped.length > 0 && (
            <p className="text-xs text-muted-foreground">
              {skipped.map((s) => `${names.get(s.account_id) ?? `#${s.account_id}`}: ${t(`premiumBuy.skip.${s.reason}`, { defaultValue: s.reason })}`).join('; ')}
            </p>
          )}
          <label className="flex items-start gap-2 text-sm">
            <Checkbox checked={stopRenewal} onChange={() => setStopRenewal((v) => !v)} />
            <span>
              <span className="font-medium">{t('premiumBuy.stopRenewal')}</span>
              <span className="block text-xs text-muted-foreground">{t('premiumBuy.stopRenewalHint')}</span>
            </span>
          </label>
          <div>
            <Button type="button" disabled={picked.size === 0 || create.isPending} onClick={start}>
              {create.isPending && <Loader2 className="animate-spin" />}
              {t('premiumBuy.askPrice', { count: picked.size })}
            </Button>
          </div>
        </CardContent>
      </Card>

      {list.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('premiumBuy.ordersTitle')}</CardTitle>
          </CardHeader>
          <CardContent>
            <Orders orders={list} />
          </CardContent>
        </Card>
      )}

      {ready.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('premiumBuy.payTitle', { count: ready.length })}</CardTitle>
            <CardDescription className="flex items-center gap-1">
              <ShieldCheck className="size-4" />
              {t('premiumBuy.safe')}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <form
              className="grid max-w-md gap-3"
              autoComplete="on"
              onSubmit={(e) => {
                e.preventDefault()
                if (problems.length === 0 && agreed && !paying) void payAll()
              }}
            >
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">{t('premiumBuy.cardNumber')}</span>
                <Input
                  id="premium-card-number"
                  inputMode="numeric"
                  autoComplete="cc-number"
                  placeholder="1234 5678 9012 3456"
                  value={card.number}
                  disabled={paying}
                  onChange={(e) => setCard({ ...card, number: formatNumber(e.target.value) })}
                />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="flex flex-col gap-1 text-sm">
                  <span className="font-medium">{t('premiumBuy.expiry')}</span>
                  <Input
                    inputMode="numeric"
                    autoComplete="cc-exp"
                    placeholder="MM/YY"
                    value={card.expiry}
                    disabled={paying}
                    onChange={(e) => setCard({ ...card, expiry: formatExpiry(e.target.value) })}
                  />
                </label>
                <label className="flex flex-col gap-1 text-sm">
                  <span className="font-medium">CVC</span>
                  <Input
                    inputMode="numeric"
                    autoComplete="cc-csc"
                    type="password"
                    maxLength={4}
                    value={card.cvc}
                    disabled={paying}
                    onChange={(e) => setCard({ ...card, cvc: e.target.value.replace(/\D/g, '') })}
                  />
                </label>
              </div>
              {card.number !== '' && problems.includes('NUMBER') && card.number.replace(/\D/g, '').length >= 12 && (
                <p className="text-xs text-destructive">{t('premiumBuy.problem.NUMBER')}</p>
              )}
              <label className="flex items-start gap-2 text-sm">
                <Checkbox className="mt-0.5" checked={agreed} disabled={paying} onChange={(e) => setAgreed(e.target.checked)} />
                <span>{t('premiumBuy.agree', { total: totalText, count: ready.length })}</span>
              </label>
              {payError && <Alert>{payError}</Alert>}
              {progress && (
                <p role="status" className="flex items-center gap-2 text-sm">
                  <Loader2 className="size-4 animate-spin" />
                  {t('premiumBuy.progress', { done: progress.done, total: progress.total })}
                </p>
              )}
              <div>
                <Button type="submit" disabled={problems.length > 0 || !agreed || paying}>
                  {paying && <Loader2 className="animate-spin" />}
                  {t('premiumBuy.pay', { total: totalText })}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
