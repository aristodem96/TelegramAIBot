import { Loader2, Plus, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { useFolders } from '@/pages/chats/queries'

import { useAllChatOptions, useChatOptions, type ChatOption } from './queries'
import type { StepProps } from './steps1'
import type { FormTarget } from './state'

const PAGE = 30

const toTarget = (o: ChatOption): FormTarget => ({
  chatId: o.chat_id,
  title: o.title,
  type: o.type,
  hasComments: o.has_comments,
  enabled: true,
  accountId: null,
  offset: '',
})

/** Choose the chats (and channels, for comments) the campaign writes to, from the chats its accounts are in. */
export function TargetsStep({ form, set }: StepProps) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [folder, setFolder] = useState('')
  const [page, setPage] = useState(0)
  const [ticked, setTicked] = useState<Set<number>>(new Set())
  useEffect(() => {
    const id = setTimeout(() => {
      setQ(search.trim())
      setPage(0)
    }, 300)
    return () => clearTimeout(id)
  }, [search])
  // The list changes with its filters: a tick on a row that is gone would be confusing.
  useEffect(() => setTicked(new Set()), [q, folder, page, form.targetMode, form.accountIds])

  const folders = useFolders(form.accountIds)
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const filters = { account_id: form.accountIds, mode: form.targetMode, folder_id: folder ? Number(folder) : undefined, q: q || undefined }
  const options = useChatOptions({ ...filters, limit: PAGE, offset: page * PAGE })
  const all = useAllChatOptions()
  const chosen = new Set(form.targets.map((x) => x.chatId))
  const rows = options.data?.items ?? []
  const total = options.data?.total ?? 0
  const campaignAccounts = (accounts.data?.items ?? []).filter((a) => form.accountIds.includes(a.id))

  function addTargets(list: ChatOption[]) {
    const fresh = list.filter((o) => !chosen.has(o.chat_id)).map(toTarget)
    if (fresh.length) set({ targets: [...form.targets, ...fresh] })
    setTicked(new Set())
  }
  function patch(chatId: number, change: Partial<FormTarget>) {
    set({ targets: form.targets.map((x) => (x.chatId === chatId ? { ...x, ...change } : x)) })
  }

  if (form.accountIds.length === 0) return <p className="text-sm text-muted-foreground">{t('campaignForm.targetsNeedAccounts')}</p>

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-medium">{t('campaignForm.availableChats')}</h3>
        <div className="grid gap-2 sm:grid-cols-2">
          <Input type="search" aria-label={t('chats.search')} placeholder={t('chats.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
          <Select aria-label={t('chats.folder')} value={folder} onChange={(e) => { setFolder(e.target.value); setPage(0) }}>
            <option value="">{t('chats.anyFolder')}</option>
            {folders.data?.map((f) => (
              <option key={f.id} value={f.id}>
                {f.title} ({f.chats_count})
              </option>
            ))}
          </Select>
        </div>
        {options.error && <Alert>{errorMessage(t, options.error)}</Alert>}
        {options.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('campaignForm.noChats')}</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="button" size="sm" disabled={ticked.size === 0} onClick={() => addTargets(rows.filter((r) => ticked.has(r.chat_id)))}>
                <Plus />
                {t('campaignForm.addTicked', { count: ticked.size })}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={all.isPending}
                onClick={() => all.mutate(filters, { onSuccess: addTargets })}
              >
                {all.isPending && <Loader2 className="animate-spin" />}
                {t('campaignForm.addAll', { count: total })}
              </Button>
            </div>
            {all.error && <Alert>{errorMessage(t, all.error)}</Alert>}
            <ul className="max-h-96 divide-y overflow-y-auto rounded-md border">
              {rows.map((o) => (
                <li key={o.chat_id} className="flex items-center gap-2 p-2 text-sm">
                  <Checkbox
                    aria-label={o.title}
                    disabled={chosen.has(o.chat_id)}
                    checked={chosen.has(o.chat_id) || ticked.has(o.chat_id)}
                    onChange={() => {
                      const next = new Set(ticked)
                      if (!next.delete(o.chat_id)) next.add(o.chat_id)
                      setTicked(next)
                    }}
                  />
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">{o.title}</p>
                    <p className="truncate text-xs text-muted-foreground">
                      {[o.username && `@${o.username}`, o.members_count != null && t('chats.members', { count: o.members_count })].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  <Badge variant="muted">{t(`chatType.${o.type}`)}</Badge>
                  <span className="text-xs text-muted-foreground" title={t('campaignForm.accountsInChat')}>
                    {o.usable_accounts}/{form.accountIds.length}
                  </span>
                </li>
              ))}
            </ul>
            {total > PAGE && (
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>{t('accounts.range', { from: page * PAGE + 1, to: page * PAGE + rows.length, total })}</span>
                <div className="flex gap-2">
                  <Button type="button" variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                    {t('common.back')}
                  </Button>
                  <Button type="button" variant="outline" size="sm" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
                    {t('common.next')}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-medium">{t('campaignForm.chosenTargets', { count: form.targets.length })}</h3>
          {form.targets.length > 0 && (
            <Button type="button" variant="ghost" size="sm" onClick={() => set({ targets: [] })}>
              {t('campaignForm.removeAll')}
            </Button>
          )}
        </div>
        {form.targets.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('campaignForm.noTargetsYet')}</p>
        ) : (
          <ul className="max-h-[32rem] divide-y overflow-y-auto rounded-md border">
            {form.targets.map((x) => (
              <li key={x.chatId} className="flex flex-col gap-2 p-2 text-sm">
                <div className="flex items-center gap-2">
                  <Checkbox aria-label={`${t('campaignForm.enabled')}: ${x.title}`} checked={x.enabled} onChange={(e) => patch(x.chatId, { enabled: e.target.checked })} />
                  <span className={`min-w-0 flex-1 truncate font-medium ${x.enabled ? '' : 'text-muted-foreground line-through'}`}>{x.title}</span>
                  <Badge variant="muted">{t(`chatType.${x.type}`)}</Badge>
                  <Button type="button" variant="ghost" size="icon" aria-label={`${t('campaignForm.removeTarget')}: ${x.title}`} onClick={() => set({ targets: form.targets.filter((y) => y.chatId !== x.chatId) })}>
                    <Trash2 />
                  </Button>
                </div>
                {(form.senderMode === 'fixed' || x.type === 'channel') && (
                  <div className="flex flex-wrap gap-2 pl-6">
                    {form.senderMode === 'fixed' && (
                      <Select aria-label={`${t('campaignForm.sender')}: ${x.title}`} className="h-9 w-48" value={x.accountId ?? ''} onChange={(e) => patch(x.chatId, { accountId: e.target.value ? Number(e.target.value) : null })}>
                        <option value="">{t('campaignForm.pickSender')}</option>
                        {campaignAccounts.map((a) => (
                          <option key={a.id} value={a.id}>
                            {accountTitle(a)}
                          </option>
                        ))}
                      </Select>
                    )}
                    {x.type === 'channel' && (
                      <span className="flex items-center gap-1.5">
                        <Input
                          type="number"
                          min={1}
                          max={100}
                          className="h-9 w-44"
                          aria-label={`${t('campaignForm.commentOffset')}: ${x.title}`}
                          placeholder={t('campaignForm.offsetDefault', {
                            value: form.commentPostOffsetTo ? `${form.commentPostOffset}–${form.commentPostOffsetTo}` : form.commentPostOffset,
                          })}
                          value={x.offset}
                          onChange={(e) => patch(x.chatId, { offset: e.target.value })}
                        />
                        {x.offset !== '' && (
                          <>
                            <span className="text-xs text-muted-foreground">{t('campaignForm.to')}</span>
                            <Input
                              type="number"
                              min={1}
                              max={100}
                              className="h-9 w-20"
                              aria-label={`${t('campaignForm.commentTo')}: ${x.title}`}
                              placeholder="—"
                              value={x.offsetTo ?? ''}
                              onChange={(e) => patch(x.chatId, { offsetTo: e.target.value })}
                            />
                          </>
                        )}
                      </span>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}
