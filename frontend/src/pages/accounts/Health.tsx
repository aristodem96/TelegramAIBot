import { useQuery } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, HeartPulse } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { api, unwrap } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatRelative } from '@/lib/format'

type Zone = 'healthy' | 'risk' | 'critical'

export const zoneOf = (rating: number | null | undefined): Zone | null =>
  rating == null ? null : rating >= 70 ? 'healthy' : rating >= 40 ? 'risk' : 'critical'

const VARIANT = { healthy: 'success', risk: 'warning', critical: 'danger' } as const
const BAR = { healthy: 'bg-emerald-500', risk: 'bg-amber-500', critical: 'bg-destructive' } as const

function Trend({ value }: { value: number | null | undefined }) {
  const { t } = useTranslation()
  if (!value) return null
  const Icon = value > 0 ? ArrowUpRight : ArrowDownRight
  return (
    <span
      className={`inline-flex items-center text-xs ${value > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-destructive'}`}
      title={t('health.trend', { value: value > 0 ? `+${value}` : value })}
    >
      <Icon className="size-3.5" aria-hidden />
      {value > 0 ? `+${value}` : value}
    </span>
  )
}

/** The health rating in the accounts list (ADR-063): the number, the colour of its zone and the week's change. */
export function HealthBadge({ rating, trend }: { rating: number | null | undefined; trend?: number | null }) {
  const { t } = useTranslation()
  const zone = zoneOf(rating)
  if (zone == null) return <span className="text-xs text-muted-foreground">{t('health.none')}</span>
  return (
    <span className="inline-flex items-center gap-1.5" title={t(`health.zones.${zone}`)}>
      <Badge variant={VARIANT[zone]}>{rating}</Badge>
      <Trend value={trend} />
    </span>
  )
}

function useHealth(id: number) {
  return useQuery({
    queryKey: ['accounts', id, 'health'],
    queryFn: async () => unwrap(await api.GET('/api/v1/accounts/{account_id}/health', { params: { path: { account_id: id } } })),
    refetchInterval: 5 * 60_000,
  })
}

/** The health rating card of an account (ADR-063): the rating, 30 days of it, what costs and what helps. */
export function HealthCard({ accountId }: { accountId: number }) {
  const { t } = useTranslation()
  const health = useHealth(accountId).data
  if (!health) return null
  const zone = zoneOf(health.rating)
  const hurting = health.reasons.filter((r) => r.points < 0)
  const helping = health.reasons.filter((r) => r.points > 0)
  const learning = !health.model.learned
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <HeartPulse className="size-5" aria-hidden />
          {t('health.title')}
        </CardTitle>
        <CardDescription>{t('health.hint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {zone == null ? (
          <p className="text-sm text-muted-foreground">{t('health.notYet')}</p>
        ) : (
          <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
            <div>
              <p className="flex items-baseline gap-2">
                <span className="text-4xl font-semibold tabular-nums">{health.rating}</span>
                <span className="text-sm text-muted-foreground">/ 100</span>
                <Trend value={health.trend} />
              </p>
              <Badge variant={VARIANT[zone]}>{t(`health.zones.${zone}`)}</Badge>
              {health.risk != null && (
                <p className="mt-1 text-xs text-muted-foreground">{t('health.risk', { value: Math.round(health.risk * 100) })}</p>
              )}
            </div>
            {health.history.length > 1 && (
              <div className="flex h-16 min-w-40 flex-1 items-end gap-0.5" role="img" aria-label={t('health.history')}>
                {health.history.map((p) => {
                  const z = zoneOf(p.rating) ?? 'risk'
                  return (
                    <div
                      key={p.day}
                      className={`flex-1 rounded-sm ${BAR[z]}`}
                      style={{ height: `${Math.max(p.rating, 3)}%` }}
                      title={`${p.day}: ${p.rating}`}
                    />
                  )
                })}
              </div>
            )}
          </div>
        )}
        {(hurting.length > 0 || helping.length > 0) && (
          <div className="grid gap-3 sm:grid-cols-2">
            {hurting.length > 0 && (
              <div>
                <p className="mb-1 text-sm font-medium">{t('health.hurting')}</p>
                <ul className="flex flex-col gap-1 text-sm">
                  {hurting.map((r) => (
                    <li key={r.factor} className="flex justify-between gap-3">
                      <span>{t(`health.factors.${r.factor}`, { defaultValue: r.factor })}</span>
                      <span className="text-destructive tabular-nums">{r.points}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {helping.length > 0 && (
              <div>
                <p className="mb-1 text-sm font-medium">{t('health.helping')}</p>
                <ul className="flex flex-col gap-1 text-sm">
                  {helping.map((r) => (
                    <li key={r.factor} className="flex justify-between gap-3">
                      <span>{t(`health.factors.${r.factor}`, { defaultValue: r.factor })}</span>
                      <span className="text-emerald-600 tabular-nums dark:text-emerald-400">+{r.points}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
        <p className="text-xs text-muted-foreground">
          {learning
            ? t('health.learning', { have: health.model.incidents_learned, need: health.model.incidents_needed })
            : t('health.learned', { version: health.model.version })}
          {health.updated_at && ` · ${t('health.updated', { time: formatRelative(health.updated_at) })}`}
        </p>
      </CardContent>
    </Card>
  )
}
