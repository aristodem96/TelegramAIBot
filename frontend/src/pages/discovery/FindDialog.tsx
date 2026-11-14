import { Loader2 } from 'lucide-react'
import { useState } from 'react'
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
import { accountTitle, type Account } from '@/pages/accounts/state'

import { useCreateCollection } from './queries'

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

  function toggle(id: number) {
    setOrder((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]))
  }

  function confirm() {
    create.mutate(
      { search_id: searchId, candidate_ids: candidateIds, account_ids: order, title: title.trim() || null },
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
        {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button disabled={create.isPending || order.length === 0} onClick={confirm}>
            {create.isPending && <Loader2 className="animate-spin" />}
            {t('discovery.dialog.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
