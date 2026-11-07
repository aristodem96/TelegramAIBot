import { Ban, CirclePlay, Loader2, LogOut, MessagesSquare } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatRelative } from '@/lib/format'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { LeaveDialog } from './LeaveDialog'
import { useChatAction, useChats, useFolders, type ChatActionKind, type ChatLink, type ChatState } from './queries'
import { poolView, rowKey, suggestLeave, writeView } from './state'

const PAGE_SIZE = 50
const FAST_POLL_MS = 60_000 // leaving runs in the background, one group after another
const STATES: ChatState[] = ['active', 'excluded', 'problem', 'left']
const TYPES = ['supergroup', 'group', 'channel'] as const

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

function ChatName({ chat }: { chat: ChatLink }) {
  const { t } = useTranslation()
  const meta = [
    chat.username && `@${chat.username}`,
    chat.members_count != null && t('chats.members', { count: chat.members_count }),
    chat.slowmode_seconds > 0 && t('chats.slowmode', { seconds: chat.slowmode_seconds }),
  ].filter(Boolean)
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1.5 font-medium">
        <span className="truncate">{chat.title}</span>
        <Badge variant="muted">{t(`chatType.${chat.type}`)}</Badge>
      </p>
      {meta.length > 0 && <p className="truncate text-xs text-muted-foreground">{meta.join(' · ')}</p>}
    </div>
  )
}

function WriteBadge({ chat }: { chat: ChatLink }) {
  const { t } = useTranslation()
  const view = writeView(chat)
  return (
    <Badge variant={view.variant}>
      {t(`chats.write.${view.key}`)}
      {chat.is_admin && ` · ${t('chats.admin')}`}
    </Badge>
  )
}

function PoolBadge({ chat }: { chat: ChatLink }) {
  const { t } = useTranslation()
  const view = poolView(chat)
  return (
    <div className="flex flex-col items-start gap-0.5">
      <Badge variant={view.variant}>
        {t(`chats.pool.${view.key}`)}
        {view.key === 'problem' && ` · ${t('chats.errorsInRow', { count: chat.consecutive_errors })}`}
      </Badge>
      {chat.is_excluded && chat.excluded_reason && (
        <span className="max-w-48 truncate text-xs text-muted-foreground" title={chat.excluded_reason}>
          {chat.excluded_reason}
        </span>
      )}
    </div>
  )
}

function Folders({ chat }: { chat: ChatLink }) {
  return (
    <div className="flex flex-wrap gap-1">
      {chat.folders.map((f) => (
        <Badge key={f.id} variant="default">
          {f.title}
        </Badge>
      ))}
    </div>
  )
}

type Props = {
  /** One account (its card): no account column or filter. */
  accountId?: number
}

