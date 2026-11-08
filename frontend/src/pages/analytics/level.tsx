import { Download, Lock } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { api } from '@/api/client'
import { errorMessage, toApiError } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { useSubscription } from '@/pages/billing/queries'

import type { StatsQuery } from './period'

export type AnalyticsLevel = 'basic' | 'full' | 'full_export'
export const BASIC_DAYS = 30 // the longest period the basic level looks at (as on the server, ADR-028)

/** What the plan includes. While the subscription loads nothing is locked: the server decides anyway. */
export function useAnalyticsLevel(): AnalyticsLevel {
  return useSubscription().data?.analytics_level ?? 'full_export'
}

/** A link to a detail page; at the basic level a lock that leads to the plans instead of the link. */
export function DetailLink({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  const { t } = useTranslation()
  if (useAnalyticsLevel() !== 'basic') {
    return (
      <Link to={to} className={className}>
        {children}
      </Link>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={className}>{children}</span>
      <Link to="/billing" title={t('analytics.locked.details')} aria-label={t('analytics.locked.details')} className="text-muted-foreground hover:text-foreground">
        <Lock className="size-3.5" />
      </Link>
    </span>
  )
}

const KINDS = ['accounts', 'chats', 'campaigns', 'errors', 'publications'] as const
type Kind = (typeof KINDS)[number]

/** Downloads the statistics of the chosen period as a CSV file (plan level "full + export"). */
export function ExportMenu({ query, current }: { query: StatsQuery; current: string }) {
  const { t } = useTranslation()
  const allowed = useAnalyticsLevel() === 'full_export'
  const [kind, setKind] = useState<Kind>((KINDS as readonly string[]).includes(current) ? (current as Kind) : 'publications')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [truncated, setTruncated] = useState(false)

  async function download() {
    setBusy(true)
    setError(null)
    setTruncated(false)
    try {
      const result = await api.GET('/api/v1/analytics/export/{kind}', { params: { path: { kind }, query }, parseAs: 'blob' })
      if (result.error !== undefined || !result.data) throw toApiError(result.response.status, result.error)
      const name = /filename="([^"]+)"/.exec(result.response.headers.get('content-disposition') ?? '')?.[1] ?? `${kind}.csv`
      const url = URL.createObjectURL(result.data as Blob)
      const link = document.createElement('a')
      link.href = url
      link.download = name
      link.click()
      URL.revokeObjectURL(url)
      setTruncated(result.response.headers.get('x-export-truncated') === 'true')
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Select className="h-9 w-auto" aria-label={t('analytics.export.what')} value={kind} disabled={!allowed} onChange={(e) => setKind(e.target.value as Kind)}>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`analytics.export.kinds.${k}`)}
            </option>
          ))}
        </Select>
        <Button size="sm" variant="outline" disabled={!allowed || busy} onClick={() => void download()}>
          {allowed ? <Download className="size-4" /> : <Lock className="size-4" />} {t('analytics.export.button')}
        </Button>
        {!allowed && (
          <Link to="/billing" className="text-xs text-muted-foreground hover:text-foreground hover:underline">
            {t('analytics.locked.export')}
          </Link>
        )}
      </div>
      {error != null && <Alert>{errorMessage(t, error)}</Alert>}
      {truncated && <Alert variant="info">{t('analytics.export.truncated')}</Alert>}
    </div>
  )
}
