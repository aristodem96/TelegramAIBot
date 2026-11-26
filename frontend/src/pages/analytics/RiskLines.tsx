import { BarChart3, Table2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { components } from '@/api/schema'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatNumber } from '@/lib/format'

export type RiskLine = components['schemas']['RiskLine']
type Bucket = components['schemas']['RiskBucket']

const KINDS: RiskLine['kind'][] = ['all', 'message', 'comment', 'direct', 'reply']
const WINDOWS: RiskLine['window'][] = ['24h', '1h']
const AGES: RiskLine['age'][] = ['all', '0-7', '7-30', '30-90', '90+']
type Incident = NonNullable<RiskLine['incident']>
const BLOCKS: Incident[] = ['all', 'frozen'] // what counts as a block: any serious incident, or only a freeze (ADR-065)
const PLOT_HEIGHT = 160

const pct = (v: number) => `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`
const range = (b: Bucket) => (b.high === null ? `${b.low}+` : b.low === b.high ? `${b.low}` : `${b.low}–${b.high}`)

/** Above the line (a jump of the risk), up to it, or too few hours to trust the share: the bar's colour and a word. */
function bucketState(b: Bucket, line: RiskLine): 'below' | 'above' | 'few' {
  if (!b.enough) return 'few'
  if (line.status === 'found' && line.line !== null && b.low > line.line) return 'above'
  return 'below'
}
const STATE_COLOR = { below: 'var(--viz-sent)', above: 'var(--viz-failed)', few: 'var(--viz-skipped)' } as const

/** What the numbers say in one sentence: the line, no jump yet, or too little data. */
export function lineSentence(t: (key: string, o?: Record<string, unknown>) => string, line: RiskLine | undefined): string {
  if (!line) return t('analytics.lines.noSlice')
  const window = t(`analytics.lines.window.${line.window}`)
  if (line.status === 'few_data') return t('analytics.lines.fewData', { n: line.incidents })
  const base = pct(line.base_risk ?? 0)
  if (line.status === 'not_reached') return t('analytics.lines.notReached', { line: line.line, window, base })
  const jump = line.buckets.find((b) => b.enough && line.line !== null && b.low > line.line)
  return t('analytics.lines.found', { line: line.line, window, base, risk: pct(jump?.risk ?? 0) })
}

/**
 * The line before a block (ADR-064): for each load (sends in the hour / day before), how often a block came within the
 * next 24 hours. Pick the kind of send, the window and the age of the accounts; the bars above the line are red. One
 * series, so no legend box beyond the three bar states; the table view has the same numbers.
 */
