import { ArrowLeft, Loader2, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDay, formatNumber, formatDateTime } from '@/lib/format'

import { CopyButton, linkUrl } from './LinksPage'
import { useDeleteLink, useLink, useUpdateLink, type LinkDetail } from './queries'
import { CostEditor, FunnelStats } from './traffic'

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

/** Visits a day as bars: the whole bar is the clicks, the dark part the unique visitors. */
function Days({ series }: { series: LinkDetail['series'] }) {
  const { t } = useTranslation()
  const max = Math.max(1, ...series.map((d) => d.clicks))
  return (
    <div>
      <div className="flex h-32 items-end gap-0.5" role="img" aria-label={t('admin.links.daysChart')}>
        {series.map((d) => (
          <div key={d.date} className="relative flex h-full flex-1 items-end" title={`${formatDay(d.date)}: ${d.clicks} / ${d.unique}`}>
            <div className="w-full rounded-t bg-primary/25" style={{ height: `${(d.clicks / max) * 100}%` }}>
              <div className="w-full rounded-t bg-primary" style={{ height: d.clicks ? `${(d.unique / d.clicks) * 100}%` : 0 }} />
            </div>
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[10px] text-muted-foreground">
        <span>{formatDay(series[0].date)}</span>
        <span>{formatDay(series[series.length - 1].date)}</span>
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{t('admin.links.daysLegend')}</p>
    </div>
  )
}

function Top({ title, items, label }: { title: string; items: LinkDetail['devices']; label: (value: string | null) => string }) {
  const { t } = useTranslation()
  const total = items.reduce((sum, i) => sum + i.count, 0) || 1
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent>
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('admin.links.noData')}</p>
        ) : (
          <ul className="flex flex-col gap-2 text-sm">
            {items.map((i) => (
              <li key={i.value ?? 'none'}>
                <div className="flex justify-between gap-2">
                  <span className="truncate">{label(i.value)}</span>
                  <span className="tabular-nums text-muted-foreground">
                    {formatNumber(i.count)} · {Math.round((i.count / total) * 100)}%
                  </span>
                </div>
                <div className="mt-0.5 h-1.5 rounded bg-muted">
                  <div className="h-full rounded bg-primary" style={{ width: `${(i.count / total) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function LinkPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const navigate = useNavigate()
  const query = useLink(id)
  const update = useUpdateLink(id)
  const remove = useDeleteLink()
  const data = query.data
  if (query.isPending) return <Loader2 className="size-4 animate-spin" />
  if (query.error || !data) return <Alert>{errorMessage(t, query.error)}</Alert>
  const { link } = data
  const tot = link.totals
  const rate = tot.unique > 0 ? `${((tot.registrations / tot.unique) * 100).toFixed(1)}%` : '—'
  const pick = (prefix: string) => (value: string | null) => (value ? t(`admin.links.${prefix}.${value}`, { defaultValue: value }) : t('admin.links.unknown'))

  return (
    <div className="flex flex-col gap-4">
      <Link to="/admin/links" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" />
        {t('admin.links.back')}
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-xl font-semibold">{link.name}</h2>
        <Badge variant={link.is_active ? 'success' : 'muted'}>{link.is_active ? t('admin.links.on') : t('admin.links.off')}</Badge>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 p-3 text-sm">
        <code className="min-w-0 flex-1 truncate">{linkUrl(link.code)}</code>
        <span className="text-muted-foreground">→ {link.target}</span>
        <CopyButton text={linkUrl(link.code)} label={t('admin.links.copy')} />
        <Button type="button" size="sm" variant="outline" disabled={update.isPending} onClick={() => update.mutate({ is_active: !link.is_active, clear_cost: false })}>
          {link.is_active ? t('admin.links.switchOff') : t('admin.links.switchOn')}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(t('admin.links.confirmDelete', { name: link.name }))) remove.mutate(id, { onSuccess: () => navigate('/admin/links') })
          }}
        >
          <Trash2 />
          {t('admin.links.delete')}
        </Button>
      </div>
      {(update.error || remove.error) && <Alert>{errorMessage(t, update.error ?? remove.error)}</Alert>}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
        <Stat label={t('admin.links.clicks')} value={formatNumber(tot.clicks)} />
        <Stat label={t('admin.links.unique')} value={formatNumber(tot.unique)} hint={t('admin.links.returning', { count: data.returning })} />
        <Stat label={t('admin.links.registrations')} value={formatNumber(tot.registrations)} hint={t('admin.links.conversion', { rate })} />
        <Stat label={t('admin.links.paid')} value={formatNumber(tot.paid)} />
        <Stat label={t('admin.links.bots')} value={formatNumber(tot.bots)} hint={t('admin.links.botsHint')} />
        <Stat label={t('admin.links.last')} value={tot.last_visit ? formatDateTime(tot.last_visit) : '—'} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.traffic.funnelTitle')}</CardTitle>
          <CardDescription>{t('admin.traffic.funnelHint')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <FunnelStats funnel={tot} costUsd={link.cost_usd} />
          <CostEditor link={link} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.links.daysTitle')}</CardTitle>
          <CardDescription>{t('admin.links.daysHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <Days series={data.series} />
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        <Top title={t('admin.links.referrers')} items={data.referrers} label={(v) => v ?? t('admin.links.direct')} />
        <Top title={t('admin.links.devices')} items={data.devices} label={pick('device')} />
        <Top title={t('admin.links.browsers')} items={data.browsers} label={(v) => v ?? t('admin.links.unknown')} />
        <Top title={t('admin.links.systems')} items={data.systems} label={(v) => v ?? t('admin.links.unknown')} />
        <Top title={t('admin.links.languages')} items={data.languages} label={(v) => v ?? t('admin.links.unknown')} />
        <Top title={t('admin.links.countries')} items={data.countries} label={(v) => v ?? t('admin.links.unknown')} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.links.recent')}</CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          {data.recent.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('admin.links.noVisits')}</p>
          ) : (
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground uppercase">
                <tr>
                  <th className="p-2">{t('admin.links.when')}</th>
                  <th className="p-2">{t('admin.links.devices')}</th>
                  <th className="p-2">{t('admin.links.browsers')}</th>
                  <th className="p-2">{t('admin.links.referrers')}</th>
                  <th className="p-2">{t('admin.links.languages')}</th>
                  <th className="p-2">{t('admin.links.countries')}</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.recent.map((v, i) => (
                  <tr key={`${v.visited_at}-${i}`} className={v.is_bot ? 'text-muted-foreground' : undefined}>
                    <td className="p-2 whitespace-nowrap">{formatDateTime(v.visited_at)}</td>
                    <td className="p-2">
                      {v.is_bot ? <Badge variant="muted">{t('admin.links.botBadge')}</Badge> : `${pick('device')(v.device)} · ${v.os}`}
                    </td>
                    <td className="p-2">{v.is_bot ? '—' : v.browser}</td>
                    <td className="p-2">{v.referrer ?? t('admin.links.direct')}</td>
                    <td className="p-2">{v.language ?? '—'}</td>
                    <td className="p-2">{v.country ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