/** Chats of the user's accounts: filters, selection, exclude / include / leave. Used by the page and the account card. */
export function ChatsList({ accountId }: Props) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [account, setAccount] = useState('')
  const [folder, setFolder] = useState('')
  const [state, setState] = useState('')
  const [type, setType] = useState('')
  const [write, setWrite] = useState('')
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Map<string, ChatLink>>(new Map())
  const [notice, setNotice] = useState<string | null>(null)
  const [fastUntil, setFastUntil] = useState(0)
  const [now, setNow] = useState(() => Date.now())
  const [leaving, setLeaving] = useState<ChatLink[] | null>(null)
  const q = useDebounced(search.trim())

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
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [chosenAccount, folder, state, type, write, q, page],
  )
  useEffect(() => {
    if (fastUntil <= Date.now()) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [fastUntil])
  const list = useChats(filters, fastUntil > now)
  const action = useChatAction()

  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const anyFilter = Boolean(q || account || folder || state || type || write)
  const allOnPage = items.length > 0 && items.every((c) => selected.has(rowKey(c)))
  const showAccount = accountId === undefined
  const folderOptions = folders.data ?? []

  // Filters change the list: a selection of rows that are gone would be confusing.
  useEffect(() => setSelected(new Map()), [chosenAccount, folder, state, type, write, q, page])

  function toggle(chat: ChatLink) {
    const next = new Map(selected)
    if (!next.delete(rowKey(chat))) next.set(rowKey(chat), chat)
    setSelected(next)
  }

  function describe(kind: ChatActionKind, result: { done: unknown[]; skipped: { account_id: number; chat_id: number; code: string }[] }) {
    const title = (s: { account_id: number; chat_id: number }) =>
      items.find((c) => c.account_id === s.account_id && c.chat_id === s.chat_id)?.title ?? `#${s.chat_id}`
    const skipped = result.skipped.map((s) => `${title(s)}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`)
    return [t(`chats.done.${kind}`, { count: result.done.length }), ...(skipped.length ? [skipped.join('; ')] : [])].join(' — ')
  }

  function run(kind: 'exclude' | 'include') {
    setNotice(null)
    action.mutate(
      {
        action: kind,
        items: [...selected.values()].map((c) => ({ account_id: c.account_id, chat_id: c.chat_id })),
      },
      {
        onSuccess: (result) => {
          setNotice(describe(kind, result))
          setSelected(new Map())
        },
      },
    )
  }

  function afterLeave(result: { done: unknown[]; skipped: { account_id: number; chat_id: number; code: string }[] }) {
    setNotice(describe('leave', result))
    setSelected(new Map())
    setFastUntil(Date.now() + FAST_POLL_MS)
    setNow(Date.now())
  }

  const chosen = [...selected.values()]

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
        {showAccount && (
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
          disabled={showAccount && !account}
          title={showAccount && !account ? t('chats.folderNeedsAccount') : undefined}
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
        <Select
          aria-label={t('chats.state')}
          value={state}
          onChange={(e) => {
            setState(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('chats.anyState')}</option>
          {STATES.map((s) => (
            <option key={s} value={s}>
              {t(`chats.pool.${s}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('chats.type')}
          value={type}
          onChange={(e) => {
            setType(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('chats.anyType')}</option>
          {TYPES.map((x) => (
            <option key={x} value={x}>
              {t(`chatType.${x}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('chats.rights')}
          value={write}
          onChange={(e) => {
            setWrite(e.target.value)
            setPage(0)
          }}
        >
          <option value="">{t('chats.anyRights')}</option>
          <option value="yes">{t('chats.canWrite')}</option>
          <option value="no">{t('chats.cannotWrite')}</option>
        </Select>
      </div>

      {chosen.length > 0 && (
        <div className="sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card p-2 shadow-sm">
          <span className="px-2 text-sm font-medium">{t('accounts.selected', { count: chosen.length })}</span>
          <Button variant="secondary" size="sm" disabled={action.isPending} onClick={() => run('exclude')}>
            <Ban />
            {t('chats.exclude')}
          </Button>
          <Button variant="secondary" size="sm" disabled={action.isPending} onClick={() => run('include')}>
            <CirclePlay />
            {t('chats.include')}
          </Button>
          <Button variant="destructive" size="sm" onClick={() => setLeaving(chosen)}>
            <LogOut />
            {t('chats.leave')}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setSelected(new Map())}>
            {t('accounts.clearSelection')}
          </Button>
        </div>
      )}

      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}
      {(action.error || list.error) && <Alert>{errorMessage(t, action.error ?? list.error)}</Alert>}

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
                      onChange={(e) =>
                        setSelected(e.target.checked ? new Map(items.map((c) => [rowKey(c), c])) : new Map())
                      }
                    />
                  </th>
                  <th className="p-3">{t('chats.chat')}</th>
                  {showAccount && <th className="p-3">{t('chats.account')}</th>}
                  <th className="p-3">{t('chats.rights')}</th>
                  <th className="p-3">{t('chats.folders')}</th>
                  <th className="p-3">{t('chats.state')}</th>
                  <th className="p-3" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((c) => (
                  <tr key={rowKey(c)} className={selected.has(rowKey(c)) ? 'bg-accent/50' : undefined}>
                    <td className="p-3">
                      <Checkbox aria-label={c.title} checked={selected.has(rowKey(c))} onChange={() => toggle(c)} />
                    </td>
                    <td className="max-w-72 p-3">
                      <ChatName chat={c} />
                    </td>
                    {showAccount && (
                      <td className="p-3">
                        <Link to={`/accounts/${c.account_id}`} className="hover:underline">
                          {c.account_name}
                        </Link>
                      </td>
                    )}
                    <td className="p-3">
                      <WriteBadge chat={c} />
                    </td>
                    <td className="max-w-48 p-3">
                      <Folders chat={c} />
                    </td>
                    <td className="p-3">
                      <PoolBadge chat={c} />
                      {c.last_success_at && (
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          {t('chats.lastSuccess', { time: formatRelative(c.last_success_at) })}
                        </p>
                      )}
                    </td>
                    <td className="p-3 text-right">
                      {suggestLeave(c) && (
                        <Button variant="outline" size="sm" onClick={() => setLeaving([c])} title={t('chats.leaveHint')}>
                          <LogOut />
                          {t('chats.leave')}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <div className="flex flex-col gap-2 md:hidden">
            {items.map((c) => (
              <Card key={rowKey(c)} className={`flex gap-3 p-3 ${selected.has(rowKey(c)) ? 'bg-accent/50' : ''}`}>
                <Checkbox aria-label={c.title} checked={selected.has(rowKey(c))} onChange={() => toggle(c)} />
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <ChatName chat={c} />
                  {showAccount && <p className="text-xs text-muted-foreground">{c.account_name}</p>}
                  <div className="flex flex-wrap items-center gap-2">
                    <WriteBadge chat={c} />
                    <PoolBadge chat={c} />
                  </div>
                  <Folders chat={c} />
                  {suggestLeave(c) && (
                    <Button variant="outline" size="sm" className="self-start" onClick={() => setLeaving([c])}>
                      <LogOut />
                      {t('chats.leave')}
                    </Button>
                  )}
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
                <Button
                  variant="outline"
                  size="sm"
                  disabled={(page + 1) * PAGE_SIZE >= total}
                  onClick={() => setPage(page + 1)}
                >
                  {t('common.next')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}

      {leaving && (
        <LeaveDialog
          open
          items={leaving.map((c) => ({ account_id: c.account_id, chat_id: c.chat_id }))}
          onOpenChange={(o) => !o && setLeaving(null)}
          onDone={afterLeave}
        />
      )}
    </div>
  )
}
