import { Activity, Ban, CirclePlay, Loader2, LogOut, MessagesSquare } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { JobProgress } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatNumber, formatRelative } from '@/lib/format'
import { SLOW_JOBS_MS, useJobs, type JobRef } from '@/lib/jobs'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { LeaveDialog } from './LeaveDialog'
import {
  useActivityCheck,
  useChatAction,
  useChatGroups,
  useFolders,
  useStartActivityCheck,
  type ActivityFilter,
  type ChatAccount,
  type ChatActionKind,
  type ChatGroup,
  type ChatState,
} from './queries'
import { activityView, DEFAULT_THRESHOLDS, poolView, suggestLeave, writeView, type Thresholds } from './state'

const PAGE_SIZE = 50
const STATES: ChatState[] = ['active', 'excluded', 'problem', 'left']
const TYPES = ['supergroup', 'group', 'channel'] as const
const ACTIVITY: ActivityFilter[] = ['alive', 'quiet', 'dead', 'unchecked']
const THRESHOLDS_KEY = 'chats.thresholds'

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

/** The user's thresholds of "alive / quiet / dead", remembered in this browser. */
export function useThresholds(): [Thresholds, (t: Thresholds) => void] {
  const [value, setValue] = useState<Thresholds>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(THRESHOLDS_KEY) ?? 'null')
      return saved ? { ...DEFAULT_THRESHOLDS, ...saved } : DEFAULT_THRESHOLDS
    } catch {
      return DEFAULT_THRESHOLDS
    }
  })
  const save = (next: Thresholds) => {
    setValue(next)
    try {
      localStorage.setItem(THRESHOLDS_KEY, JSON.stringify(next))
    } catch {
      // private mode: the thresholds live until the page is closed
    }
  }
  return [value, save]
}

/** A number the user may clear and retype: applied while it is a whole number not below `min`. */
function ThresholdInput({ label, value, min, onChange }: { label: string; value: number; min: number; onChange: (v: number) => void }) {
  const [draft, setDraft] = useState(String(value))
  useEffect(() => setDraft(String(value)), [value])
  return (
    <label className="flex items-center gap-2 text-xs text-muted-foreground">
      <span className="whitespace-nowrap">{label}</span>
      <Input
        inputMode="numeric"
        className="h-9 w-20"
        aria-label={label}
        value={draft}
        aria-invalid={!/^\d+$/.test(draft) || Number(draft) < min ? true : undefined}
        onChange={(e) => {
          setDraft(e.target.value)
          if (/^\d+$/.test(e.target.value) && Number(e.target.value) >= min) onChange(Number(e.target.value))
        }}
      />
    </label>
  )
}

function ChatName({ chat, leaving }: { chat: ChatGroup; leaving?: boolean }) {
  const { t } = useTranslation()
  const meta = [chat.username && `@${chat.username}`, chat.slowmode_seconds > 0 && t('chats.slowmode', { seconds: chat.slowmode_seconds })].filter(Boolean)
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1.5 font-medium">
        <span className="truncate">{chat.title}</span>
        {leaving && <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-label={t('actions.running.leave')} />}
        <Badge variant="muted">{t(`chatType.${chat.type}`)}</Badge>
      </p>
      {meta.length > 0 && <p className="truncate text-xs text-muted-foreground">{meta.join(' · ')}</p>}
    </div>
  )
}

/** Members, messages (posts) of the last day and the label by the user's thresholds. */
function ActivityCell({ chat, thresholds }: { chat: ChatGroup; thresholds: Thresholds }) {
  const { t } = useTranslation()
  const view = activityView(chat, thresholds)
  const unit = chat.type === 'channel' ? 'posts24h' : 'messages24h'
  return (
    <div className="flex flex-col items-start gap-0.5 text-xs">
      {chat.members_count != null && <span>{t('chats.members', { count: chat.members_count })}</span>}
      <Badge variant={view.variant}>{t(`chats.activity.${view.key}`)}</Badge>
      {chat.messages_24h != null && <span>{t(`chats.activity.${unit}`, { count: formatNumber(chat.messages_24h) })}</span>}
      {chat.activity_checked_at && (
        <span className="text-muted-foreground">{t('chats.activity.checked', { time: formatRelative(chat.activity_checked_at) })}</span>
      )}
    </div>
  )
}

