import { Library, Loader2, Search as SearchIcon, UserPlus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatNumber, formatRelative } from '@/lib/format'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { useThresholds } from '@/pages/chats/ChatsList'
import { activityView } from '@/pages/chats/state'

import { CatalogDialog } from './CatalogDialog'
import { Collections } from './Collections'
import { FindDialog } from './FindDialog'
import { useDiscoveryLimits, useSearch, useStartSearch, type Candidate } from './queries'

/** The search on screen is remembered, so leaving the page while it runs and coming back shows its result (a per-viewer convenience). */
const rememberKey = (userId: number | undefined) => `discovery.search.${userId ?? 'anon'}`

function recall(key: string): number | null {
  try {
    const n = Number(window.localStorage.getItem(key))
    return Number.isInteger(n) && n > 0 ? n : null
  } catch {
    return null
  }
}

function remember(key: string, id: number | null) {
  try {
    if (id === null) window.localStorage.removeItem(key)
    else window.localStorage.setItem(key, String(id))
  } catch {
    // storage unavailable: the page works without it
  }
}

const STAGES = ['queued', 'keywords', 'search', 'rating', 'more', 'similar', 'measure', 'mentions'] as const

/** A channel (ADR-062): how often it posts, how many read and comment. */
function ChannelStats({ c }: { c: Candidate }) {
  const { t } = useTranslation()
  if (!c.measured) return <Badge variant="muted">{t('chats.activity.unchecked')}</Badge>
  return (
    <div className="flex flex-col items-start gap-0.5 text-xs">
      <span>
        {c.messages_24h > 0 || c.messages_7d === 0
          ? t('discovery.channel.postsPerDay', { count: formatNumber(c.messages_24h) })
          : t('discovery.channel.postsPerWeek', { count: formatNumber(c.messages_7d) })}
      </span>
      <span>{t('discovery.channel.views', { count: formatNumber(c.avg_views) })}</span>
      <span>{t('discovery.channel.comments', { count: formatNumber(c.avg_comments) })}</span>
      {c.last_message_at && (
        <span className="text-muted-foreground">{t('discovery.channel.lastPost', { time: formatRelative(c.last_message_at) })}</span>
      )}
    </div>
  )
}

function Liveness({ c, aliveFrom, minMembers }: { c: Candidate; aliveFrom: number; minMembers: number }) {
  const { t } = useTranslation()
  if (c.is_channel) return <ChannelStats c={c} />
  const view = activityView(
    { messages_24h: c.messages_24h, members_count: c.members_count, activity_checked_at: c.measured ? 'measured' : null },
    { aliveFrom, minMembers },
  )
  const oneVoice = c.measured && c.sample_size >= 20 && c.authors > 0 && c.authors <= 2
  const spam = c.measured && (c.bot_share > 0.5 || c.link_share > 0.6)
  return (
    <div className="flex flex-col items-start gap-0.5 text-xs">
      <Badge variant={view.variant}>{t(`chats.activity.${view.key}`)}</Badge>
      {c.measured && (
        <>
          <span>{t('discovery.perDay', { count: formatNumber(c.messages_24h) })}</span>
          {c.authors > 0 && <span>{t('discovery.authors', { count: c.authors })}</span>}
          {c.last_message_at && (
            <span className="text-muted-foreground">{t('discovery.lastMessage', { time: formatRelative(c.last_message_at) })}</span>
          )}
        </>
      )}
      {oneVoice && <Badge variant="warning">{t('discovery.oneVoice')}</Badge>}
      {spam && <Badge variant="warning">{t('discovery.spammy')}</Badge>}
    </div>
  )
}

function Fit({ value }: { value: number }) {
  const { t } = useTranslation()
  return (
    <div className="flex w-28 flex-col gap-1 text-xs" title={t('discovery.fit', { value })}>
      <span>{value}%</span>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden>
        <div className="h-full bg-primary" style={{ width: `${value}%` }} />
      </div>
    </div>
  )
}

