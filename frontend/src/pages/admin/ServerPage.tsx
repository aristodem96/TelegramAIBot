import { AlertTriangle, CheckCircle2, Loader2, Siren } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatBytes, formatDateTime, formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'

import { useServer, type ServerStatus } from './queries'

type Level = 'ok' | 'warn' | 'critical'
const DAYS = [1, 7, 30] as const

const levelOf = (value: number | null | undefined, warn: number, critical: number): Level =>
  value == null ? 'ok' : value >= critical ? 'critical' : value >= warn ? 'warn' : 'ok'
const TONE: Record<Level, string> = { ok: 'bg-primary', warn: 'bg-amber-500', critical: 'bg-destructive' }

/** A horizontal bar with the two thresholds marked: where "plan an upgrade" starts and where it is urgent. */
function Bar({ percent, warn, critical, label }: { percent: number; warn: number; critical: number; label: string }) {
  const level = levelOf(percent, warn, critical)
  return (
    <div className="relative h-3 rounded bg-muted" role="progressbar" aria-label={label} aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}>
      <div className={cn('h-full rounded', TONE[level])} style={{ width: `${Math.min(percent, 100)}%` }} />
      <span className="absolute top-0 h-full w-px bg-amber-600/70" style={{ left: `${warn}%` }} aria-hidden />
      <span className="absolute top-0 h-full w-px bg-destructive/70" style={{ left: `${critical}%` }} aria-hidden />
    </div>
  )
}

function Metric({ title, level, children }: { title: string; level: Level; children: React.ReactNode }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between pb-2">
        <CardTitle className="text-base">{title}</CardTitle>
        {level !== 'ok' && <Badge variant={level === 'critical' ? 'danger' : 'warning'}>{t(`admin.server.level.${level}`)}</Badge>}
      </CardHeader>
      <CardContent className="flex flex-col gap-2 text-sm">{children}</CardContent>
    </Card>
  )
}

/** A line over time (0..max), with the "plan" and "urgent" levels drawn: shows whether the load is creeping up. */
function Trend({ title, values, max, warn, critical, format }: { title: string; values: (number | null)[]; max: number; warn: number; critical: number; format: (v: number) => string }) {
  const { t } = useTranslation()
  const points = values.map((v, i) => (v == null ? null : [(i / Math.max(values.length - 1, 1)) * 100, 100 - Math.min(v / max, 1) * 100] as const))
  const path = points.filter((p): p is readonly [number, number] => p !== null).map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const last = [...values].reverse().find((v) => v != null)
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between text-sm">
        <span className="font-medium">{title}</span>
        <span className="text-muted-foreground">{last != null ? format(last) : t('admin.server.noData')}</span>
      </div>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="h-24 w-full rounded border bg-muted/30" role="img" aria-label={title}>
        <line x1="0" x2="100" y1={100 - (warn / max) * 100} y2={100 - (warn / max) * 100} stroke="rgb(217 119 6)" strokeWidth="0.6" strokeDasharray="2 2" vectorEffect="non-scaling-stroke" />
        <line x1="0" x2="100" y1={100 - (critical / max) * 100} y2={100 - (critical / max) * 100} stroke="rgb(220 38 38)" strokeWidth="0.6" strokeDasharray="2 2" vectorEffect="non-scaling-stroke" />
        {path && <polyline points={path} fill="none" stroke="currentColor" className="text-primary" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />}
      </svg>
    </div>
  )
}

