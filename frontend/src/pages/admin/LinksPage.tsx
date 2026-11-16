import { Check, Copy, Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatNumber, formatRelative } from '@/lib/format'

import { useCreateLink, useLinks } from './queries'
import { SourcesReport, economics, money } from './traffic'

/** Where a visitor lands; "other" lets the owner type any path of the site. */
export const TARGETS = ['/', '/register', '/#pricing', '/#features', '/#premium'] as const

export const linkUrl = (code: string) => `${window.location.origin}/r/${code}`

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false)
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true)
          setTimeout(() => setDone(false), 2000)
        })
      }}
    >
      {done ? <Check /> : <Copy />}
      {label}
    </Button>
  )
}

function CreateForm() {
  const { t } = useTranslation()
  const create = useCreateLink()
  const [name, setName] = useState('')
  const [target, setTarget] = useState<string>('/')
  const [custom, setCustom] = useState('')
  const [cost, setCost] = useState('')
  const [currency, setCurrency] = useState<'UAH' | 'USD'>('UAH')
  const path = target === 'other' ? custom : target
  const made = create.data
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.links.createTitle')}</CardTitle>
        <CardDescription>{t('admin.links.createHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            const price = cost.trim().replace(',', '.')
            create.mutate(
              { name: name.trim(), target: path.trim() || '/', cost: price || null, cost_currency: currency },
              {
                onSuccess: () => {
                  setName('')
                  setCost('')
                },
              },
            )
          }}
        >
          <div className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr]">
            <div className="flex flex-col gap-1">
              <Label htmlFor="ln-name">{t('admin.links.name')}</Label>
              <Input id="ln-name" required maxLength={120} value={name} placeholder={t('admin.links.namePlaceholder')} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="ln-target">{t('admin.links.target')}</Label>
              <Select id="ln-target" value={target} onChange={(e) => setTarget(e.target.value)}>
                {TARGETS.map((p) => (
                  <option key={p} value={p}>
                    {t(`admin.links.targets.${p}`, { defaultValue: p })}
                  </option>
                ))}
                <option value="other">{t('admin.links.targets.other')}</option>
              </Select>
            </div>
            {target === 'other' && (
              <div className="flex flex-col gap-1">
                <Label htmlFor="ln-custom">{t('admin.links.path')}</Label>
                <Input id="ln-custom" maxLength={200} value={custom} placeholder="/register" onChange={(e) => setCustom(e.target.value)} />
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="ln-cost">{t('admin.traffic.costLabel')}</Label>
              <Input id="ln-cost" inputMode="decimal" className="w-32" placeholder="0" value={cost} onChange={(e) => setCost(e.target.value)} />
            </div>
            <Select aria-label={t('admin.traffic.currency')} className="w-24" value={currency} onChange={(e) => setCurrency(e.target.value as 'UAH' | 'USD')}>
              <option value="UAH">грн</option>
              <option value="USD">$</option>
            </Select>
            <p className="pb-2 text-xs text-muted-foreground">{t('admin.traffic.costHint')}</p>
          </div>
          {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
          <Button type="submit" className="w-fit" disabled={create.isPending || !name.trim()}>
            {create.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
            {t('admin.links.create')}
          </Button>
        </form>
        {made && (
          <div role="status" className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 p-3 text-sm">
            <span className="font-medium">{t('admin.links.ready')}</span>
            <code className="min-w-0 flex-1 truncate">{linkUrl(made.code)}</code>
            <CopyButton text={linkUrl(made.code)} label={t('admin.links.copy')} />
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function LinksPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'sources' ? 'sources' : 'links'
  return (
    <div className="flex flex-col gap-4">
      <div className="flex gap-1" role="tablist">
        {(['links', 'sources'] as const).map((key) => (
          <Button
            key={key}
            role="tab"
            aria-selected={tab === key}
            size="sm"
            variant={tab === key ? 'default' : 'outline'}
            onClick={() => setParams(key === 'links' ? {} : { tab: key }, { replace: true })}
          >
            {t(`admin.traffic.tabs.${key}`)}
          </Button>
        ))}
      </div>
      {tab === 'sources' ? <SourcesReport /> : <LinksList />}
    </div>
  )
}

function LinksList() {
  const { t } = useTranslation()
  const links = useLinks()
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">{t('admin.links.intro')}</p>
      <CreateForm />
      <Card>
        <CardHeader>
          <CardTitle>{t('admin.links.listTitle')}</CardTitle>
        </CardHeader>
        <CardContent>
          {links.isPending ? (
            <Loader2 className="size-4 animate-spin" />
          ) : links.error ? (
            <Alert>{errorMessage(t, links.error)}</Alert>
          ) : links.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('admin.links.empty')}</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground uppercase">
                  <tr>
                    <th className="p-2">{t('admin.links.name')}</th>
                    <th className="p-2 text-right">{t('admin.links.clicks')}</th>
                    <th className="p-2 text-right">{t('admin.links.unique')}</th>
                    <th className="p-2 text-right">{t('admin.links.registrations')}</th>
                    <th className="p-2 text-right">{t('admin.links.paid')}</th>
                    <th className="p-2 text-right">{t('admin.traffic.revenue')}</th>
                    <th className="p-2 text-right">{t('admin.traffic.cost')}</th>
                    <th className="p-2 text-right">{t('admin.traffic.profit')}</th>
                    <th className="p-2">{t('admin.links.last')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {links.data.map((l) => (
                    <tr key={l.id}>
                      <td className="p-2">
                        <Link to={`/admin/links/${l.id}`} className="font-medium hover:underline">
                          {l.name}
                        </Link>
                        <p className="text-xs text-muted-foreground">
                          /r/{l.code} → {l.target} {!l.is_active && <Badge variant="muted">{t('admin.links.off')}</Badge>}
                        </p>
                      </td>
                      <td className="p-2 text-right tabular-nums">{formatNumber(l.totals.clicks)}</td>
                      <td className="p-2 text-right tabular-nums">{formatNumber(l.totals.unique)}</td>
                      <td className="p-2 text-right tabular-nums">{formatNumber(l.totals.registrations)}</td>
                      <td className="p-2 text-right tabular-nums">{formatNumber(l.totals.paid)}</td>
                      <td className="p-2 text-right tabular-nums">{money(l.totals.revenue)}</td>
                      <td className="p-2 text-right tabular-nums">{money(l.cost_usd)}</td>
                      <td className="p-2 text-right tabular-nums">{money(economics(l.totals, l.cost_usd).profit)}</td>
                      <td className="p-2 whitespace-nowrap text-muted-foreground">{l.totals.last_visit ? formatRelative(l.totals.last_visit) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
