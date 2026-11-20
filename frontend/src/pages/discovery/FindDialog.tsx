import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { useAction } from '@/pages/accounts/queries'
import { useFolders } from '@/pages/chats/queries'
import { accountTitle, type Account } from '@/pages/accounts/state'

import { useCreateCollection, useDiscoveryLimits } from './queries'

const FOLDER_TITLE_MAX = 12 // Telegram: a folder name is up to 12 characters

type Props = {
  searchId: number
  candidateIds: number[]
  accounts: Account[]
  defaultAccountId: number
  open: boolean
  onOpenChange: (open: boolean) => void
  onDone: () => void
}

/** Choose the accounts (the first one joins and builds the folders, the others join by the folders' links) and, if
 * wanted, the folder name; otherwise the AI names it (ADR-042). */
export function FindDialog({ searchId, candidateIds, accounts, defaultAccountId, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const create = useCreateCollection()
  const [order, setOrder] = useState<number[]>([defaultAccountId])
  const [title, setTitle] = useState('')
  const [target, setTarget] = useState<'new' | 'existing'>('new')
  const [folderId, setFolderId] = useState('')
  const lead = accounts.find((a) => a.id === order[0])
  const limits = useDiscoveryLimits().data
  // Our list of folders is refreshed by the periodic sync (every 12-24 h): a folder made a moment ago (by an earlier
  // search or in the Telegram app) is not in it yet. Choosing "existing" re-syncs the lead account once and polls.
  const sync = useAction()
  const [synced, setSynced] = useState<Set<number>>(new Set())
  const [refreshing, setRefreshing] = useState<number | null>(null)
  const leadId = order[0]
  useEffect(() => {
    if (target !== 'existing' || !leadId || synced.has(leadId)) return
    setSynced((prev) => new Set(prev).add(leadId))
    setRefreshing(leadId)
    sync.mutate({ action: 'sync', ids: [leadId], log_out: false, replace: false }, { onError: () => setRefreshing(null) })
    const stop = window.setTimeout(() => setRefreshing((r) => (r === leadId ? null : r)), 45_000)
    return () => window.clearTimeout(stop)
  }, [target, leadId]) // eslint-disable-line react-hooks/exhaustive-deps
  const folders = useFolders(target === 'existing' && leadId ? [leadId] : [], refreshing === leadId ? 3000 : false)
  const capacity = lead?.is_premium ? (limits?.folder_chats_premium ?? 200) : (limits?.folder_chats ?? 100)
  const list = target === 'existing' ? (folders.data ?? []).filter((x) => x.account_id === order[0]) : []
  const chosen = list.find((x) => String(x.id) === folderId)
  const free = chosen ? capacity - chosen.chats_count : null

  function toggle(id: number) {
    setFolderId('') // the folders belong to the first account: another lead has other folders
    setOrder((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]))
  }

  function confirm() {
    create.mutate(
      {
        search_id: searchId,
        candidate_ids: candidateIds,
        account_ids: order,
        title: target === 'new' ? title.trim() || null : null,
        folder_id: target === 'existing' ? Number(folderId) : null,
      },
      {
        onSuccess: () => {
          onOpenChange(false)
          onDone()
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('discovery.dialog.title')}</DialogTitle>
          <DialogDescription>{t('discovery.dialog.description', { count: candidateIds.length })}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium">{t('discovery.dialog.accounts')}</p>
          <ul className="flex max-h-56 flex-col gap-1 overflow-y-auto">
            {accounts.map((a) => (
              <li key={a.id}>
                <label className="flex items-center gap-2 rounded-md p-1.5 text-sm hover:bg-accent">
                  <Checkbox checked={order.includes(a.id)} onChange={() => toggle(a.id)} aria-label={accountTitle(a)} />
                  <span className="min-w-0 flex-1 truncate">{accountTitle(a)}</span>
                  {order[0] === a.id && <Badge>{t('discovery.dialog.lead')}</Badge>}
                </label>
              </li>
            ))}
          </ul>
        </div>
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium">{t('discovery.dialog.target')}</p>
          <div role="radiogroup" aria-label={t('discovery.dialog.target')} className="grid gap-2 sm:grid-cols-2">
            {(['new', 'existing'] as const).map((v) => (
              <label key={v} className={`flex cursor-pointer flex-col gap-0.5 rounded-lg border p-3 text-sm ${target === v ? 'border-primary bg-primary/5' : 'hover:bg-accent/40'}`}>
                <span className="flex items-center gap-2 font-medium">
                  <input type="radio" name="folder-target" className="accent-primary" checked={target === v} onChange={() => setTarget(v)} />
                  {t(`discovery.dialog.targets.${v}`)}
                </span>
                <span className="text-xs text-muted-foreground">{t(`discovery.dialog.targets.${v}Hint`)}</span>
              </label>
            ))}
          </div>
        </div>
        {target === 'new' ? (
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{t('discovery.dialog.folderName')}</span>
            <Input
              value={title}
              aria-label={t('discovery.dialog.folderName')}
              maxLength={FOLDER_TITLE_MAX}
              placeholder={t('discovery.dialog.folderNamePlaceholder')}
              onChange={(e) => setTitle(e.target.value)}
            />
            <span className="text-xs text-muted-foreground">{t('discovery.dialog.folderNameHint', { max: FOLDER_TITLE_MAX })}</span>
          </label>
        ) : (
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor="existing-folder" className="font-medium">
              {t('discovery.dialog.existingFolder', { account: lead ? accountTitle(lead) : '' })}
            </label>
            <Select id="existing-folder" value={folderId} onChange={(e) => setFolderId(e.target.value)}>
              <option value="">{folders.isPending ? t('common.loading') : t('discovery.dialog.pickFolder')}</option>
              {list.map((x) => (
                <option key={x.id} value={x.id} disabled={capacity - x.chats_count <= 0}>
                  {x.title} ({x.chats_count}/{capacity})
                </option>
              ))}
            </Select>
            {refreshing === leadId && (
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Loader2 className="size-3 animate-spin" />
                {t('discovery.dialog.refreshingFolders')}
              </span>
            )}
            {!folders.isPending && refreshing !== leadId && list.length === 0 && (
              <span className="text-xs text-muted-foreground">{t('discovery.dialog.noFolders')}</span>
            )}
            {free !== null && (
              <span className={`text-xs ${candidateIds.length > free ? 'text-destructive' : 'text-muted-foreground'}`}>
                {t('discovery.dialog.room', { free, chosen: candidateIds.length })}
              </span>
            )}
            <span className="text-xs text-muted-foreground">{t('discovery.dialog.existingHint')}</span>
          </div>
        )}
        {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button disabled={create.isPending || order.length === 0 || (target === 'existing' && !folderId)} onClick={confirm}>
            {create.isPending && <Loader2 className="animate-spin" />}
            {t('discovery.dialog.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
