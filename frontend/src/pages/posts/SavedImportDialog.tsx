import { Download, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Select } from '@/components/ui/select'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { formatDateTime } from '@/lib/format'

import { useSavedImport, useSavedList, useStartSavedImport, useStartSavedList } from './queries'

/** Posts written in Telegram ("Saved Messages") keep their formatting, Premium emoji and media when imported. */
export function SavedImportDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [accountId, setAccountId] = useState('')
  const [listId, setListId] = useState<string | null>(null)
  const [importId, setImportId] = useState<string | null>(null)
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const usable = (accounts.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected')
  const startList = useStartSavedList()
  const list = useSavedList(listId)
  const startImport = useStartSavedImport()
  const imported = useSavedImport(importId)

  const loading = startList.isPending || list.data?.status === 'pending'
  const importing = startImport.isPending || imported.data?.status === 'pending'

  function load() {
    setImportId(null)
    startImport.reset()
    startList.mutate(Number(accountId), { onSuccess: (r) => setListId(r.id) })
  }

  function pick(messageId: number) {
    startImport.mutate(
      { account_id: Number(accountId), message_id: messageId },
      { onSuccess: (r) => setImportId(r.id) },
    )
  }

  const doneId = imported.data?.status === 'done' ? imported.data.post_id : null
  useEffect(() => {
    if (doneId) {
      onOpenChange(false)
      navigate(`/posts/${doneId}`)
    }
  }, [doneId, navigate, onOpenChange])

  const failure = list.data?.status === 'failed' ? list.data : imported.data?.status === 'failed' ? imported.data : null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('saved.title')}</DialogTitle>
          <DialogDescription>{t('saved.hint')}</DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Select aria-label={t('saved.account')} value={accountId} onChange={(e) => { setAccountId(e.target.value); setListId(null) }}>
            <option value="">{t('send.pickAccount')}</option>
            {usable.map((a) => (
              <option key={a.id} value={a.id}>
                {accountTitle(a)}
              </option>
            ))}
          </Select>
          <Button type="button" disabled={!accountId || loading} onClick={load}>
            {loading ? <Loader2 className="animate-spin" /> : <Download />}
            {t('saved.load')}
          </Button>
        </div>
        {(startList.error || startImport.error || list.error || imported.error) && (
          <Alert>{errorMessage(t, startList.error ?? startImport.error ?? list.error ?? imported.error)}</Alert>
        )}
        {failure && (
          <Alert>{t(`savedErrors.${failure.error_code}`, { defaultValue: failure.error_text ?? failure.error_code ?? '' })}</Alert>
        )}
        {list.data?.status === 'done' &&
          (list.data.items.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('saved.empty')}</p>
          ) : (
            <ul className="max-h-80 divide-y overflow-y-auto rounded-md border">
              {list.data.items.map((item) => (
                <li key={item.message_id}>
                  <button
                    type="button"
                    disabled={importing}
                    onClick={() => pick(item.message_id)}
                    className="flex w-full flex-col gap-0.5 p-3 text-left text-sm hover:bg-accent disabled:opacity-50"
                  >
                    <span className="line-clamp-2 font-medium">{item.preview || t('saved.noText')}</span>
                    <span className="text-xs text-muted-foreground">
                      {formatDateTime(item.date)}
                      {item.media.length > 0 && ` · ${item.media.map((m) => t(`media.kinds.${m}`, { defaultValue: m })).join(', ')}`}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ))}
        {importing && (
          <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            {t('saved.importing')}
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