/** One account in the chat: its sending state at a glance, the rest in the tooltip. */
function AccountChip({ chat, account }: { chat: ChatGroup; account: ChatAccount }) {
  const { t } = useTranslation()
  const pool = poolView(account)
  const write = writeView({ type: chat.type, can_write: account.can_write, has_comments: chat.has_comments })
  const details = [
    t(`chats.pool.${pool.key}`),
    t(`chats.write.${write.key}`),
    account.is_admin && t('chats.admin'),
    account.is_excluded && account.excluded_reason,
    pool.key === 'problem' && t('chats.errorsInRow', { count: account.consecutive_errors }),
    account.last_success_at && t('chats.lastSuccess', { time: formatRelative(account.last_success_at) }),
  ].filter(Boolean)
  return (
    <Link to={`/accounts/${account.account_id}`} title={details.join(' · ')} className="hover:opacity-80">
      <Badge variant={pool.variant}>
        {account.account_name}
        {write.key === 'no' && chat.type !== 'channel' && ' · ✕'}
      </Badge>
    </Link>
  )
}

function folderTitles(chat: ChatGroup): string[] {
  return [...new Set(chat.accounts.flatMap((a) => a.folders.map((f) => f.title)))]
}

type Props = {
  /** One account (its card): only its chats. */
  accountId?: number
}

/** Chats of the user's accounts, one row per chat with the accounts in it (ADR-039): filters by state and activity,
 * selection, activity check, exclude / include / leave for every account of the chosen chats. */