export function RiskLines({ lines }: { lines: RiskLine[] }) {
  const { t } = useTranslation()
  const id = useId()
  const [kind, setKind] = useState<RiskLine['kind']>('all')
  const [window, setWindow] = useState<RiskLine['window']>('24h')
  const [age, setAge] = useState<RiskLine['age']>('all')
  const [incident, setIncident] = useState<Incident>('all')
  const [view, setView] = useState<'chart' | 'table'>('chart')
  const [active, setActive] = useState<number | null>(null)
  const line = lines.find((l) => l.kind === kind && l.window === window && l.age === age && (l.incident ?? 'all') === incident)
  const buckets = (line?.buckets ?? []).filter((b) => b.low > 0) // idle hours say nothing about the line
  const top = Math.max(0.05, ...buckets.map((b) => b.risk)) * 1.1
  const cut = line?.status === 'found' ? buckets.findIndex((b) => line.line !== null && b.low > line.line) : -1
  const shown = active === null ? null : buckets[active]

  const picker = <T extends string>(label: string, value: T, options: T[], set: (v: T) => void, key: string) => (
    <div className="flex min-w-36 flex-1 flex-col gap-1 sm:flex-none">
      <Label htmlFor={`${id}-${key}`} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <Select id={`${id}-${key}`} value={value} onChange={(e) => set(e.target.value as T)} className="h-9">
        {options.map((o) => (
          <option key={o} value={o}>
            {t(`analytics.lines.${key}.${o}`)}
          </option>
        ))}
      </Select>
    </div>
  )

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3">
        {picker(t('analytics.lines.kindLabel'), kind, KINDS, setKind, 'kind')}
        {picker(t('analytics.lines.windowLabel'), window, WINDOWS, setWindow, 'window')}
        {picker(t('analytics.lines.ageLabel'), age, AGES, setAge, 'age')}
        {picker(t('analytics.lines.incidentLabel'), incident, BLOCKS, setIncident, 'incident')}
        <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setView(view === 'chart' ? 'table' : 'chart')} aria-pressed={view === 'table'}>
          {view === 'chart' ? <Table2 /> : <BarChart3 />}
          {view === 'chart' ? t('analytics.chart.asTable') : t('analytics.chart.asChart')}
        </Button>
      </div>

      <p className={`text-sm ${line?.status === 'found' ? 'font-medium' : 'text-muted-foreground'}`} role="status">
        {lineSentence(t, line)}
      </p>

      {line && buckets.some((b) => b.windows > 0) && (
        <>
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label={t('analytics.chart.legend')}>
            {(['below', 'above', 'few'] as const).map((s) => (
              <li key={s} className="flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: STATE_COLOR[s] }} aria-hidden />
                {t(`analytics.lines.state.${s}`)}
              </li>
            ))}
          </ul>

          {view === 'table' ? (
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full text-sm">
                <thead className="bg-card text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">{t('analytics.lines.cols.load', { window: t(`analytics.lines.window.${window}`) })}</th>
                    <th className="px-3 py-2 text-right font-medium">{t('analytics.lines.cols.hours')}</th>
                    <th className="px-3 py-2 text-right font-medium">{t('analytics.lines.cols.blocks')}</th>
                    <th className="px-3 py-2 text-right font-medium">{t('analytics.lines.cols.risk')}</th>
                    <th className="px-3 py-2 font-medium">{t('analytics.lines.cols.state')}</th>
                  </tr>
                </thead>
                <tbody>
                  {buckets.map((b) => (
                    <tr key={b.low} className="border-t">
                      <td className="px-3 py-1.5 tabular-nums">{range(b)}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{formatNumber(b.windows)}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{formatNumber(b.incidents)}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{b.windows ? pct(b.risk) : '—'}</td>
                      <td className="px-3 py-1.5 text-muted-foreground">{t(`analytics.lines.state.${bucketState(b, line)}`)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div>
              <div className="flex gap-2">
                <div className="relative w-10 shrink-0 text-right text-[11px] text-muted-foreground" style={{ height: PLOT_HEIGHT }} aria-hidden>
                  {[0, 0.5, 1].map((f) => (
                    <span key={f} className="absolute right-0 -translate-y-1/2 tabular-nums" style={{ bottom: `${f * 100}%` }}>
                      {pct(top * f)}
                    </span>
                  ))}
                </div>
                <div className="relative min-w-0 flex-1" style={{ height: PLOT_HEIGHT }}>
                  {[0, 0.5, 1].map((f) => (
                    <div key={f} className="absolute inset-x-0 border-t" style={{ bottom: `${f * 100}%`, borderColor: f === 0 ? 'var(--viz-axis)' : 'var(--viz-grid)' }} aria-hidden />
                  ))}
                  <div className="absolute inset-0 flex gap-[2px]" role="group" aria-label={t('analytics.lines.chartTitle')} onPointerLeave={() => setActive(null)}>
                    {buckets.map((b, i) => {
                      const state = bucketState(b, line)
                      return (
                        <div
                          key={b.low}
                          tabIndex={0}
                          className="relative flex min-w-0 flex-1 items-end justify-center outline-none focus-visible:bg-accent/60"
                          style={active === i ? { background: 'color-mix(in oklab, var(--viz-grid) 45%, transparent)' } : undefined}
                          aria-label={`${range(b)}: ${b.windows ? pct(b.risk) : '—'}, ${t(`analytics.lines.state.${state}`)}`}
                          aria-describedby={active === i ? `${id}-tip` : undefined}
                          onPointerEnter={() => setActive(i)}
                          onFocus={() => setActive(i)}
                          onBlur={() => setActive(null)}
                        >
                          {i === cut && (
                            <div className="absolute inset-y-0 -left-[2px] border-l-2 border-dashed" style={{ borderColor: 'var(--viz-ink)' }} aria-hidden>
                              <span className="absolute -top-0.5 left-1 text-[11px] whitespace-nowrap text-muted-foreground">
                                {t('analytics.lines.marker', { line: line.line })}
                              </span>
                            </div>
                          )}
                          {b.windows > 0 && (
                            <div
                              className="w-full max-w-10 rounded-t-[4px]"
                              style={{ height: `max(2px, ${(b.risk / top) * 100}%)`, background: STATE_COLOR[state], opacity: state === 'few' ? 0.7 : 1 }}
                            />
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              </div>
              <div className="ml-12 flex gap-[2px] pt-1 text-[11px] text-muted-foreground" aria-hidden>
                {buckets.map((b) => (
                  <span key={b.low} className="min-w-0 flex-1 truncate text-center tabular-nums">
                    {range(b)}
                  </span>
                ))}
              </div>
              <p id={`${id}-tip`} className="mt-2 min-h-5 text-xs text-muted-foreground" aria-live="polite">
                {shown
                  ? t('analytics.lines.tip', {
                      range: range(shown),
                      window: t(`analytics.lines.window.${window}`),
                      hours: formatNumber(shown.windows),
                      blocks: shown.incidents,
                      risk: shown.windows ? pct(shown.risk) : '—',
                    })
                  : t('analytics.lines.axis', { window: t(`analytics.lines.window.${window}`) })}
              </p>
            </div>
          )}
          <p className="text-xs text-muted-foreground">{t('analytics.lines.howToRead', { accounts: line.accounts, incidents: line.incidents })}</p>
        </>
      )}
    </div>
  )
}
