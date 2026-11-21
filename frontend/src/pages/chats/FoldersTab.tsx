import { Check, ChevronDown, ChevronRight, Copy, FolderOpen, Link2, Loader2, LogOut, RefreshCw } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { JobProgress } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Select } from '@/components/ui/select'
import { SLOW_JOBS_MS, useJobs, type JobRef } from '@/lib/jobs'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { LeaveDialog } from './LeaveDialog'
import { LeaveFolderDialog } from './LeaveFolderDialog'
import { useCreateFolderLink, useFolders, useShareFolderUpdate, type Folder } from './queries'

const REFRESH_MS = 15_000
const FAST_REFRESH_MS = 3_000 // leaving runs in the background: the list refreshes quickly for a while
const FAST_FOR_MS = 60_000

type Pair = { account_id: number; chat_id: number }
type Result = { done: unknown[]; skipped: { code: string }[] }

/** The folder's share links, or a button to make one (its account does it in Telegram). */
function FolderLinks({ folder }: { folder: Folder }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const create = useCreateFolderLink()
  const share = useShareFolderUpdate()
  const jobs = useJobs(() => void client.invalidateQueries({ queryKey: ['chats'] }), SLOW_JOBS_MS)
  const [copied, setCopied] = useState<string | null>(null)
  const busy = create.isPending || share.isPending || jobs.running
  const others = folder.shared_accounts ?? 0
  const failed = jobs.outcome?.failed[0]
  const links = folder.invite_links ?? []

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(url)
    } catch {
      setCopied(null)
    }
  }

  return (
    <div className="flex flex-col gap-1.5 text-sm">
      {links.map((url) => (
        <div key={url} className="flex flex-wrap items-center gap-2">
          <Link2 className="size-4 text-muted-foreground" aria-hidden />
          <a href={url} target="_blank" rel="noreferrer" className="truncate text-primary hover:underline">
            {url}
          </a>
          <Button variant="ghost" size="sm" onClick={() => void copy(url)} aria-label={t('chats.folderTab.copy')}>
            {copied === url ? <Check /> : <Copy />}
            {copied === url ? t('chats.folderTab.copied') : t('chats.folderTab.copy')}
          </Button>
        </div>
      ))}
      {links.length > 0 && others > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => share.mutate(folder.id, { onSuccess: (r) => jobs.start(r.jobs) })}
          >
            {busy && share.isSuccess ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            {t('chats.folderTab.shareUpdate', { count: others })}
          </Button>
          <span className="text-xs text-muted-foreground">{t('chats.folderTab.shareUpdateHint')}</span>
        </div>
      )}
      {share.isSuccess && jobs.running && (
        <JobProgress running finished={jobs.finished} total={jobs.total} outcome={null} label={t('chats.folderTab.sharing')} doneText="" />
      )}
      {share.isSuccess && jobs.outcome && !jobs.outcome.failed.length && (
        <p role="status" className="text-xs text-primary">{t('chats.folderTab.shared_done')}</p>
      )}
      {share.error && <Alert>{errorMessage(t, share.error)}</Alert>}
      {links.length === 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => create.mutate(folder.id, { onSuccess: (ref) => jobs.start([ref]) })}
          >
            {busy ? <Loader2 className="animate-spin" /> : <Link2 />}
            {t('chats.folderTab.makeLink')}
          </Button>
          <span className="text-xs text-muted-foreground">{t('chats.folderTab.makeLinkHint')}</span>
        </div>
      )}
      {failed && (
        <Alert>
          {t('chats.folderTab.linkFailed', {
            reason: t(`chats.folderTab.fail.${failed.replace(/^failed\s*/, '')}`, { defaultValue: failed.replace(/^failed\s*/, '') }),
          })}
        </Alert>
      )}
      {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
    </div>
  )
}

function FolderCard({
  folder,
  selected,
  onToggle,
  onLeaveFolder,
  onLeaveGroup,
}: {
  folder: Folder
  selected: boolean
  onToggle: () => void
  onLeaveFolder: () => void
  onLeaveGroup: (pair: Pair) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <Card className={`flex flex-col gap-3 p-4 ${selected ? 'bg-accent/50' : ''}`}>
      <div className="flex flex-wrap items-center gap-3">
        <Checkbox aria-label={folder.title} checked={selected} onChange={onToggle} />
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-1.5 font-medium">
            <span className="truncate">
              {folder.emoticon ? `${folder.emoticon} ` : ''}
              {folder.title}
            </span>
            <Badge variant={folder.is_chatlist ? 'default' : 'muted'}>
              {t(folder.is_chatlist ? 'chats.folderTab.shared' : 'chats.folderTab.regular')}
            </Badge>
          </p>
          <p className="text-xs text-muted-foreground">
            <Link to={`/accounts/${folder.account_id}`} className="hover:underline">
              {folder.account_name}
            </Link>
            {' · '}
            {t('chats.folderTab.counts', { count: folder.chats_count, members: folder.members_count })}
          </p>
        </div>
        <Button variant="ghost" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <ChevronDown /> : <ChevronRight />}
          {t(open ? 'chats.folderTab.hideChats' : 'chats.folderTab.showChats')}
        </Button>
        <Button variant="outline" size="sm" onClick={onLeaveFolder}>
          <LogOut />
          {t('chats.folderTab.leave')}
        </Button>
      </div>
      <FolderLinks folder={folder} />
      {open &&
        (folder.chats.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('chats.folderTab.noChats')}</p>
        ) : (
          <ul className="divide-y rounded-md border text-sm">
            {folder.chats.map((c) => (
              <li key={c.chat_id} className="flex items-center gap-2 p-2">
                <span className="min-w-0 flex-1 truncate">{c.title}</span>
                <Badge variant="muted">{t(`chatType.${c.type}`)}</Badge>
                {c.is_member ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={`${t('chats.folderTab.leaveGroup')}: ${c.title}`}
                    onClick={() => onLeaveGroup({ account_id: folder.account_id, chat_id: c.chat_id })}
                  >
                    <LogOut />
                    {t('chats.folderTab.leaveGroup')}
                  </Button>
                ) : (
                  <Badge variant="warning">{t('chats.folderTab.left')}</Badge>
                )}
              </li>
            ))}
          </ul>
        ))}
    </Card>
  )
}