function Verdict({ data }: { data: ServerStatus }) {
  const { t } = useTranslation()
  const Icon = data.verdict === 'critical' ? Siren : data.verdict === 'warn' ? AlertTriangle : CheckCircle2
  const text = (r: ServerStatus['reasons'][number]) =>
    t(`admin.server.reason.${r.metric}`, { value: r.metric === 'load' ? r.value.toFixed(1) : Math.round(r.value), limit: r.limit })
  return (
    <Card className={cn(data.verdict === 'critical' && 'border-destructive', data.verdict === 'warn' && 'border-amber-500')}>
      <CardContent className="flex gap-3 pt-6">
        <Icon className={cn('mt-0.5 size-6 shrink-0', data.verdict === 'critical' ? 'text-destructive' : data.verdict === 'warn' ? 'text-amber-500' : 'text-primary')} aria-hidden />
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold">{t(`admin.server.verdict.${data.verdict}`)}</h2>
          {data.reasons.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('admin.server.okText')}</p>
          ) : (
            <>
              <ul className="list-disc pl-5 text-sm">
                {data.reasons.map((r) => (
                  <li key={r.metric}>
                    {text(r)} <span className="text-muted-foreground">({t(`admin.server.level.${r.level}`)})</span>
                  </li>
                ))}
              </ul>
              <p className="text-sm text-muted-foreground">
                {[...new Set(data.reasons.map((r) => (r.metric === 'forecast' ? 'disk' : r.metric === 'swap' ? 'memory' : r.metric)))].map((m) => t(`admin.server.advice.${m}`)).join(' ')}
              </p>
            </>
          )}
        </div>
      </CardContent>
    </Card>
  )
}

