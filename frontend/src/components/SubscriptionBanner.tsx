import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router-dom'

import { Alert } from '@/components/ui/alert'
import { daysUntil, useSubscription } from '@/pages/billing/queries'

const REMIND_DAYS = 3 // matches BILLING_REMINDER_DAYS on the server

/** A one-line notice above every page while the trial or the subscription is ending, in grace or over. */
export function SubscriptionBanner() {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const sub = useSubscription().data
  if (!sub || pathname.startsWith('/billing')) return null
  const days = Math.max(daysUntil(sub.active_until) ?? 0, 0)
  const soon = sub.state === 'trial' || (sub.state === 'active' && days <= REMIND_DAYS)
  if (!soon && sub.state !== 'grace' && sub.state !== 'expired') return null
  const key = sub.state === 'active' ? 'ending' : sub.state
  return (
    <Alert variant={soon ? 'info' : 'error'} className="mb-4 flex flex-wrap items-center gap-x-2 gap-y-1">
      <span>{t(`billing.banner.${key}`, { days })}</span>
      <Link to="/billing" className="font-medium underline">
        {t('billing.banner.action')}
      </Link>
    </Alert>
  )
}