/** The "Folders" tab (ADR-041): folders of the user's accounts with their groups; leave a folder (with or without its
 * groups) or a single group of it. */
export function FoldersTab() {
  const { t } = useTranslation()
  const [account, setAccount] = useState('')
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [leavingFolders, setLeavingFolders] = useState<Folder[] | null>(null)
  const [leavingGroups, setLeavingGroups] = useState<Pair[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [fastUntil, setFastUntil] = useState(0)
  const client = useQueryClient()
  const leaves = useJobs(() => void client.invalidateQueries({ queryKey: ['chats'] }), SLOW_JOBS_MS)
  const [leaveKind, setLeaveKind] = useState<'leave' | 'leaveFolder'>('leave')

  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const list = useFolders(account ? [Number(account)] : [], fastUntil > Date.now() ? FAST_REFRESH_MS : REFRESH_MS)
  const folders = list.data ?? []
  const chosen = folders.filter((f) => selected.has(f.id))

  function toggle(id: number) {
    const next = new Set(selected)
    if (!next.delete(id)) next.add(id)
    setSelected(next)
  }

  function started(text: string, jobs: JobRef[], kind: 'leave' | 'leaveFolder') {
    setNotice(text)
    setSelected(new Set())
    setFastUntil(Date.now() + FAST_FOR_MS)
    setLeaveKind(kind)
    leaves.start(jobs) // followed below until the last group and folder are left
  }

  const skipped = (r: Result) =>
    r.skipped.length ? ` — ${[...new Set(r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })))].join('; ')}` : ''

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select
          className="sm:w-64"
          aria-label={t('chats.folderTab.account')}
          value={account}
          onChange={(e) => {
            setAccount(e.target.value)
            setSelected(new Set())
          }}
        >
          <option value="">{t('chats.folderTab.anyAccount')}</option>
          {accounts.data?.items.map((a) => (
            <option key={a.id} value={a.id}>
              {accountTitle(a)}
            </option>
          ))}
        </Select>
        {folders.length > 0 && (
          <label className="flex items-center gap-2 text-sm">
            <Checkbox
              aria-label={t('chats.folderTab.selectAll')}
              checked={chosen.length === folders.length}
              onChange={(e) => setSelected(e.target.checked ? new Set(folders.map((f) => f.id)) : new Set())}
            />
            {t('chats.folderTab.selectAll')}
          </label>
        )}
        {chosen.length > 0 && (
          <Button variant="destructive" size="sm" onClick={() => setLeavingFolders(chosen)}>
            <LogOut />
            {t('chats.folderTab.leave')} ({chosen.length})
          </Button>
        )}
      </div>

      {(leaves.running || leaves.outcome) && (
        <JobProgress
          running={leaves.running}
          finished={leaves.finished}
          total={leaves.total}
          outcome={leaves.outcome}
          label={t(`actions.running.${leaveKind}`)}
          doneText={t(`actions.finished.${leaveKind}`)}
          hint={t('chats.leaveSlow', { minutes: Math.max(1, Math.round(((leaves.total - leaves.finished) * 50) / 60)) })}
        />
      )}
      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}
      {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}

      {list.isPending ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : folders.length === 0 ? (
        <Card className="flex flex-col items-center gap-3 p-10 text-center">
          <FolderOpen className="size-8 text-muted-foreground" aria-hidden />
          <p className="font-medium">{t('chats.folderTab.empty')}</p>
          <p className="text-sm text-muted-foreground">{t('chats.folderTab.emptyHint')}</p>
        </Card>
      ) : (
        <div className="flex flex-col gap-2">
          {folders.map((f) => (
            <FolderCard
              key={f.id}
              folder={f}
              selected={selected.has(f.id)}
              onToggle={() => toggle(f.id)}
              onLeaveFolder={() => setLeavingFolders([f])}
              onLeaveGroup={(pair) => setLeavingGroups([pair])}
            />
          ))}
        </div>
      )}

      {leavingFolders && (
        <LeaveFolderDialog
          open
          folders={leavingFolders}
          onOpenChange={(o) => !o && setLeavingFolders(null)}
          onDone={(r) => started(skipped(r).replace(/^ — /, ''), r.jobs, 'leaveFolder')}
        />
      )}
      {leavingGroups && (
        <LeaveDialog
          open
          items={leavingGroups}
          onOpenChange={(o) => !o && setLeavingGroups(null)}
          onDone={(r) => started(skipped(r).replace(/^ — /, ''), r.jobs, 'leave')}
        />
      )}
    </div>
  )
}
