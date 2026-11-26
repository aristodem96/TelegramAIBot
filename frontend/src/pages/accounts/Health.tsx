import { useQuery } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, HeartPulse, Lightbulb } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { api, unwrap } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime, formatRelative } from '@/lib/format'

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
        {health.advice.length > 0 && (
          <ul className="flex flex-col gap-1.5 rounded-md border bg-accent/30 p-3 text-sm">
            {health.advice.map((a) => (
              <li key={String(a.code)} className="flex items-start gap-2">
                <Lightbulb className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden />
                <span>
                  {t(`health.advice.${String(a.code)}`, {
                    ...a,
                    until:
                      a.code === 'frozen'
                        ? typeof a.until === 'string'
                          ? t('health.adviceUntil', { time: formatDateTime(a.until) })
                          : ''
                        : typeof a.until === 'string'
                          ? formatDateTime(a.until)
                          : undefined,
                    defaultValue: String(a.code),
                  })}
                  {a.code === 'frozen' && typeof a.appeal_url === 'string' && (
                    <>
                      {' '}
                      <a href={a.appeal_url} target="_blank" rel="noopener noreferrer" className="text-primary underline">
                        {t('frozen.appeal')}
                      </a>
                    </>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        {Object.keys(health.pace).length > 0 && (
          <div>
            <p className="mb-2 text-sm font-medium">{t('health.paceTitle')}</p>
            <ul className="flex flex-col gap-3 text-sm">
              {(['message', 'comment', 'direct', 'join'] as const).map((k) => {
                const safe = health.pace[k]
                const done = health.today[k] ?? 0
                const over = safe != null && done > safe
                const move = health.pace_moves[k] as { code?: string; from?: number | null; to?: number | null; used?: number } | undefined
                return (
                  <li key={k} className="flex flex-col gap-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                      <span>{t(`health.pace.${k}`)}</span>
                      <span className={`tabular-nums ${over ? 'font-medium text-destructive' : ''}`}>
                        {safe != null ? t('health.doneOfSafe', { done, safe }) : t('health.doneOnly', { done })}
                        {over && ` · ${t('health.over')}`}
                      </span>
                    </div>
                    {safe != null && (
                      <div className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden>
                        <div className={`h-full ${over ? 'bg-destructive' : 'bg-primary'}`} style={{ width: `${Math.min(100, (done / Math.max(safe, 1)) * 100)}%` }} />
                      </div>
                    )}
                    {move?.code && (
                      <span className="text-xs text-muted-foreground">
                        {t(`health.moves.${move.code}`, { from: move.from ?? '', to: move.to ?? '', used: move.used ?? 0, defaultValue: '' })}
                      </span>
                    )}
                  </li>
                )
              })}
            </ul>
            <p className="mt-2 text-xs text-muted-foreground">{t('health.paceHint')}</p>
          </div>
        )}
        <SentCounter sent={health.sent} line={health.line} />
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

const SENT_ROWS = ['all', 'message', 'comment', 'direct', 'reply'] as const
const SENT_WINDOWS = ['1h', '24h', '7d'] as const
type LineHere = { status?: string; line?: number | null; age?: string }

/** What the account has sent in the last hour, day and week (ADR-064), next to the service's line before a block for
 *  accounts of its age: the count over the line is red. */
function SentCounter({ sent, line }: { sent: Record<string, Record<string, number>>; line: Record<string, LineHere> }) {
  const { t } = useTranslation()
  if (!sent['24h']) return null
  const limitOf = (w: string) => {
    const l = line[w]
    return l && (l.status === 'found' || l.status === 'not_reached') && l.line != null ? l.line : null
  }
  const age = line['24h']?.age ?? line['1h']?.age
  const known = (['1h', '24h'] as const).filter((w) => limitOf(w) !== null)
  return (
    <div>
      <p className="mb-2 text-sm font-medium">{t('health.sentTitle')}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted-foreground">
            <tr>
              <th className="py-1 pr-3 text-left font-medium">{t('health.sentKind')}</th>
              {SENT_WINDOWS.map((w) => (
                <th key={w} className="px-2 py-1 text-right font-medium">
                  {t(`health.sentWindow.${w}`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {SENT_ROWS.map((k) => (
              <tr key={k} className={k === 'all' ? 'font-medium' : 'text-muted-foreground'}>
                <td className="py-0.5 pr-3">{t(`health.sentKinds.${k}`)}</td>
                {SENT_WINDOWS.map((w) => {
                  const n = sent[w]?.[k] ?? 0
                  const limit = k === 'all' && w !== '7d' ? limitOf(w) : null
                  const over = limit !== null && line[w]?.status === 'found' && n > limit
                  return (
                    <td key={w} className={`px-2 py-0.5 text-right tabular-nums ${over ? 'text-destructive' : ''}`}>
                      {n}
                      {limit !== null && <span className="text-xs font-normal text-muted-foreground"> / {limit}</span>}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        {known.length
          ? t('health.lineKnown', {
              age: t(`analytics.lines.age.${age}`),
              limits: known.map((w) => t('health.lineWindow', { n: limitOf(w), window: t(`analytics.lines.window.${w}`) })).join(', '),
            })
          : t('health.lineUnknown')}
      </p>
    </div>
  )
}