export function ChatsList({ accountId }: Props) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [account, setAccount] = useState('')
  const [folder, setFolder] = useState('')
  const [state, setState] = useState('')
  const [type, setType] = useState('')
  const [write, setWrite] = useState('')
  const [activity, setActivity] = useState('')
  const [thresholds, setThresholds] = useThresholds()
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Map<number, ChatGroup>>(new Map())
  const [notice, setNotice] = useState<string | null>(null)
  const [fastUntil] = useState(0)
  const [now, setNow] = useState(() => Date.now())
  const [leaving, setLeaving] = useState<{ account_id: number; chat_id: number }[] | null>(null)
  const [checkId, setCheckId] = useState<string | null>(null)
  const q = useDebounced(search.trim())
  const aliveFrom = useDebounced(thresholds.aliveFrom)
  const minMembers = useDebounced(thresholds.minMembers)

  const chosenAccount = accountId ?? (account ? Number(account) : undefined)
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const folders = useFolders(chosenAccount ? [chosenAccount] : [])
  const filters = useMemo(
    () => ({
      account_id: chosenAccount ? [chosenAccount] : undefined,
      folder_id: folder ? Number(folder) : undefined,
      state: (state || undefined) as ChatState | undefined,
      type: type ? [type as (typeof TYPES)[number]] : undefined,
      can_write: write === '' ? undefined : write === 'yes',
      q: q || undefined,
      activity: (activity || undefined) as ActivityFilter | undefined,
      alive_from: aliveFrom,
      min_members: minMembers,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [chosenAccount, folder, state, type, write, q, activity, aliveFrom, minMembers, page],
  )
  useEffect(() => {
    if (fastUntil <= Date.now()) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [fastUntil])
  const list = useChatGroups(filters, fastUntil > now)
  const client = useQueryClient()
  // Leaving is slow on purpose (a pause between groups protects the account): the bar says how far it is, row by row.
  const leaves = useJobs(() => void client.invalidateQueries({ queryKey: ['chats'] }), SLOW_JOBS_MS)
  const action = useChatAction()
  const startCheck = useStartActivityCheck()
  const check = useActivityCheck(checkId)

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const anyFilter = Boolean(q || account || folder || state || type || write || activity)
  const allOnPage = items.length > 0 && items.every((c) => selected.has(c.chat_id))
  const showAccounts = accountId === undefined
  const folderOptions = folders.data ?? []

  // Filters change the list: a selection of rows that are gone would be confusing.
  useEffect(() => setSelected(new Map()), [chosenAccount, folder, state, type, write, q, activity, page])

  function toggle(chat: ChatGroup) {
    const next = new Map(selected)
    if (!next.delete(chat.chat_id)) next.set(chat.chat_id, chat)
    setSelected(next)
  }

  const chosen = [...selected.values()]
  const pairs = (chats: ChatGroup[]) => chats.flatMap((c) => c.accounts.map((a) => ({ account_id: a.account_id, chat_id: c.chat_id })))

  function describe(kind: ChatActionKind, result: { done: unknown[]; skipped: { account_id: number; chat_id: number; code: string }[] }) {
    const title = (s: { chat_id: number }) => items.find((c) => c.chat_id === s.chat_id)?.title ?? `#${s.chat_id}`
    const skipped = result.skipped.map((s) => `${title(s)}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`)
    return [t(`chats.done.${kind}`, { count: result.done.length }), ...(skipped.length ? [skipped.join('; ')] : [])].join(' — ')
  }

  function run(kind: 'exclude' | 'include') {
    setNotice(null)
    action.mutate(
      { action: kind, items: pairs(chosen) },
      {
        onSuccess: (result) => {
          setNotice(describe(kind, result))
          setSelected(new Map())
        },
      },
    )
  }

  function checkActivity() {
    setNotice(null)
    startCheck.mutate(
      chosen.map((c) => c.chat_id),
      {
        onSuccess: (started) => {
          setCheckId(started.id)
          setSelected(new Map())
        },
      },
    )
  }

  function afterLeave(result: { done: unknown[]; skipped: { account_id: number; chat_id: number; code: string }[]; jobs: JobRef[] }) {
    const skipped = result.skipped.map((s) => `${items.find((c) => c.chat_id === s.chat_id)?.title ?? `#${s.chat_id}`}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`)
    setNotice(skipped.length ? skipped.join('; ') : null)
    setSelected(new Map())
    leaves.start(result.jobs) // followed below until the last group is left
  }

  const progress = check.data ?? startCheck.data
  const numberInput = (value: number, key: keyof Thresholds, label: string, min: number) => (
    <ThresholdInput
      label={label}
      value={value}
      min={min}
      onChange={(next) => {
        setThresholds({ ...thresholds, [key]: next })
        setPage(0)
      }}
    />
  )

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Input
          type="search"
          className="lg:col-span-2"
          placeholder={t('chats.search')}
          aria-label={t('chats.search')}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(0)
          }}
        />
        {showAccounts && (
          <Select
            aria-label={t('chats.account')}
            value={account}
            onChange={(e) => {
              setAccount(e.target.value)
              setFolder('')
              setPage(0)
            }}
          >
            <option value="">{t('chats.anyAccount')}</option>
            {accounts.data?.items.map((a) => (
              <option key={a.id} value={a.id}>
                {accountTitle(a)}
              </option>
            ))}
          </Select>
        )}
        <Select
          aria-label={t('chats.folder')}
          value={folder}
          disabled={showAccounts && !account}
          title={showAccounts && !account ? t('chats.folderNeedsAccount') : undefined}
          onChange={(e) => {
            setFolder(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('chats.anyFolder')}</option>
          {folderOptions.map((f) => (
            <option key={f.id} value={f.id}>
              {f.emoticon ? `${f.emoticon} ` : ''}
              {f.title} ({f.chats_count})
            </option>
          ))}
        </Select>
        <Select aria-label={t('chats.state')} value={state} onChange={(e) => (setState(e.target.value), setPage(0))}>
          <option value="">{t('chats.anyState')}</option>
          {STATES.map((s) => (
            <option key={s} value={s}>
              {t(`chats.pool.${s}`)}
            </option>
          ))}
        </Select>
        <Select aria-label={t('chats.type')} value={type} onChange={(e) => (setType(e.target.value), setPage(0))}>
          <option value="">{t('chats.anyType')}</option>
          {TYPES.map((x) => (
            <option key={x} value={x}>
              {t(`chatType.${x}`)}
            </option>
          ))}
        </Select>
        <Select aria-label={t('chats.rights')} value={write} onChange={(e) => (setWrite(e.target.value), setPage(0))}>
          <option value="">{t('chats.anyRights')}</option>
          <option value="yes">{t('chats.canWrite')}</option>
          <option value="no">{t('chats.cannotWrite')}</option>
        </Select>
        <Select aria-label={t('chats.activity.filter')} value={activity} onChange={(e) => (setActivity(e.target.value), setPage(0))}>
          <option value="">{t('chats.activity.any')}</option>
          {ACTIVITY.map((a) => (
            <option key={a} value={a}>
              {t(`chats.activity.${a}`)}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        {numberInput(thresholds.aliveFrom, 'aliveFrom', t('chats.activity.aliveFrom'), 1)}
        {numberInput(thresholds.minMembers, 'minMembers', t('chats.activity.minMembers'), 0)}
        <span className="text-xs text-muted-foreground">{t('chats.activity.thresholdsHint')}</span>
      </div>

      {chosen.length > 0 && (
        <div className="sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2 shadow-sm">
          <span className="px-2 text-sm font-medium">{t('accounts.selected', { count: chosen.length })}</span>
          <Button variant="secondary" size="sm" disabled={startCheck.isPending || (progress != null && !progress.finished)} onClick={checkActivity}>
            <Activity />
            {t('chats.activity.check')}
          </Button>
          <Button variant="secondary" size="sm" disabled={action.isPending} onClick={() => run('exclude')}>
            <Ban />
            {t('chats.exclude')}
          </Button>
          <Button variant="secondary" size="sm" disabled={action.isPending} onClick={() => run('include')}>
            <CirclePlay />
            {t('chats.include')}
          </Button>
          <Button variant="destructive" size="sm" onClick={() => setLeaving(pairs(chosen))}>
            <LogOut />
            {t('chats.leave')}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setSelected(new Map())}>
            {t('accounts.clearSelection')}
          </Button>
        </div>
      )}

      {progress && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
          {!progress.finished && <Loader2 className="size-4 animate-spin" />}
          <span>
            {progress.finished
              ? t('chats.activity.finished', { done: progress.done, total: progress.total })
              : t('chats.activity.running', { done: progress.done + progress.failed, total: progress.total })}
          </span>
          {progress.failed > 0 && (
            <span className="text-muted-foreground">
              {t('chats.activity.failed', { count: progress.failed })}:{' '}
              {Object.entries(progress.errors)
                .map(([code, n]) => `${t(`chats.activity.errors.${code}`, { defaultValue: code })} (${n})`)
                .join(', ')}
            </span>
          )}
          {progress.missing.length > 0 && <span className="text-muted-foreground">{t('chats.activity.missing', { count: progress.missing.length })}</span>}
        </div>
      )}

      {(leaves.running || leaves.outcome) && (
        <JobProgress
          running={leaves.running}
          finished={leaves.finished}
          total={leaves.total}
          outcome={leaves.outcome}
          label={t('actions.running.leave')}
          doneText={t('actions.finished.leave')}
          hint={t('chats.leaveSlow', { minutes: Math.max(1, Math.round(((leaves.total - leaves.finished) * 50) / 60)) })}
        />
      )}
      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}
      {(action.error || list.error || startCheck.error) && <Alert>{errorMessage(t, action.error ?? list.error ?? startCheck.error)}</Alert>}

      {list.isPending ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center gap-3 p-10 text-center">
          <MessagesSquare className="size-8 text-muted-foreground" aria-hidden />
          <p className="font-medium">{anyFilter ? t('chats.nothingFound') : t('chats.empty')}</p>
          {!anyFilter && <p className="text-sm text-muted-foreground">{t('chats.emptyHint')}</p>}
        </Card>
      ) : (
        <>
          <Card className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground uppercase">
                <tr>
                  <th className="w-10 p-3">
                    <Checkbox
                      aria-label={t('accounts.selectAll')}
                      checked={allOnPage}
                      onChange={(e) => setSelected(e.target.checked ? new Map(items.map((c) => [c.chat_id, c])) : new Map())}
                    />
                  </th>
                  <th className="p-3">{t('chats.chat')}</th>
                  <th className="p-3">{t('chats.activity.column')}</th>
                  <th className="p-3">{showAccounts ? t('chats.accounts') : t('chats.state')}</th>
                  <th className="p-3">{t('chats.folders')}</th>
                  <th className="p-3" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((c) => {
                  const leaveable = c.accounts.filter(suggestLeave)
                  return (
                    <tr key={c.chat_id} className={selected.has(c.chat_id) ? 'bg-accent/50' : undefined}>
                      <td className="p-3 align-top">
                        <Checkbox aria-label={c.title} checked={selected.has(c.chat_id)} onChange={() => toggle(c)} />
                      </td>
                      <td className="max-w-72 p-3 align-top">
                        <ChatName chat={c} leaving={leaves.stateOf(c.chat_id) !== null} />
                      </td>
                      <td className="p-3 align-top">
                        <ActivityCell chat={c} thresholds={thresholds} />
                      </td>
                      <td className="max-w-80 p-3 align-top">
                        <div className="flex flex-wrap gap-1">
                          {c.accounts.map((a) => (
                            <AccountChip key={a.account_id} chat={c} account={a} />
                          ))}
                        </div>
                      </td>
                      <td className="max-w-48 p-3 align-top">
                        <div className="flex flex-wrap gap-1">
                          {folderTitles(c).map((f) => (
                            <Badge key={f}>{f}</Badge>
                          ))}
                        </div>
                      </td>
                      <td className="p-3 text-right align-top">
                        {leaveable.length > 0 && (
                          <Button variant="outline" size="sm" title={t('chats.leaveHint')}
                            onClick={() => setLeaving(leaveable.map((a) => ({ account_id: a.account_id, chat_id: c.chat_id })))}>
                            <LogOut />
                            {t('chats.leave')}
                          </Button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </Card>

          <div className="flex flex-col gap-2 md:hidden">
            {items.map((c) => (
              <Card key={c.chat_id} className={`flex gap-3 p-3 ${selected.has(c.chat_id) ? 'bg-accent/50' : ''}`}>
                <Checkbox aria-label={c.title} checked={selected.has(c.chat_id)} onChange={() => toggle(c)} />
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <ChatName chat={c} leaving={leaves.stateOf(c.chat_id) !== null} />
                  <ActivityCell chat={c} thresholds={thresholds} />
                  <div className="flex flex-wrap gap-1">
                    {c.accounts.map((a) => (
                      <AccountChip key={a.account_id} chat={c} account={a} />
                    ))}
                  </div>
                </div>
              </Card>
            ))}
          </div>

          {total > PAGE_SIZE && (
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground">
                {t('accounts.range', { from: page * PAGE_SIZE + 1, to: page * PAGE_SIZE + items.length, total })}
              </span>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                  {t('common.back')}
                </Button>
                <Button variant="outline" size="sm" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
                  {t('common.next')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      {leaving && <LeaveDialog open items={leaving} onOpenChange={(o) => !o && setLeaving(null)} onDone={afterLeave} />}
    </div>
  )
}
