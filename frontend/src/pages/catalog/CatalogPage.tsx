import { Loader2, Lock, Search, UserPlus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'

import { ApiError, errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { useSubscription } from '@/pages/billing/queries'

import { useCatalog, useJoinCatalog, type CatalogEntry, type CatalogTab } from './queries'

/** True while the subscription loads: the server decides anyway. */
export function useCatalogOpen(): boolean {
  return useSubscription().data?.catalog ?? true
}

function Locked() {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Lock className="size-5" /> {t('catalog.lockedTitle')}
        </CardTitle>
        <CardDescription>{t('catalog.lockedText')}</CardDescription>
      </CardHeader>
      <CardContent>
        <Button asChild>
          <Link to="/billing">{t('catalog.toPlans')}</Link>
        </Button>
      </CardContent>
    </Card>
  )
}

function EntryRow({ entry, picked, onToggle, accountsTotal }: { entry: CatalogEntry; picked: boolean; onToggle: () => void; accountsTotal: number }) {
  const { t } = useTranslation()
  const allIn = accountsTotal > 0 && entry.accounts_in >= accountsTotal
  return (
    <li className="flex gap-3 py-3">
      <Checkbox className="mt-1" checked={picked} disabled={allIn} aria-label={entry.title} onChange={onToggle} />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{entry.title}</span>
          {entry.kind === 'channel' && <Badge variant="muted">{t('catalog.channel')}</Badge>}
          {entry.topic && <Badge>{entry.topic}</Badge>}
          {entry.members_count != null && <span className="text-xs text-muted-foreground">{t('chats.members', { count: entry.members_count })}</span>}
          {entry.request_needed && <Badge variant="warning">{t('joining.requestNeeded')}</Badge>}
          {entry.accounts_in > 0 && (
            <Badge variant={allIn ? 'success' : 'muted'}>{t('catalog.accountsIn', { n: entry.accounts_in, total: accountsTotal })}</Badge>
          )}
        </div>
        {entry.description && <p className="text-sm whitespace-pre-line text-muted-foreground">{entry.description}</p>}
        {entry.chats.length > 0 && (
          <p className="text-xs text-muted-foreground">
            {t('catalog.folderChats', { count: entry.chats.length })}: {entry.chats.map((c) => c.title).join(', ')}
          </p>
        )}
        {entry.tags.length > 0 && <p className="text-xs text-muted-foreground">{entry.tags.map((tag) => `#${tag}`).join(' ')}</p>}
      </div>
    </li>
  )
}

/** The catalog of groups and folders kept by the administration (Business plan, ADR-031). */
export function CatalogPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const open = useCatalogOpen()
  const [tab, setTab] = useState<CatalogTab>('groups')
  const [topic, setTopic] = useState('')
  const [q, setQ] = useState('')
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [accountsPicked, setAccountsPicked] = useState<Set<number>>(new Set())
  const catalog = useCatalog({ tab, topic, q: q.trim() }, open)
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const usable = (accounts.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected')
  const join = useJoinCatalog()
  const toggle = (set: Set<number>, id: number) => {
    const next = new Set(set)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  }

  if (!open) return <Locked />
  if (catalog.error instanceof ApiError && catalog.error.code === 'CATALOG_LOCKED') return <Locked />
  const items = catalog.data?.items ?? []
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('catalog.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('catalog.subtitle')}</p>
      </div>
      <nav className="flex gap-1 border-b" aria-label={t('catalog.title')}>
        {(['groups', 'folders'] as const).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => (setTab(key), setPicked(new Set()))}
            className={cn(
              '-mb-px border-b-2 px-3 py-2 text-sm font-medium',
              tab === key ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {t(`catalog.tabs.${key}`)}
          </button>
        ))}
      </nav>
      <div className="flex flex-wrap gap-2">
        <div className="w-56">
          <Select aria-label={t('catalog.topic')} value={topic} onChange={(e) => setTopic(e.target.value)}>
            <option value="">{t('catalog.allTopics')}</option>
            {(catalog.data?.topics ?? []).map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </Select>
        </div>
        <div className="relative min-w-56 flex-1">
          <Search className="absolute top-3 left-3 size-4 text-muted-foreground" aria-hidden />
          <Input className="pl-9" aria-label={t('catalog.search')} placeholder={t('catalog.searchHint')} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {catalog.error && <Alert>{errorMessage(t, catalog.error)}</Alert>}
      <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
        <Card>
          <CardContent className="pt-2">
            {catalog.isPending ? (
              <Loader2 className="m-4 size-4 animate-spin" aria-label={t('common.loading')} />
            ) : items.length === 0 ? (
              <p className="py-6 text-sm text-muted-foreground">{t('catalog.none')}</p>
            ) : (
              <ul className="divide-y">
                {items.map((entry) => (
                  <EntryRow
                    key={entry.id}
                    entry={entry}
                    picked={picked.has(entry.id)}
                    accountsTotal={catalog.data?.accounts_total ?? 0}
                    onToggle={() => setPicked((p) => toggle(p, entry.id))}
                  />
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
        <Card className="h-fit">
          <CardHeader>
            <CardTitle>{t('catalog.whoJoins')}</CardTitle>
            <CardDescription>{t('catalog.whoJoinsHint')}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {usable.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t('catalog.noAccounts')}</p>
            ) : (
              <div className="flex max-h-72 flex-col gap-1 overflow-y-auto">
                {usable.map((a) => (
                  <label key={a.id} className="flex items-center gap-2 text-sm">
                    <Checkbox checked={accountsPicked.has(a.id)} onChange={() => setAccountsPicked((p) => toggle(p, a.id))} />
                    <span className="truncate">{accountTitle(a)}</span>
                  </label>
                ))}
              </div>
            )}
            {join.error && <Alert>{errorMessage(t, join.error)}</Alert>}
            <Button
              disabled={picked.size === 0 || accountsPicked.size === 0 || join.isPending}
              onClick={() =>
                join.mutate({ entry_ids: [...picked], account_ids: [...accountsPicked] }, { onSuccess: () => navigate('/joining') })
              }
            >
              <UserPlus /> {t('catalog.join', { entries: picked.size, accounts: accountsPicked.size })}
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
