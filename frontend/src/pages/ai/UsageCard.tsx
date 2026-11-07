import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { formatDay, formatNumber } from '@/lib/format'

import { useUsage } from './queries'
import { barWidths, cacheShare, PERIODS } from './state'

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-md border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

export function UsageCard() {
  const { t } = useTranslation()
  const [days, setDays] = useState<number>(30)
  const usage = useUsage(days)
  const u = usage.data
  const widths = barWidths(u?.by_day.map((d) => d.tokens) ?? [])

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <CardTitle>{t('ai.usage.title')}</CardTitle>
          <CardDescription>{t('ai.usage.description')}</CardDescription>
        </div>
        <Select aria-label={t('ai.usage.period')} className="w-44" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {PERIODS.map((p) => (
            <option key={p} value={p}>
              {t('ai.usage.lastDays', { count: p })}
            </option>
          ))}
        </Select>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {usage.error && <Alert>{errorMessage(t, usage.error)}</Alert>}
        {usage.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : u && u.requests === 0 ? (
          <p className="text-sm text-muted-foreground">{t('ai.usage.empty')}</p>
        ) : u ? (
          <>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label={t('ai.usage.total')} value={formatNumber(u.total)} />
              <Stat label={t('ai.usage.requests')} value={formatNumber(u.requests)} />
              <Stat label={t('ai.usage.input')} value={formatNumber(u.input_tokens)} hint={t('ai.usage.cached', { percent: cacheShare(u), tokens: formatNumber(u.cache_read_tokens) })} />
              <Stat label={t('ai.usage.output')} value={formatNumber(u.output_tokens)} />
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <div>
                <h3 className="mb-2 text-sm font-medium">{t('ai.usage.byKind')}</h3>
                <ul className="flex flex-col gap-1 text-sm">
                  {u.by_kind.map((k) => (
                    <li key={k.kind} className="flex justify-between gap-3">
                      <span>{t(`ai.usage.kinds.${k.kind}`, { defaultValue: k.kind })}</span>
                      <span className="text-muted-foreground tabular-nums">
                        {formatNumber(k.tokens)} · {t('ai.usage.times', { count: k.requests })}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="mb-2 text-sm font-medium">{t('ai.usage.byDay')}</h3>
                <ul className="flex max-h-48 flex-col gap-1 overflow-y-auto text-xs">
                  {u.by_day.map((d, i) => (
                    <li key={d.day} className="flex items-center gap-2">
                      <span className="w-14 shrink-0 text-muted-foreground">{formatDay(d.day)}</span>
                      <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted" aria-hidden>
                        <div className="h-full bg-primary" style={{ width: `${widths[i]}%` }} />
                      </div>
                      <span className="w-16 shrink-0 text-right tabular-nums">{formatNumber(d.tokens)}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </>
        ) : null}
      </CardContent>
    </Card>
  )
}
