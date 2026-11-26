import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Alert } from '@/components/ui/alert'
import { errorMessage } from '@/api/errors'
import { formatNumber } from '@/lib/format'

import { ACTION_COLOR, ACTIONS, Glyph, IncidentLegend, Swatch } from './activity'
import { Section } from './common'
import type { usePeriod } from './period'
import { useLimits, type ActionKind, type Limits, type Spread } from './queries'
import { RiskLines } from './RiskLines'

const FEW = 5 // fewer incidents than this are an anecdote, not a pattern

/** One row of numbers on a shared scale: the thin line = min..max, the thick bar = the middle half, the tick = the median. */
function SpreadBar({ spread, scale, color, label }: { spread: Spread; scale: number; color: string; label: string }) {
  const pct = (v: number) => `${Math.min(100, (v / scale) * 100)}%`
  return (
    <div className="flex items-center gap-3">
      <div
        className="relative h-4 min-w-0 flex-1"
        role="img"
        aria-label={`${label}: ${spread.min}–${spread.max}, ${spread.median}`}
      >
        <div className="absolute inset-x-0 top-1/2 h-px" style={{ background: 'var(--viz-axis)' }} />
        <div className="absolute top-1/2 h-px -translate-y-1/2" style={{ left: pct(spread.min), width: `calc(${pct(spread.max)} - ${pct(spread.min)})`, background: color }} />
        <div
          className="absolute top-1/2 h-2.5 -translate-y-1/2 rounded-[3px]"
          style={{ left: pct(spread.p25), width: `max(3px, calc(${pct(spread.p75)} - ${pct(spread.p25)}))`, background: color, opacity: 0.55 }}
        />
        <div className="absolute top-0 h-4 w-0.5 rounded-full" style={{ left: pct(spread.median), background: color }} />
      </div>
      <span className="w-32 shrink-0 text-right text-xs tabular-nums">
        <strong className="font-semibold">{formatNumber(spread.median)}</strong>{' '}
        <span className="text-muted-foreground">
          ({formatNumber(spread.min)}–{formatNumber(spread.max)})
        </span>
      </span>
    </div>
  )
}

/** Across the accounts: what is typical before each kind of incident, and how a day with trouble differs from a quiet day. */
export function LimitsTab({ period }: { period: ReturnType<typeof usePeriod> }) {
  const { t } = useTranslation()
  const limits = useLimits(period.query)
  const data = limits.data

  if (limits.isPending) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden /> {t('common.loading')}
      </p>
    )
  }
  if (limits.error) return <Alert>{errorMessage(t, limits.error)}</Alert>
  if (!data) return null
  return <LimitsView data={data} />
}

/** The numbers of the limits view, for the user's accounts (Analytics) or every account of the service (admin). */
export function LimitsView({ data, service = false }: { data: Omit<Limits, 'lines'> & { lines?: Limits['lines'] }; service?: boolean }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-4">
      <Alert variant="info">{t(service ? 'analytics.lines.serviceIntro' : 'analytics.limits.intro')}</Alert>
      <Section title={t('analytics.lines.title')} hint={t('analytics.lines.hint')}>
        <RiskLines lines={data.lines ?? []} />
      </Section>
      <IncidentLegend />
      {data.incidents === 0 ? (
        <Section title={t('analytics.limits.beforeTitle')}>
          <p className="text-sm text-muted-foreground">{t('analytics.limits.noneInPeriod', { n: data.accounts })}</p>
        </Section>
      ) : (
        <Section title={t('analytics.limits.beforeTitle')} hint={t('analytics.limits.beforeHint')}>
          <div className="grid gap-4 lg:grid-cols-2">
            {data.kinds.map((k) => {
              const shown = ACTIONS.filter((a) => k.before_24h[a])
              const scale = Math.max(1, ...shown.map((a) => k.before_24h[a]!.max))
              return (
                <div key={k.kind} className="flex flex-col gap-2 rounded-md border p-3">
                  <div>
                    <p className="flex items-center gap-1.5 font-medium">
                      <Glyph kind={k.kind} />
                      {t(`analytics.limits.kind.${k.kind}`)}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {t('analytics.limits.kindSummary', { incidents: k.incidents, accounts: k.accounts })}
                    </p>
                    {k.incidents < FEW && <p className="text-xs text-muted-foreground">{t('analytics.limits.few')}</p>}
                  </div>
                  {shown.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t('analytics.limits.nothingBefore')}</p>
                  ) : (
                    shown.map((a) => (
                      <div key={a}>
                        <p className="mb-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                          <Swatch action={a} />
                          {t(`analytics.limits.action.${a}`)}
                        </p>
                        <SpreadBar spread={k.before_24h[a]!} scale={scale} color={ACTION_COLOR[a]} label={t(`analytics.limits.action.${a}`)} />
                      </div>
                    ))
                  )}
                </div>
              )
            })}
          </div>
          <p className="text-xs text-muted-foreground">{t('analytics.limits.howToRead')}</p>
        </Section>
      )}

      <Section title={t('analytics.limits.daysTitle')} hint={t('analytics.limits.daysHint')}>
        {data.days.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('analytics.limits.noActions')}</p>
        ) : (
          <>
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label={t('analytics.chart.legend')}>
              <li className="flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: 'var(--viz-sent)' }} aria-hidden />
                {t('analytics.limits.okDay')}
              </li>
              <li className="flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: 'var(--viz-failed)' }} aria-hidden />
                {t('analytics.limits.troubleDay')}
              </li>
            </ul>
            <div className="flex flex-col gap-4">
              {data.days.map((d) => {
                const scale = Math.max(1, d.ok.spread?.max ?? 0, d.trouble.spread?.max ?? 0)
                const action: ActionKind = d.action
                return (
                  <div key={action} className="flex flex-col gap-1">
                    <p className="flex items-center gap-1.5 text-sm font-medium">
                      <Swatch action={action} />
                      {t(`analytics.limits.action.${action}`)}
                    </p>
                    {(
                      [
                        ['ok', d.ok, 'var(--viz-sent)'],
                        ['trouble', d.trouble, 'var(--viz-failed)'],
                      ] as const
                    ).map(([key, stats, color]) => (
                      <div key={key} className="grid grid-cols-[7rem_1fr] items-center gap-3 sm:grid-cols-[10rem_1fr]">
                        <span className="text-xs text-muted-foreground">{t('analytics.limits.daysCount', { label: t(`analytics.limits.${key}Day`), n: stats.days })}</span>
                        {stats.spread ? (
                          <SpreadBar spread={stats.spread} scale={scale} color={color} label={t(`analytics.limits.${key}Day`)} />
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </div>
                    ))}
                  </div>
                )
              })}
            </div>
            <p className="text-xs text-muted-foreground">{t('analytics.limits.howToRead')}</p>
          </>
        )}
      </Section>
    </div>
  )
}
