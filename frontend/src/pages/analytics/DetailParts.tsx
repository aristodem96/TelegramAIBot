import { ArrowLeft, Loader2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'

import { formatRate, StatTile } from './StatTile'
import type { Totals } from './queries'

/** The page frame of one object's statistics: back link, title, loading and error states. */
export function DetailFrame({
  back,
  title,
  badges,
  actions,
  loading,
  error,
  children,
}: {
  back: string
  title: string
  badges?: ReactNode
  actions?: ReactNode
  loading: boolean
  error: unknown
  children: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-4">
      <Link to={back} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" aria-hidden />
        {t('nav.analytics')}
      </Link>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">{title}</h1>
          {badges}
        </div>
        {actions}
      </div>
      {error ? <Alert>{errorMessage(t, error)}</Alert> : null}
      {loading && !error ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : (
        children
      )}
    </div>
  )
}

export function TotalsTiles({ totals }: { totals: Totals }) {
  const { t } = useTranslation()
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
      <StatTile label={t('analytics.tiles.sent')} value={totals.sent} />
      <StatTile label={t('analytics.tiles.failed')} value={totals.failed} tone="danger" />
      <StatTile label={t('analytics.tiles.skipped')} value={totals.skipped} />
      <StatTile label={t('analytics.tiles.queued')} value={totals.queued} hint={t('analytics.tiles.queuedHint')} />
      <StatTile label={t('analytics.tiles.successRate')} value={formatRate(totals.success_rate)} hint={t('analytics.tiles.successRateHint')} />
    </div>
  )
}