export function ServerPage() {
  const { t } = useTranslation()
  const [days, setDays] = useState<number>(7)
  const query = useServer(days)
  const d = query.data
  if (query.isPending) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  if (query.error || !d) return <Alert>{errorMessage(t, query.error)}</Alert>
  const th = d.thresholds
  const free = d.disk.total - d.disk.used
  const uptimeDays = d.uptime_seconds != null ? Math.floor(d.uptime_seconds / 86400) : null
  const forecast = d.forecast
  const forecastText = !forecast
    ? t('admin.server.forecastNone')
    : forecast.days_left == null
      ? t('admin.server.forecastFlat')
      : t('admin.server.forecastDays', { days: Math.round(forecast.days_left), perDay: formatBytes(forecast.bytes_per_day) })

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">{t('admin.server.intro')}</p>
      <Verdict data={d} />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Metric title={t('admin.server.disk')} level={levelOf(d.disk.percent, th.disk_warn, th.disk_critical)}>
          <Bar percent={d.disk.percent} warn={th.disk_warn} critical={th.disk_critical} label={t('admin.server.disk')} />
          <p>
            {t('admin.server.diskLine', { free: formatBytes(free), total: formatBytes(d.disk.total), percent: Math.round(d.disk.percent) })}
          </p>
          <p className={cn('text-xs', forecast?.days_left != null && forecast.days_left <= th.forecast_warn_days ? 'font-medium text-amber-600' : 'text-muted-foreground')}>{forecastText}</p>
        </Metric>

        <Metric title={t('admin.server.memory')} level={levelOf(d.memory?.percent, th.memory_warn, th.memory_critical)}>
          {d.memory ? (
            <>
              <Bar percent={d.memory.percent} warn={th.memory_warn} critical={th.memory_critical} label={t('admin.server.memory')} />
              <p>{t('admin.server.memoryLine', { used: formatBytes(d.memory.used), total: formatBytes(d.memory.total), percent: Math.round(d.memory.percent) })}</p>
              {d.swap && <p className="text-xs text-muted-foreground">{t('admin.server.swapLine', { used: formatBytes(d.swap.used), total: formatBytes(d.swap.total) })}</p>}
            </>
          ) : (
            <p className="text-muted-foreground">{t('admin.server.noHost')}</p>
          )}
        </Metric>

        <Metric title={t('admin.server.cpu')} level={levelOf(d.load?.per_cpu, th.load_warn, th.load_critical)}>
          {d.load ? (
            <>
              <p>{t('admin.server.loadLine', { perCpu: d.load.per_cpu.toFixed(2), cpus: d.load.cpus })}</p>
              <p className="text-xs text-muted-foreground">
                {t('admin.server.loadAverages', { a: d.load.load1.toFixed(2), b: d.load.load5.toFixed(2), c: d.load.load15.toFixed(2) })}
              </p>
            </>
          ) : (
            <p className="text-muted-foreground">{t('admin.server.noHost')}</p>
          )}
        </Metric>

        <Metric title={t('admin.server.database')} level="ok">
          <p>{d.database_bytes != null ? formatBytes(d.database_bytes) : '—'}</p>
          <ul className="text-xs text-muted-foreground">
            {d.database_tables.map((tb) => (
              <li key={tb.name} className="flex justify-between gap-2">
                <span className="truncate">{tb.name}</span>
                <span className="tabular-nums">{formatBytes(tb.bytes)}</span>
              </li>
            ))}
          </ul>
        </Metric>

        <Metric title="Redis" level="ok">
          <p>{d.redis_bytes != null ? formatBytes(d.redis_bytes) : '—'}</p>
        </Metric>

        <Metric title={t('admin.server.load')} level="ok">
          <p>{t('admin.server.accounts', { active: formatNumber(d.accounts_active), total: formatNumber(d.accounts_total) })}</p>
          {uptimeDays != null && <p className="text-xs text-muted-foreground">{t('admin.server.uptime', { days: uptimeDays })}</p>}
          <p className="text-xs text-muted-foreground">{t('admin.server.updated', { when: formatDateTime(d.taken_at) })}</p>
        </Metric>
      </div>

      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>{t('admin.server.trendTitle')}</CardTitle>
            <CardDescription>{d.samples_since ? t('admin.server.trendHint', { since: formatDateTime(d.samples_since) }) : t('admin.server.trendEmpty')}</CardDescription>
          </div>
          <div className="flex gap-1" role="group" aria-label={t('admin.server.period')}>
            {DAYS.map((n) => (
              <Button key={n} size="sm" variant={days === n ? 'default' : 'outline'} aria-pressed={days === n} onClick={() => setDays(n)}>
                {t('admin.server.days', { count: n })}
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-3">
          {d.series.length === 0 ? (
            <p className="text-sm text-muted-foreground md:col-span-3">{t('admin.server.trendEmpty')}</p>
          ) : (
            <>
              <Trend title={t('admin.server.disk')} values={d.series.map((p) => p.disk_percent)} max={100} warn={th.disk_warn} critical={th.disk_critical} format={(v) => `${Math.round(v)}%`} />
              <Trend title={t('admin.server.memory')} values={d.series.map((p) => p.mem_percent)} max={100} warn={th.memory_warn} critical={th.memory_critical} format={(v) => `${Math.round(v)}%`} />
              <Trend title={t('admin.server.cpu')} values={d.series.map((p) => p.load_per_cpu)} max={Math.max(th.load_critical * 1.5, ...d.series.map((p) => p.load_per_cpu ?? 0))} warn={th.load_warn} critical={th.load_critical} format={(v) => v.toFixed(2)} />
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.server.alertsTitle')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-2 text-sm">
          <p>
            <Badge variant={d.alerts_enabled ? 'success' : 'warning'}>{d.alerts_enabled ? t('admin.server.alertsOn') : t('admin.server.alertsOff')}</Badge>
          </p>
          <p className="text-muted-foreground">{d.alerts_enabled ? t('admin.server.alertsOnText') : t('admin.server.alertsOffText')}</p>
          <ul className="list-disc pl-5 text-muted-foreground">
            <li>{t('admin.server.thresholdDisk', { warn: th.disk_warn, critical: th.disk_critical })}</li>
            <li>{t('admin.server.thresholdMemory', { warn: th.memory_warn, critical: th.memory_critical })}</li>
            <li>{t('admin.server.thresholdLoad', { warn: th.load_warn, critical: th.load_critical })}</li>
            <li>{t('admin.server.thresholdForecast', { warn: th.forecast_warn_days, critical: th.forecast_critical_days })}</li>
          </ul>
        </CardContent>
      </Card>
    </div>
  )
}
