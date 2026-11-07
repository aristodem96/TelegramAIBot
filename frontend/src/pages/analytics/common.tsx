import type { ReactNode } from 'react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatNumber, formatRelative } from '@/lib/format'
import { errorLabel, explainError } from '@/pages/history/state'

import type { ErrorGroup } from './queries'

export function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

/** "2 h 5 min" from seconds, in the interface language. */
export function useDuration() {
  const { t } = useTranslation()
  return (seconds: number): string => {
    if (seconds < 60) return t('analytics.dur.s', { n: seconds })
    const minutes = Math.round(seconds / 60)
    if (minutes < 60) return t('analytics.dur.m', { n: minutes })
    const h = Math.floor(minutes / 60)
    const m = minutes % 60
    return m ? `${t('analytics.dur.h', { n: h })} ${t('analytics.dur.m', { n: m })}` : t('analytics.dur.h', { n: h })
  }
}

export function Num({ value, tone }: { value: number; tone?: 'danger' }) {
  return <span className={`tabular-nums ${tone === 'danger' && value > 0 ? 'font-medium text-destructive' : ''}`}>{formatNumber(value)}</span>
}

export function Pager({
  page,
  pageSize,
  total,
  shown,
  onPage,
}: {
  page: number
  pageSize: number
  total: number
  shown: number
  onPage: (page: number) => void
}) {
  const { t } = useTranslation()
  if (total <= pageSize) return null
  return (
    <div className="flex items-center justify-between text-sm">
      <span className="text-muted-foreground">
        {t('accounts.range', { from: page * pageSize + 1, to: page * pageSize + shown, total })}
      </span>
      <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={page === 0} onClick={() => onPage(page - 1)}>
          {t('common.back')}
        </Button>
        <Button variant="outline" size="sm" disabled={(page + 1) * pageSize >= total} onClick={() => onPage(page + 1)}>
          {t('common.next')}
        </Button>
      </div>
    </div>
  )
}

export function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <Card className="flex flex-col gap-3 p-4">
      <div>
        <h2 className="text-base font-semibold">{title}</h2>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </Card>
  )
}

/** The last error of an object in plain words: what happened and what to do, and when. */
export function LastError({ error }: { error: { code: string; text: string | null; at: string; chat_title?: string | null } | null }) {
  const { t } = useTranslation()
  if (!error) return <span className="text-muted-foreground">—</span>
  return (
    <div className="max-w-72 text-xs">
      <p>{explainError(t, error.code, error.text)}</p>
      <p className="mt-0.5 text-muted-foreground">
        {error.chat_title ? `${error.chat_title} · ` : ''}
        {formatRelative(error.at)}
      </p>
    </div>
  )
}

const CATEGORY_VARIANT: Record<string, 'danger' | 'warning' | 'muted'> = {
  chat_forbidden: 'warning',
  chat_gone: 'warning',
  account_pause: 'warning',
  account_dead: 'danger',
}

/** Kinds of errors, most frequent first, each with the explanation. `onPick` lets a page narrow its journal to one kind. */
export function ErrorGroups({
  groups,
  active,
  onPick,
}: {
  groups: ErrorGroup[]
  active?: string
  onPick?: (code: string | undefined) => void
}) {
  const { t } = useTranslation()
  if (groups.length === 0) return <p className="text-sm text-muted-foreground">{t('analytics.errors.none')}</p>
  const max = Math.max(...groups.map((g) => g.count))
  return (
    <ul className="flex flex-col gap-2">
      {groups.map((g) => (
        <li key={g.code} className={`rounded-lg border p-3 ${active === g.code ? 'border-primary bg-accent/40' : ''}`}>
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 flex-col items-start gap-1">
              <p className="font-medium break-words">{errorLabel(t, g.code)}</p>
              {g.category && <Badge variant={CATEGORY_VARIANT[g.category] ?? 'muted'}>{t(`analytics.category.${g.category}`)}</Badge>}
            </div>
            <span className="shrink-0 text-lg font-semibold tabular-nums">{formatNumber(g.count)}</span>
          </div>
          <div className="my-2 h-1.5 rounded-full bg-muted" aria-hidden>
            <div className="h-full rounded-full" style={{ width: `${(g.count / max) * 100}%`, background: 'var(--viz-failed)' }} />
          </div>
          <p className="text-xs text-muted-foreground">{explainError(t, g.code, null)}</p>
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <span>
              {t('analytics.errors.touches', { accounts: g.accounts, chats: g.chats })} · {formatRelative(g.last_at)}
            </span>
            {onPick && (
              <Button size="sm" variant={active === g.code ? 'default' : 'outline'} onClick={() => onPick(active === g.code ? undefined : g.code)}>
                {active === g.code ? t('analytics.errors.showAll') : t('analytics.errors.showJournal')}
              </Button>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}
