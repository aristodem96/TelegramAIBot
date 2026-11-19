import type { TFunction } from 'i18next'
import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { buttonVariants } from '@/components/ui/button'
import { usePublicPath } from '@/lib/usePublicPath'
import { cn } from '@/lib/utils'
import { type Plan, usePlans } from '@/pages/billing/queries'
import { Reveal } from './Reveal'

const FEATURED = 'pro'

function limit(t: TFunction, key: string, value: number | null) {
  return t(`landing.pricing.${key}`, { value: value ?? t('landing.pricing.unlimited') })
}

function PlanCard({ plan, index }: { plan: Plan; index: number }) {
  const { t } = useTranslation()
  const to = usePublicPath()
  const featured = plan.code === FEATURED
  const year = plan.terms?.find((term) => term.days === 365) // other terms (ADR-058)
  const week = plan.terms?.find((term) => term.days === 7)
  const lines = [
    limit(t, 'accounts', plan.max_accounts),
    limit(t, 'chats', plan.max_chats_per_account),
    limit(t, 'publications', plan.max_publications_per_day),
    limit(t, 'ai', plan.max_ai_generations),
    limit(t, 'campaigns', plan.max_active_campaigns),
    limit(t, 'searches', plan.max_searches_per_day ?? null),
    ...(plan.max_direct_per_day !== undefined ? [limit(t, 'direct', plan.max_direct_per_day)] : []),
    ...(plan.max_search_results != null ? [limit(t, 'results', plan.max_search_results)] : []),
    t(`landing.pricing.analyticsLevel.${plan.analytics}`, { defaultValue: plan.analytics }),
    ...(plan.catalog ? [t('landing.pricing.catalog')] : []),
  ]
  return (
    <Reveal delay={index * 120} className="h-full">
      <div
        className={cn(
          'relative flex h-full flex-col rounded-2xl border bg-card p-6 transition-transform duration-300 hover:-translate-y-1',
          featured && 'border-primary shadow-xl shadow-primary/15',
        )}
      >
        {featured && (
          <span className="absolute -top-3 left-6 rounded-full bg-primary px-3 py-0.5 text-xs font-semibold text-primary-foreground">
            {t('landing.pricing.popular')}
          </span>
        )}
        <h3 className="text-lg font-semibold">{plan.name}</h3>
        <p className="mt-3 flex items-baseline gap-1.5">
          <span className="text-4xl font-bold tracking-tight">${plan.price_usdt}</span>
          <span className="text-sm text-muted-foreground">{t('landing.pricing.period', { days: plan.period_days })}</span>
        </p>
        {year && (
          <p className="mt-1 text-sm font-medium text-primary">
            {t('landing.pricing.year', { price: year.price_usdt, month: Math.round((year.price_usdt / 12) * 100) / 100 })}
          </p>
        )}
        {week && <p className="text-sm text-muted-foreground">{t('landing.pricing.week', { price: week.price_usdt })}</p>}
        <ul className="my-6 flex flex-1 flex-col gap-2.5 text-sm">
          {lines.map((line) => (
            <li key={line} className="flex items-start gap-2">
              <Check className="mt-0.5 size-4 shrink-0 text-primary" />
              <span>{line}</span>
            </li>
          ))}
        </ul>
        <Link to={to('register')} className={cn(buttonVariants({ variant: featured ? 'default' : 'outline', size: 'lg' }), 'w-full')}>
          {t('landing.pricing.choose')}
        </Link>
      </div>
    </Reveal>
  )
}

/** Tariffs straight from the public API (prices and limits are edited in the admin area). Hidden if they cannot be loaded. */
export function Pricing() {
  const { t } = useTranslation()
  const plans = usePlans()
  if (plans.isError || (plans.data && plans.data.length === 0)) return null
  return (
    <section id="pricing" className="scroll-mt-20 px-4 py-20 sm:py-28">
      <div className="mx-auto max-w-6xl">
        <Reveal className="mx-auto max-w-2xl text-center">
          <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">{t('landing.pricing.title')}</h2>
          <p className="mt-3 text-muted-foreground">{t('landing.pricing.subtitle')}</p>
        </Reveal>
        <div className="mt-12 grid gap-6 md:grid-cols-3">
          {plans.data
            ? plans.data.map((plan, index) => <PlanCard key={plan.code} plan={plan} index={index} />)
            : [0, 1, 2].map((i) => <div key={i} className="h-96 animate-pulse rounded-2xl border bg-muted/50" aria-hidden />)}
        </div>
      </div>
    </section>
  )
}
