import { Table2, BarChart3 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { formatDay, formatNumber } from '@/lib/format'

import type { SeriesPoint } from './queries'

type Key = 'sent' | 'failed' | 'skipped'
const KEYS: Key[] = ['sent', 'failed', 'skipped']
const COLOR: Record<Key, string> = { sent: 'var(--viz-sent)', failed: 'var(--viz-failed)', skipped: 'var(--viz-skipped)' }
const PLOT_HEIGHT = 176 // px, the plot only: the axis labels sit below it
const TICKS = 4

/** A round upper bound for the axis (1, 2, 5 × 10ⁿ) and its ticks. */
export function niceScale(max: number): { top: number; ticks: number[] } {
  if (max <= 0) return { top: 4, ticks: [0, 1, 2, 3, 4] }
  const rough = max / TICKS
  const pow = 10 ** Math.floor(Math.log10(rough))
  // Counts are whole numbers, so the step is too (a tick at 2.5 sends would be nonsense).
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= rough && Number.isInteger(s)) ?? 10 * pow
  return { top: step * TICKS, ticks: Array.from({ length: TICKS + 1 }, (_, i) => i * step) }
}

export function bucketLabel(t: string, bucket: 'hour' | 'day'): string {
  return bucket === 'hour' ? t.slice(11, 16) : formatDay(t)
}

function total(p: SeriesPoint) {
  return p.sent + p.failed + p.skipped
}

/**
 * Sends over time as stacked columns (sent / failed / skipped). One tooltip lists every series at the pointed bucket
 * (also on keyboard focus); the same numbers are in the table view, so nothing depends on hover.
 */
export function SeriesChart({
  points,
  bucket,
  busy = false,
}: {
  points: SeriesPoint[]
  bucket: 'hour' | 'day'
  busy?: boolean
}) {
  const { t } = useTranslation()
  const [view, setView] = useState<'chart' | 'table'>('chart')
  const [active, setActive] = useState<number | null>(null)
  const id = useId()
  const { top, ticks } = niceScale(Math.max(0, ...points.map(total)))
  const every = Math.max(1, Math.ceil(points.length / 8)) // at most ~8 labels on the x axis
  const empty = points.every((p) => total(p) === 0)

  return (
    <div className={busy ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label={t('analytics.chart.legend')}>
          {KEYS.map((k) => (
            <li key={k} className="flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: COLOR[k] }} aria-hidden />
              {t(`analytics.chart.${k}`)}
            </li>
          ))}
        </ul>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setView(view === 'chart' ? 'table' : 'chart')}
          aria-pressed={view === 'table'}
        >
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
                {KEYS.map((k) => (
                  <th key={k} className="px-3 py-2 text-right font-medium">
                    {t(`analytics.chart.${k}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.t} className="border-t">
                  <td className="px-3 py-1.5">{bucketLabel(p.t, bucket)}</td>
                  {KEYS.map((k) => (
                    <td key={k} className="px-3 py-1.5 text-right tabular-nums">
                      {formatNumber(p[k])}
                    </td>
                  ))}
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
              <div className="absolute inset-0 flex" role="group" aria-label={t('analytics.chart.title')} onPointerLeave={() => setActive(null)}>
                {points.map((p, i) => {
                  const sum = total(p)
                  return (
                    <div
                      key={p.t}
                      tabIndex={0}
                      className="relative flex min-w-0 flex-1 items-end justify-center outline-none focus-visible:bg-accent/60"
                      style={active === i ? { background: 'color-mix(in oklab, var(--viz-grid) 45%, transparent)' } : undefined}
                      aria-label={`${bucketLabel(p.t, bucket)}: ${KEYS.map((k) => `${t(`analytics.chart.${k}`)} ${p[k]}`).join(', ')}`}
                      aria-describedby={active === i ? `${id}-tip` : undefined}
                      onPointerEnter={() => setActive(i)}
                      onFocus={() => setActive(i)}
                      onBlur={() => setActive(null)}
                    >
                      <div className="flex w-full max-w-6 flex-col-reverse gap-[2px] px-px" style={{ height: `${(sum / top) * 100}%` }}>
                        {KEYS.map((k) => {
                          if (!p[k]) return null
                          const topmost = KEYS.slice(KEYS.indexOf(k) + 1).every((o) => !p[o])
                          return (
                            <div
                              key={k}
                              style={{ flex: p[k], background: COLOR[k], minHeight: 2, borderRadius: topmost ? '4px 4px 0 0' : 0 }}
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
                  className="pointer-events-none absolute top-0 z-10 w-44 -translate-y-1 rounded-md border bg-card p-2 text-xs shadow-md"
                  style={{
                    left: `${((active + 0.5) / points.length) * 100}%`,
                    transform: `translateX(${active > points.length / 2 ? '-105%' : '5%'}) translateY(-4px)`,
                  }}
                >
                  <p className="mb-1 text-muted-foreground">{bucketLabel(points[active].t, bucket)}</p>
                  {KEYS.map((k) => (
                    <p key={k} className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-muted-foreground">
                        <span className="inline-block h-0.5 w-3" style={{ background: COLOR[k] }} aria-hidden />
                        {t(`analytics.chart.${k}`)}
                      </span>
                      <strong className="font-semibold tabular-nums">{formatNumber(points[active][k])}</strong>
                    </p>
                  ))}
                </div>
              )}
              {empty && (
                <p className="absolute inset-0 flex items-center justify-center text-sm text-muted-foreground">
                  {t('analytics.chart.empty')}
                </p>
              )}
            </div>
          </div>
          <div className="mt-1.5 ml-11 flex text-[11px] text-muted-foreground" aria-hidden>
            {points.map((p, i) => (
              <span key={p.t} className="min-w-0 flex-1 text-center">
                {i % every === 0 ? (
                  // on a phone only every other label fits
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
