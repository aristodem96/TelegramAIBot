import { BarChart3, Table2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { formatNumber } from '@/lib/format'

import { ACTION_COLOR, ACTIONS, ActionLegend, Glyph, IncidentLegend, INCIDENT_GLYPH } from './activity'
import type { AccountActivity, ActionKind } from './queries'
import { bucketLabel, niceScale } from './SeriesChart'

const PLOT_HEIGHT = 176
const MAX_GLYPHS = 3

const total = (p: Record<ActionKind, number>) => ACTIONS.reduce((s, a) => s + p[a], 0)

/**
 * What the account did over time (stacked columns by kind of action) and, in a strip under the columns, when Telegram
 * limited it (a shape per kind of incident). One tooltip lists the amounts and the incidents of the pointed bucket;
 * the table view has the same numbers, so nothing depends on colour or hover.
 */
export function ActivityChart({ data, busy = false }: { data: AccountActivity; busy?: boolean }) {
  const { t } = useTranslation()
  const id = useId()
  const [view, setView] = useState<'chart' | 'table'>('chart')
  const [active, setActive] = useState<number | null>(null)
  const points = data.series
  const bucket = data.period.bucket
  const { top, ticks } = niceScale(Math.max(0, ...points.map(total)))
  const every = Math.max(1, Math.ceil(points.length / 8))
  const empty = points.every((p) => total(p) === 0) && data.markers.length === 0
  const incidentsAt = (key: string) => data.markers.filter((m) => m.t === key)

  return (
    <div className={busy ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-col gap-1.5">
          <ActionLegend />
          <IncidentLegend />
        </div>
        <Button variant="ghost" size="sm" onClick={() => setView(view === 'chart' ? 'table' : 'chart')} aria-pressed={view === 'table'}>
          {view === 'chart' ? <Table2 /> : <BarChart3 />}
          {view === 'chart' ? t('analytics.chart.asTable') : t('analytics.chart.asChart')}
        </Button>
      </div>

      {view === 'table' ? (
        <div className="max-h-72 overflow-auto rounded-md border">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-card text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('analytics.chart.time')}</th>
                {ACTIONS.map((a) => (
                  <th key={a} className="px-3 py-2 text-right font-medium">
                    {t(`analytics.limits.action.${a}`)}
                  </th>
                ))}
                <th className="px-3 py-2 font-medium">{t('analytics.limits.incidents')}</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.t} className="border-t">
                  <td className="px-3 py-1.5 whitespace-nowrap">{bucketLabel(p.t, bucket)}</td>
                  {ACTIONS.map((a) => (
                    <td key={a} className="px-3 py-1.5 text-right tabular-nums">
                      {formatNumber(p[a])}
                    </td>
                  ))}
                  <td className="px-3 py-1.5">
                    {incidentsAt(p.t).map((m, i) => (
                      <span key={i} className="mr-2 inline-flex items-center gap-1 whitespace-nowrap">
                        <Glyph kind={m.kind} />
                        {t(`analytics.limits.kind.${m.kind}`)}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div>
          <div className="flex gap-2 pt-2">
            <div className="relative w-9 shrink-0 text-right text-[11px] text-muted-foreground" style={{ height: PLOT_HEIGHT }} aria-hidden>
              {ticks.map((v) => (
                <span key={v} className="absolute right-0 -translate-y-1/2 tabular-nums" style={{ bottom: `${(v / top) * 100}%` }}>
                  {formatNumber(v)}
                </span>
              ))}
            </div>
            <div className="relative min-w-0 flex-1" style={{ height: PLOT_HEIGHT }}>
              {ticks.map((v) => (
                <div
                  key={v}
                  className="absolute inset-x-0 border-t"
                  style={{ bottom: `${(v / top) * 100}%`, borderColor: v === 0 ? 'var(--viz-axis)' : 'var(--viz-grid)' }}
                  aria-hidden
                />
              ))}
              <div className="absolute inset-0 flex" role="group" aria-label={t('analytics.limits.chartTitle')} onPointerLeave={() => setActive(null)}>
                {points.map((p, i) => {
                  const sum = total(p)
                  const found = incidentsAt(p.t)
                  return (
                    <div
                      key={p.t}
                      tabIndex={0}
                      className="relative flex min-w-0 flex-1 items-end justify-center outline-none focus-visible:bg-accent/60"
                      style={active === i ? { background: 'color-mix(in oklab, var(--viz-grid) 45%, transparent)' } : undefined}
                      aria-label={`${bucketLabel(p.t, bucket)}: ${ACTIONS.filter((a) => p[a]).map((a) => `${t(`analytics.limits.action.${a}`)} ${p[a]}`).join(', ') || '0'}${found.length ? `; ${found.map((m) => t(`analytics.limits.kind.${m.kind}`)).join(', ')}` : ''}`}
                      aria-describedby={active === i ? `${id}-tip` : undefined}
                      onPointerEnter={() => setActive(i)}
                      onFocus={() => setActive(i)}
                      onBlur={() => setActive(null)}
                    >
                      <div className="flex w-full max-w-6 flex-col-reverse gap-[2px] px-px" style={{ height: `${(sum / top) * 100}%` }}>
                        {ACTIONS.map((a) => {
                          if (!p[a]) return null
                          const topmost = ACTIONS.slice(ACTIONS.indexOf(a) + 1).every((o) => !p[o])
                          return (
                            <div
                              key={a}
                              style={{ flex: p[a], background: ACTION_COLOR[a], minHeight: 2, borderRadius: topmost ? '4px 4px 0 0' : 0 }}
                            />
                          )
                        })}
                      </div>
                    </div>
                  )
                })}
              </div>
              {active !== null && points[active] && (
                <div
                  id={`${id}-tip`}
                  role="tooltip"
                  className="pointer-events-none absolute top-0 z-10 w-52 rounded-md border bg-card p-2 text-xs shadow-md"
                  style={{
                    left: `${((active + 0.5) / points.length) * 100}%`,
                    transform: `translateX(${active > points.length / 2 ? '-105%' : '5%'}) translateY(-4px)`,
                  }}
                >
                  <p className="mb-1 text-muted-foreground">{bucketLabel(points[active].t, bucket)}</p>
                  {ACTIONS.map((a) => (
                    <p key={a} className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-muted-foreground">
                        <span className="inline-block h-0.5 w-3" style={{ background: ACTION_COLOR[a] }} aria-hidden />
                        {t(`analytics.limits.action.${a}`)}
                      </span>
                      <strong className="font-semibold tabular-nums">{formatNumber(points[active][a])}</strong>
                    </p>
                  ))}
                  {incidentsAt(points[active].t).map((m, i) => (
                    <p key={i} className="mt-1 flex items-center gap-1.5 border-t pt-1">
                      <Glyph kind={m.kind} />
                      {t(`analytics.limits.kind.${m.kind}`)}
                    </p>
                  ))}
                </div>
              )}
              {empty && (
                <p className="absolute inset-0 flex items-center justify-center text-sm text-muted-foreground">
                  {t('analytics.limits.empty')}
                </p>
              )}
            </div>
          </div>
          <div className="ml-11 mt-1 flex h-4 text-xs" aria-hidden>
            {points.map((p) => {
              const found = incidentsAt(p.t)
              return (
                <span key={p.t} className="min-w-0 flex-1 text-center leading-4" style={{ color: 'var(--viz-failed)' }}>
                  {found.slice(0, MAX_GLYPHS).map((m, i) => (
                    <span key={i}>{INCIDENT_GLYPH[m.kind]}</span>
                  ))}
                  {found.length > MAX_GLYPHS && <span className="text-[10px]">+</span>}
                </span>
              )
            })}
          </div>
          <div className="ml-11 flex text-[11px] text-muted-foreground" aria-hidden>
            {points.map((p, i) => (
              <span key={p.t} className="min-w-0 flex-1 text-center">
                {i % every === 0 ? (
                  <span className={`whitespace-nowrap ${i % (every * 2) === 0 ? 'inline-block' : 'hidden sm:inline-block'}`}>
                    {bucketLabel(p.t, bucket)}
                  </span>
                ) : null}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
