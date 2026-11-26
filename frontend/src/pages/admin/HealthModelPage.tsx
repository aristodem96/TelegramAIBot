import { Loader2, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime, formatDay, formatNumber } from '@/lib/format'

import { LimitsView } from '../analytics/LimitsTab'

import { useHealthModel, useServiceLimits, useTrainHealth } from './queries'

const pct = (value: number, of: number) => Math.min(100, Math.round((value / Math.max(of, 1)) * 100))
const num = (value: number | null | undefined) => (value == null ? '—' : value.toFixed(3))

function Progress({ label, value, of }: { label: string; value: number; of: number }) {
  return (
    <div className="flex flex-col gap-1 text-sm">
      <div className="flex justify-between">
        <span>{label}</span>
        <span className="tabular-nums text-muted-foreground">
          {formatNumber(value)} / {formatNumber(of)}
        </span>
      </div>
      <div className="h-2 rounded bg-muted" role="progressbar" aria-label={label} aria-valuenow={pct(value, of)} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded bg-primary" style={{ width: `${pct(value, of)}%` }} />
      </div>
    </div>
  )
}

/** The health model for the owner (ADR-063): how much it has learned, how well it predicts, what weighs most. */
export function HealthModelPage() {
  const { t } = useTranslation()
  const query = useHealthModel()
  const train = useTrainHealth()
  const data = query.data
  if (query.error) return <Alert>{errorMessage(t, query.error)}</Alert>
  if (!data) return <Loader2 className="animate-spin" />
  const maxWeight = Math.max(...data.factors.map((f) => Math.abs(f.weight)), 0.001)
  const active = data.versions.find((v) => v.active)
  const ready = data.labelled >= data.samples_needed && data.positives >= data.incidents_needed
  const monday = formatDateTime(data.next_training_at)
  const status = ready
    ? t('healthAdmin.status.ready', { time: monday })
    : data.labelled === 0 && data.first_label_on
      ? t('healthAdmin.status.firstLabels', { date: formatDay(data.first_label_on) })
      : data.ready_on
        ? t('healthAdmin.status.collecting', {
            date: formatDay(data.ready_on),
            accounts: formatNumber(data.per_day),
            samples: data.samples_needed,
          })
        : data.labelled >= data.samples_needed
          ? t('healthAdmin.status.needIncidents', { count: data.incidents_needed - data.positives })
          : t('healthAdmin.status.noSnapshots')
  const attempt = train.isSuccess ? train.data.versions[0] : undefined
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h2 className="text-lg font-semibold">{t('healthAdmin.title')}</h2>
        <p className="text-sm text-muted-foreground">{t('healthAdmin.hint')}</p>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{t('healthAdmin.dataTitle')}</CardTitle>
            <CardDescription className="text-foreground">{status}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <ol className="flex list-decimal flex-col gap-1 pl-5 text-sm text-muted-foreground">
              <li>{t('healthAdmin.steps.snapshot', { count: data.snapshots_today })}</li>
              <li>{t('healthAdmin.steps.outcome')}</li>
              <li>{t('healthAdmin.steps.learn', { samples: data.samples_needed, incidents: data.incidents_needed })}</li>
            </ol>
            <p className="text-sm">{t('healthAdmin.counts', { total: formatNumber(data.snapshots_total), pending: formatNumber(data.pending) })}</p>
            <Progress label={t('healthAdmin.labelled')} value={data.labelled} of={data.samples_needed} />
            <Progress label={t('healthAdmin.incidents')} value={data.positives} of={data.incidents_needed} />
            <div className="flex flex-wrap items-center gap-3 border-t pt-3">
              <Button variant="outline" size="sm" disabled={!ready || train.isPending} onClick={() => train.mutate()}>
                {train.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                {t('healthAdmin.trainNow')}
              </Button>
              <span className="text-xs text-muted-foreground">{ready ? t('healthAdmin.trainReady', { time: monday }) : t('healthAdmin.trainLater')}</span>
            </div>
            {train.error && <Alert>{errorMessage(t, train.error)}</Alert>}
            {attempt?.note && <p className="text-sm">{t(`healthAdmin.notes.${attempt.note}`, { defaultValue: attempt.note, count: attempt.test_positives })}</p>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              {t('healthAdmin.modelTitle')}
              <Badge variant={data.learned ? 'success' : 'muted'}>{data.learned ? t('healthAdmin.learned') : t('healthAdmin.expert')}</Badge>
            </CardTitle>
            <CardDescription>{active ? t('healthAdmin.modelHint') : t('healthAdmin.notTrained')}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-2 text-sm">
            <p>
              {t('healthAdmin.version')}: <span className="font-medium">{data.model_version}</span>
            </p>
            {active && (
              <>
                <p>{t('healthAdmin.trainedAt', { time: formatDateTime(active.trained_at) })}</p>
                <p>
                  AUC <span className="font-medium tabular-nums">{num(active.auc)}</span> ({t('healthAdmin.was')} {num(active.compared_auc)}) · Brier{' '}
                  <span className="font-medium tabular-nums">{num(active.brier)}</span> ({t('healthAdmin.was')} {num(active.compared_brier)})
                </p>
              </>
            )}
            <p className="mt-1 text-muted-foreground">{t('healthAdmin.zonesTitle')}</p>
            <div className="flex flex-wrap gap-2">
              {(['healthy', 'risk', 'critical', 'dead'] as const).map((z) => (
                <Badge key={z} variant={z === 'healthy' ? 'success' : z === 'risk' ? 'warning' : z === 'critical' ? 'danger' : 'muted'}>
                  {t(`healthAdmin.zones.${z}`)}: {data.zones[z] ?? 0}
                </Badge>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('healthAdmin.factorsTitle')}</CardTitle>
          <CardDescription>{t('healthAdmin.factorsHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="flex flex-col gap-1.5 text-sm">
            {data.factors.map((f) => (
              <li key={f.factor} className="grid grid-cols-[minmax(0,1fr)_8rem_4rem] items-center gap-3">
                <span className="truncate">{t(`health.factors.${f.factor}`, { defaultValue: f.factor })}</span>
                <span className="relative h-2 rounded bg-muted" aria-hidden>
                  <span
                    className={`absolute top-0 h-full rounded ${f.weight > 0 ? 'left-1/2 bg-destructive' : 'right-1/2 bg-emerald-500'}`}
                    style={{ width: `${(Math.abs(f.weight) / maxWeight) * 50}%` }}
                  />
                </span>
                <span className={`text-right tabular-nums ${f.weight > 0 ? 'text-destructive' : 'text-emerald-600 dark:text-emerald-400'}`}>
                  {f.weight > 0 ? '+' : ''}
                  {f.weight.toFixed(2)}
                </span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card className="overflow-x-auto">
        <CardHeader>
          <CardTitle>{t('healthAdmin.versionsTitle')}</CardTitle>
          <CardDescription>{t('healthAdmin.versionsHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          {data.versions.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('healthAdmin.noVersions')}</p>
          ) : (
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground uppercase">
                <tr>
                  <th className="p-2">{t('healthAdmin.version')}</th>
                  <th className="p-2">{t('healthAdmin.when')}</th>
                  <th className="p-2 text-right">{t('healthAdmin.samples')}</th>
                  <th className="p-2 text-right">AUC</th>
                  <th className="p-2 text-right">Brier</th>
                  <th className="p-2">{t('healthAdmin.result')}</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.versions.map((v) => (
                  <tr key={v.version}>
                    <td className="p-2 font-medium">
                      {v.version} {v.active && <Badge variant="success">{t('healthAdmin.active')}</Badge>}
                    </td>
                    <td className="p-2 text-xs">{formatDateTime(v.trained_at)}</td>
                    <td className="p-2 text-right tabular-nums">
                      {formatNumber(v.samples)} ({formatNumber(v.positives)})
                    </td>
                    <td className="p-2 text-right tabular-nums">
                      {num(v.auc)} <span className="text-muted-foreground">/ {num(v.compared_auc)}</span>
                    </td>
                    <td className="p-2 text-right tabular-nums">
                      {num(v.brier)} <span className="text-muted-foreground">/ {num(v.compared_brier)}</span>
                    </td>
                    <td className="p-2 text-xs text-muted-foreground">
                      {v.note ? t(`healthAdmin.notes.${v.note}`, { defaultValue: v.note, count: v.test_positives }) : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      <ServiceLimits />
    </div>
  )
}

/** The line before a block over every account of the service (ADR-064): next to the model, from the same snapshots. */
function ServiceLimits() {
  const { t } = useTranslation()
  const query = useServiceLimits()
  if (query.error) return <Alert>{errorMessage(t, query.error)}</Alert>
  if (query.isPending) return <Loader2 className="animate-spin" />
  const data = query.data
  return (
    <div className="flex flex-col gap-3">
      <div>
        <h2 className="text-lg font-semibold">{t('healthAdmin.limitsTitle')}</h2>
        <p className="text-sm text-muted-foreground">
          {data
            ? t('healthAdmin.limitsHint', { accounts: formatNumber(data.accounts), incidents: formatNumber(data.incidents), at: formatDateTime(data.computed_at) })
            : t('healthAdmin.limitsNotYet')}
        </p>
      </div>
      {data && <LimitsView data={data} service />}
    </div>
  )
}
