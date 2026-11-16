import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { components } from '@/api/schema'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'

import { useUpdateLink } from './queries'

type Funnel = components['schemas']['Funnel']
type LinkOut = components['schemas']['LinkOut']
export type SourceRow = components['schemas']['SourceRow']

const num = (v: string | number | null | undefined) => (v === null || v === undefined ? null : Number(v))

export function money(v: string | number | null | undefined): string {
  const n = num(v)
  return n === null ? '—' : `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

/** Revenue minus cost, and the cost of one registration / one paying user (ADR-054). */
export function economics(f: Funnel, costUsd: string | number | null | undefined) {
  const cost = num(costUsd)
  const revenue = Number(f.revenue)
  return {
    cost,
    revenue,
    profit: cost === null ? null : revenue - cost,
    perRegistration: cost !== null && f.registrations > 0 ? cost / f.registrations : null,
    perPaid: cost !== null && f.paid > 0 ? cost / f.paid : null,
  }
}

function Stat({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: 'good' | 'bad' }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn('mt-1 text-xl font-semibold tabular-nums', tone === 'good' && 'text-emerald-600 dark:text-emerald-400', tone === 'bad' && 'text-destructive')}>
        {value}
      </p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

const pct = (part: number, whole: number) => (whole > 0 ? `${Math.round((part / whole) * 100)}%` : '—')

/** Registrations → confirmed → connected an account → started a campaign → paid → money, with the cost. */
export function FunnelStats({ funnel, costUsd }: { funnel: Funnel; costUsd?: string | number | null }) {
  const { t } = useTranslation()
  const e = economics(funnel, costUsd)
  const r = funnel.registrations
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
      <Stat label={t('admin.traffic.registrations')} value={formatNumber(r)} />
      <Stat label={t('admin.traffic.verified')} value={formatNumber(funnel.verified)} hint={pct(funnel.verified, r)} />
      <Stat label={t('admin.traffic.connected')} value={formatNumber(funnel.connected)} hint={pct(funnel.connected, r)} />
      <Stat label={t('admin.traffic.launched')} value={formatNumber(funnel.launched)} hint={pct(funnel.launched, r)} />
      <Stat label={t('admin.traffic.paid')} value={formatNumber(funnel.paid)} hint={pct(funnel.paid, r)} />
      <Stat label={t('admin.traffic.revenue')} value={money(e.revenue)} />
      <Stat label={t('admin.traffic.cost')} value={money(e.cost)} />
      <Stat label={t('admin.traffic.perRegistration')} value={money(e.perRegistration)} />
      <Stat label={t('admin.traffic.perPaid')} value={money(e.perPaid)} />
      <Stat
        label={t('admin.traffic.profit')}
        value={money(e.profit)}
        tone={e.profit === null ? undefined : e.profit >= 0 ? 'good' : 'bad'}
        hint={e.profit === null ? t('admin.traffic.noCost') : undefined}
      />
    </div>
  )
}

/** What the placement of a link cost (UAH or USD); empty = free or unknown. */
export function CostEditor({ link }: { link: LinkOut }) {
  const { t } = useTranslation()
  const update = useUpdateLink(link.id)
  const [cost, setCost] = useState(link.cost === null ? '' : String(Number(link.cost)))
  const [currency, setCurrency] = useState<'UAH' | 'USD'>(link.cost_currency)
  useEffect(() => {
    setCost(link.cost === null ? '' : String(Number(link.cost)))
    setCurrency(link.cost_currency)
  }, [link.cost, link.cost_currency])
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault()
        const value = cost.trim().replace(',', '.')
        update.mutate(value ? { cost: value, cost_currency: currency, clear_cost: false } : { clear_cost: true, cost_currency: currency })
      }}
    >
      <div className="flex flex-col gap-1">
        <Label htmlFor="link-cost">{t('admin.traffic.costLabel')}</Label>
        <Input id="link-cost" inputMode="decimal" className="w-32" placeholder="0" value={cost} onChange={(e) => setCost(e.target.value)} />
      </div>
      <Select aria-label={t('admin.traffic.currency')} className="w-24" value={currency} onChange={(e) => setCurrency(e.target.value as 'UAH' | 'USD')}>
        <option value="UAH">грн</option>
        <option value="USD">$</option>
      </Select>
      <Button type="submit" variant="outline" disabled={update.isPending}>
        {t('admin.traffic.saveCost')}
      </Button>
      {update.error && <Alert>{errorMessage(t, update.error)}</Alert>}
    </form>
  )
}

const PERIODS = [7, 30, 90, 0] as const
const SOURCES = ['admin', 'links', 'sources'] as const

function useSources(days: number) {
  return useQuery({
    queryKey: [...SOURCES, days],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/links/sources', { params: { query: { days } } })),
  })
}

/** «Sources»: where the users of the period came from, by kind / source / medium / campaign (ADR-054). */
export function SourcesReport() {
  const { t } = useTranslation()
  const [days, setDays] = useState<number>(30)
  const report = useSources(days)
  const client = useQueryClient()
  const [rate, setRate] = useState('')
  const saveRate = useMutation({
    mutationFn: async (value: string) => unwrap(await api.PUT('/api/v1/admin/links/rate', { body: { uah_per_usd: value } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['admin', 'links'] })
      setRate('')
    },
  })
  const data = report.data

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex gap-1" role="group" aria-label={t('admin.traffic.period')}>
          {PERIODS.map((p) => (
            <Button key={p} size="sm" variant={days === p ? 'default' : 'outline'} onClick={() => setDays(p)}>
              {p ? t('admin.traffic.days', { count: p }) : t('admin.traffic.allTime')}
            </Button>
          ))}
        </div>
        <form
          className="ml-auto flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (rate.trim()) saveRate.mutate(rate.trim().replace(',', '.'))
          }}
        >
          <div className="flex flex-col gap-1">
            <Label htmlFor="uah-rate">{t('admin.traffic.rate')}</Label>
            <Input id="uah-rate" inputMode="decimal" className="w-28" placeholder={data ? String(Number(data.uah_per_usd)) : ''} value={rate} onChange={(e) => setRate(e.target.value)} />
          </div>
          <Button type="submit" size="sm" variant="outline" disabled={saveRate.isPending || !rate.trim()}>
            {t('admin.traffic.saveRate')}
          </Button>
        </form>
      </div>
      {saveRate.error && <Alert>{errorMessage(t, saveRate.error)}</Alert>}
      <p className="text-sm text-muted-foreground">{t('admin.traffic.hint')}</p>

      {report.isPending ? (
        <Loader2 className="size-4 animate-spin" />
      ) : report.error || !data ? (
        <Alert>{errorMessage(t, report.error)}</Alert>
      ) : (
        <>
          <FunnelStats funnel={data.total} costUsd={sumCost(data.rows)} />
          <Card>
            <CardHeader>
              <CardTitle>{t('admin.traffic.tableTitle')}</CardTitle>
              <CardDescription>{t('admin.traffic.tableHint')}</CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              {data.rows.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t('admin.traffic.empty')}</p>
              ) : (
                <table className="w-full text-left text-sm">
                  <thead className="border-b text-xs text-muted-foreground uppercase">
                    <tr>
                      <th className="p-2">{t('admin.traffic.source')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.registrations')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.connected')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.launched')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.paid')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.revenue')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.cost')}</th>
                      <th className="p-2 text-right">{t('admin.traffic.profit')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {data.rows.map((row, i) => {
                      const e = economics(row, row.cost_usd)
                      return (
                        <tr key={i}>
                          <td className="p-2">
                            <span className="flex flex-wrap items-center gap-1.5">
                              <Badge variant="muted">{t(`admin.traffic.kind.${row.kind}`)}</Badge>
                              <span className="font-medium">{row.source ?? (row.kind === 'direct' || row.kind === 'unknown' ? '' : '—')}</span>
                            </span>
                            {(row.medium || row.campaign) && (
                              <span className="text-xs text-muted-foreground">
                                {[row.medium, row.campaign].filter(Boolean).join(' · ')}
                              </span>
                            )}
                          </td>
                          <td className="p-2 text-right tabular-nums">{formatNumber(row.registrations)}</td>
                          <td className="p-2 text-right tabular-nums">{formatNumber(row.connected)}</td>
                          <td className="p-2 text-right tabular-nums">{formatNumber(row.launched)}</td>
                          <td className="p-2 text-right tabular-nums">{formatNumber(row.paid)}</td>
                          <td className="p-2 text-right tabular-nums">{money(e.revenue)}</td>
                          <td className="p-2 text-right tabular-nums">{money(e.cost)}</td>
                          <td
                            className={cn(
                              'p-2 text-right tabular-nums',
                              e.profit !== null && (e.profit >= 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-destructive'),
                            )}
                          >
                            {money(e.profit)}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  )
}

function sumCost(rows: SourceRow[]): number | null {
  const costs = rows.map((r) => num(r.cost_usd)).filter((v): v is number => v !== null)
  return costs.length ? costs.reduce((a, b) => a + b, 0) : null
}