function Progress({ stage, done, total }: { stage: string; done: number; total: number }) {
  const { t } = useTranslation()
  const step = Math.max(STAGES.indexOf(stage as (typeof STAGES)[number]), 0) + 1
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
      <Loader2 className="size-4 animate-spin" />
      <span className="font-medium">{t(`discovery.stages.${stage}`, { defaultValue: stage })}</span>
      {total > 0 && <span className="text-muted-foreground">{t('discovery.progress', { done, total })}</span>}
      <span className="text-xs text-muted-foreground">
        {step}/{STAGES.length}
      </span>
    </div>
  )
}

export function DiscoveryPage() {
  const { t } = useTranslation()
  const limits = useDiscoveryLimits()
  const accountsQuery = useAccounts({ limit: 200, offset: 0 }, false)
  const accounts = useMemo(
    () => (accountsQuery.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected'),
    [accountsQuery.data],
  )
  const [topic, setTopic] = useState('')
  const [accountId, setAccountId] = useState('')
  const [minMembers, setMinMembers] = useState('')
  const { user } = useAuth()
  const storeKey = rememberKey(user?.id)
  const [params] = useSearchParams()
  const [searchId, setSearchIdState] = useState<number | null>(() => {
    const fromLink = Number(params.get('search'))
    return Number.isInteger(fromLink) && fromLink > 0 ? fromLink : recall(storeKey)
  })
  const restored = useRef(searchId !== null) // the form is filled from a search that was already there, once
  const setSearchId = (id: number | null) => {
    restored.current = false
    setSearchIdState(id)
    remember(storeKey, id)
  }
  const [showDead, setShowDead] = useState(false)
  const [showDropped, setShowDropped] = useState(false)
  const [fresh, setFresh] = useState(false)
  const [mode, setMode] = useState<'precise' | 'broad'>('precise')
  const [what, setWhat] = useState<'chats' | 'channels'>('chats') // ADR-062: chats or channels with comments
  const [kind, setKind] = useState<'all' | 'chats' | 'comments'>('all')
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [dialog, setDialog] = useState(false)
  const [catalogDialog, setCatalogDialog] = useState(false)
  const isStaff = user?.role === 'admin' || user?.role === 'owner'
  const [notice, setNotice] = useState<string | null>(null)
  const [thresholds] = useThresholds()
  const start = useStartSearch()
  const search = useSearch(searchId)

  useEffect(() => {
    if (!accountId && accounts.length > 0) setAccountId(String(accounts[0].id))
  }, [accounts, accountId])

  const data = search.data
  useEffect(() => {
    if (!data || !restored.current) return
    restored.current = false
    setTopic(data.topic)
    setAccountId(String(data.account_id))
    setMinMembers(data.min_members > 0 ? String(data.min_members) : '')
    setMode(data.mode)
    setWhat(data.kind === 'channels' ? 'channels' : 'chats')
  }, [data])
  useEffect(() => {
    // The remembered search is gone (deleted, or not this user's): forget it instead of showing nothing.
    if (search.error && searchId !== null) setSearchId(null)
  }, [search.error]) // eslint-disable-line react-hooks/exhaustive-deps
  const running = data != null && data.status !== 'done' && data.status !== 'failed'
  const wait = limits.data?.cooldowns[Number(accountId)] ?? 0
  const members = Number(minMembers) > 0 ? Number(minMembers) : 0

  function begin(chosen: 'precise' | 'broad') {
    setNotice(null)
    setPicked(new Set())
    setMode(chosen)
    start.mutate(
      { topic: topic.trim(), account_id: Number(accountId), min_members: members, fresh, mode: chosen, kind: what },
      { onSuccess: (s) => setSearchId(s.id) },
    )
  }

  function submit(e: React.FormEvent) {
    e.preventDefault()
    begin(mode)
  }

  const all = data?.candidates ?? []
  const offered = all.filter((c) => !c.hidden_reason)
  const dropped = all.length - offered.length
  // Why groups are not in the list (ADR-060): off the topic (shown on request), over the plan's limit, and public
  // groups that cannot be offered at all.
  const notShown = [
    ...(dropped > 0 ? [['off_topic', dropped] as const] : []),
    ...(data?.over_limit ? [['over_limit', data.over_limit] as const] : []),
    ...Object.entries(data?.rejected ?? {}).filter(([, n]) => n > 0),
  ]
  const isDead = (c: Candidate) =>
    c.is_channel
      ? c.measured && c.messages_7d === 0 // a channel that posted nothing for a week
      : activityView(
      { messages_24h: c.messages_24h, members_count: c.members_count, activity_checked_at: c.measured ? 'm' : null },
      thresholds,
    ).key === 'dead'
  const byKind = data?.kind === 'channels' ? 'all' : kind // a channel search has no chats / comments filter
  const ofKind = (showDropped ? all : offered).filter((c) =>
    byKind === 'all' ? true : byKind === 'comments' ? c.channel_title != null : c.channel_title == null,
  )
  const shown = showDead ? ofKind : ofKind.filter((c) => !isDead(c))
  const hidden = ofKind.length - shown.length
  const allPicked = shown.length > 0 && shown.every((c) => picked.has(c.id))

  /** Drops the found groups from the screen (and the remembered search), the selection and the notices. */
  function clearResults() {
    setSearchId(null)
    setPicked(new Set())
    setNotice(null)
  }

  function toggle(id: number) {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }

  const limitText =
    limits.data &&
    (limits.data.searches_per_day == null
      ? t('discovery.limitsUnlimited', { used: limits.data.used })
      : t('discovery.limits', { used: limits.data.used, limit: limits.data.searches_per_day })) +
      (limits.data.results_limit != null ? ` · ${t('discovery.resultsLimit', { count: limits.data.results_limit })}` : '')

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-2xl font-semibold">{t('nav.discovery')}</h1>
        <p className="text-sm text-muted-foreground">{t('discovery.subtitle')}</p>
      </div>

      <Card className="p-4">
        <form className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[2fr_1.2fr_0.8fr_auto]" onSubmit={submit}>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{t('discovery.topic')}</span>
            <Input
              required
              minLength={2}
              maxLength={200}
              value={topic}
              placeholder={t('discovery.topicPlaceholder')}
              onChange={(e) => setTopic(e.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{t('discovery.account')}</span>
            <Select value={accountId} onChange={(e) => setAccountId(e.target.value)} aria-label={t('discovery.account')}>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {accountTitle(a)}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{t('discovery.minMembers')}</span>
            <Input inputMode="numeric" value={minMembers} placeholder="0" onChange={(e) => setMinMembers(e.target.value.replace(/\D/g, ''))} />
          </label>
          <div className="flex items-end">
            <Button type="submit" disabled={start.isPending || running || !accountId || topic.trim().length < 2 || wait > 0}>
              {start.isPending || running ? <Loader2 className="animate-spin" /> : <SearchIcon />}
              {t('discovery.search')}
            </Button>
          </div>
        </form>
        <div role="radiogroup" aria-label={t('discovery.what.label')} className="mt-3 grid gap-2 sm:grid-cols-2">
          {(['chats', 'channels'] as const).map((w) => (
            <label
              key={w}
              className={`flex cursor-pointer items-start gap-2 rounded-md border p-2.5 text-sm ${what === w ? 'border-primary bg-accent/40' : ''}`}
            >
              <input
                type="radio"
                name="discovery-what"
                className="mt-0.5 accent-primary"
                checked={what === w}
                onChange={() => setWhat(w)}
              />
              <span>
                <span className="font-medium">{t(`discovery.what.${w}`)}</span>
                <span className="block text-xs text-muted-foreground">{t(`discovery.what.${w}Hint`)}</span>
              </span>
            </label>
          ))}
        </div>
        <div role="radiogroup" aria-label={t('discovery.modes.label')} className="mt-2 grid gap-2 sm:grid-cols-2">
          {(['precise', 'broad'] as const).map((m) => (
            <label
              key={m}
              className={`flex cursor-pointer items-start gap-2 rounded-md border p-2.5 text-sm ${mode === m ? 'border-primary bg-accent/40' : ''}`}
            >
              <input
                type="radio"
                name="discovery-mode"
                className="mt-0.5 accent-primary"
                checked={mode === m}
                onChange={() => setMode(m)}
              />
              <span>
                <span className="font-medium">{t(`discovery.modes.${m}.title`)}</span>
                <span className="block text-xs text-muted-foreground">{t(`discovery.modes.${m}.hint`)}</span>
              </span>
            </label>
          ))}
        </div>
        <div className="mt-2 flex flex-wrap gap-x-4 text-xs text-muted-foreground">
          {limitText && <span>{limitText}</span>}
          {accounts.length === 0 && !accountsQuery.isPending && <span>{t('discovery.noAccounts')}</span>}
          {wait > 0 && <span className="text-destructive">{t('discovery.cooldown', { seconds: wait })}</span>}
          <label className="flex items-center gap-1.5" title={t('discovery.freshHint')}>
            <Checkbox checked={fresh} onChange={(e) => setFresh(e.target.checked)} aria-label={t('discovery.fresh')} />
            {t('discovery.fresh')}
          </label>
        </div>
        {start.error && <Alert className="mt-3">{errorMessage(t, start.error)}</Alert>}
      </Card>

      {running && data && <Progress stage={data.stage} done={data.progress_done} total={data.progress_total} />}
      {data?.status === 'failed' && (
        <Alert>
          {t('discovery.failed')}: {t(`discovery.failCodes.${data.error_code}`, { defaultValue: data.error_text ?? data.error_code ?? '' })}
        </Alert>
      )}
      {data?.status === 'done' && data.error_code === 'FLOOD_WAIT' && <Alert>{t('discovery.partial')}</Alert>}
      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}

      {data?.status === 'done' &&
        (all.length === 0 ? (
          <Card className="p-8 text-center text-sm text-muted-foreground">{t('discovery.none')}</Card>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm font-medium">
                {t('discovery.found', { found: data.found_total, shown: offered.length })}
              </span>
              {data.kind !== 'channels' && (
                <Select
                  className="h-9 w-auto"
                  value={kind}
                  aria-label={t('discovery.kind.label')}
                  onChange={(e) => setKind(e.target.value as typeof kind)}
                >
                  <option value="all">{t('discovery.kind.all')}</option>
                  <option value="chats">{t('discovery.kind.chats')}</option>
                  <option value="comments">{t('discovery.kind.comments')}</option>
                </Select>
              )}
              {data.kind === 'channels' && <span className="basis-full text-xs text-muted-foreground">{t('discovery.channel.hint')}</span>}
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={showDead} onChange={(e) => setShowDead(e.target.checked)} aria-label={t('discovery.showDead')} />
                {t('discovery.showDead')}
              </label>
              {hidden > 0 && <span className="text-xs text-muted-foreground">{t('discovery.hiddenDead', { count: hidden })}</span>}
              <Button size="sm" variant="outline" className={picked.size === 0 ? 'ml-auto' : undefined} onClick={clearResults}>
                {t('discovery.clearResults')}
              </Button>
              {notShown.length > 0 && (
                <span className="flex basis-full flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span>{t('discovery.dropped.title')}</span>
                  {notShown.map(([reason, count]) => (
                    <span key={reason}>{t(`discovery.dropped.${reason}`, { count, defaultValue: `${reason}: ${count}` })}</span>
                  ))}
                  {dropped > 0 && (
                    <label className="flex items-center gap-1.5 text-foreground">
                      <Checkbox
                        checked={showDropped}
                        onChange={(e) => setShowDropped(e.target.checked)}
                        aria-label={t('discovery.dropped.show')}
                      />
                      {t('discovery.dropped.show')}
                    </label>
                  )}
                </span>
              )}
              {offered.length < (data.results_limit ?? 300) && (
                <span className="basis-full text-xs text-muted-foreground">
                  {t(data.mode === 'precise' ? 'discovery.fewFoundPrecise' : 'discovery.fewFound', { count: offered.length })}
                  {data.mode === 'precise' && (
                    <Button className="ml-2" size="sm" variant="secondary" disabled={start.isPending || running} onClick={() => begin('broad')}>
                      <SearchIcon />
                      {t('discovery.widen')}
                    </Button>
                  )}
                </span>
              )}
              {picked.size > 0 && (
                <div className="sticky top-14 z-20 ml-auto flex items-center gap-2 rounded-lg border bg-card p-2 shadow-sm">
                  <span className="px-2 text-sm font-medium">{t('discovery.selected', { count: picked.size })}</span>
                  <Button size="sm" onClick={() => setDialog(true)}>
                    <UserPlus />
                    {t('discovery.join')}
                  </Button>
                  {isStaff && (
                    <Button size="sm" variant="secondary" onClick={() => setCatalogDialog(true)}>
                      <Library />
                      {t('discovery.catalog.add')}
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => setPicked(new Set())}>
                    {t('discovery.unselect')}
                  </Button>
                </div>
              )}
            </div>
            <Card className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground uppercase">
                  <tr>
                    <th className="w-10 p-3">
                      <Checkbox
                        aria-label={t('accounts.selectAll')}
                        checked={allPicked}
                        onChange={(e) => setPicked(e.target.checked ? new Set(shown.map((c) => c.id)) : new Set())}
                      />
                    </th>
                    <th className="p-3">{t('discovery.columns.group')}</th>
                    <th className="p-3">{t('discovery.columns.liveness')}</th>
                    <th className="p-3">{t('discovery.columns.fit')}</th>
                    <th className="hidden p-3 md:table-cell">{t('discovery.columns.accounts')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {shown.map((c) => (
                    <tr
                      key={c.id}
                      className={picked.has(c.id) ? 'bg-accent/50' : c.hidden_reason ? 'opacity-70' : undefined}
                    >
                      <td className="p-3 align-top">
                        <Checkbox aria-label={c.title} checked={picked.has(c.id)} onChange={() => toggle(c.id)} />
                      </td>
                      <td className="max-w-72 p-3 align-top">
                        <p className="truncate font-medium">{c.title}</p>
                        {c.hidden_reason && (
                          <p className="text-xs">
                            <Badge variant="warning">{t('discovery.dropped.badge')}</Badge>
                          </p>
                        )}
                        {c.is_channel && (
                          <p className="text-xs">
                            <Badge variant="muted">{t('discovery.channel.badge')}</Badge>
                          </p>
                        )}
                        {c.channel_title && (
                          <p className="truncate text-xs">
                            <Badge variant="muted">
                              {t('discovery.commentsOf', { channel: c.channel_title })}
                            </Badge>
                            {c.channel_tg_id != null && <span className="ml-1 text-muted-foreground">{t('discovery.commentsJoin')}</span>}
                          </p>
                        )}
                        <p className="truncate text-xs text-muted-foreground">
                          <a href={`https://t.me/${c.username}`} target="_blank" rel="noreferrer" className="hover:underline">
                            @{c.username}
                          </a>
                          {c.members_count != null &&
                            ` · ${c.is_channel ? t('discovery.channel.subscribers', { count: formatNumber(c.members_count) }) : t('chats.members', { count: c.members_count })}`}
                          {c.slowmode && ` · ${t('discovery.slowmode')}`}
                        </p>
                      </td>
                      <td className="p-3 align-top">
                        <Liveness c={c} aliveFrom={thresholds.aliveFrom} minMembers={thresholds.minMembers} />
                      </td>
                      <td className="p-3 align-top">
                        <Fit value={c.relevance} />
                      </td>
                      <td className="hidden p-3 align-top md:table-cell">
                        {c.accounts_in > 0 && (
                          <Badge variant={c.accounts_in >= c.accounts_total ? 'success' : 'muted'}>
                            {t('discovery.accountsIn', { n: c.accounts_in, total: c.accounts_total })}
                          </Badge>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          </>
        ))}

      <Collections isStaff={isStaff} onNotice={setNotice} />

      {catalogDialog && data && (
        <CatalogDialog
          open
          searchId={data.id}
          candidateIds={[...picked]}
          topic={data.topic}
          onOpenChange={(o) => !o && setCatalogDialog(false)}
          onDone={() => {
            setNotice(t('discovery.catalog.done'))
            setPicked(new Set())
          }}
        />
      )}
      {dialog && data && accountId && (
        <FindDialog
          open
          searchId={data.id}
          candidateIds={[...picked]}
          accounts={accounts}
          defaultAccountId={Number(accountId)}
          onOpenChange={(o) => !o && setDialog(false)}
          onDone={() => {
            setNotice(t('discovery.started'))
            setPicked(new Set())
          }}
        />
      )}
    </div>
  )
}
