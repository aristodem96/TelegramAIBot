import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import type { components } from '@/api/schema'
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

import { useLeaveFolders, type Folder } from './queries'

type Props = {
  folders: Folder[]
  open: boolean
  onOpenChange: (open: boolean) => void
  onDone?: (result: components['schemas']['FolderLeaveResult']) => void
}

/** ADR-041: leave the folder together with its groups (default) or remove only the folder. Not reversible from here. */
export function LeaveFolderDialog({ folders, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const leave = useLeaveFolders()
  const [withGroups, setWithGroups] = useState(true)
  const groups = folders.reduce((sum, f) => sum + f.members_count, 0)

  function confirm() {
    leave.mutate(
      { folder_ids: folders.map((f) => f.id), leave_chats: withGroups },
      {
        onSuccess: (result) => {
          onOpenChange(false)
          onDone?.(result)
        },
      },
    )
  }

  const option = (value: boolean, label: string, hint: string) => (
    <label className="flex items-start gap-3 rounded-md border p-3 text-sm has-[:checked]:border-primary">
      <input
        type="radio"
        name="leave-folder-mode"
        className="mt-0.5 size-4 accent-primary"
        checked={withGroups === value}
        onChange={() => setWithGroups(value)}
      />
      <span>
        <span className="font-medium">{label}</span>
        <span className="block text-xs text-muted-foreground">{hint}</span>
      </span>
    </label>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('chats.folderTab.title', { count: folders.length })}</DialogTitle>
          <DialogDescription>{t('chats.folderTab.description')}</DialogDescription>
        </DialogHeader>
        <ul className="text-sm">
          {folders.slice(0, 5).map((f) => (
            <li key={f.id} className="truncate">
              {f.emoticon ? `${f.emoticon} ` : ''}
              {f.title} · {f.account_name}
            </li>
          ))}
          {folders.length > 5 && <li className="text-muted-foreground">+{folders.length - 5}</li>}
        </ul>
        <div className="flex flex-col gap-2">
          {option(true, t('chats.folderTab.optAll'), t('chats.folderTab.optAllHint', { count: groups }))}
          {option(false, t('chats.folderTab.optFolder'), t('chats.folderTab.optFolderHint'))}
        </div>
        {leave.error && <Alert>{errorMessage(t, leave.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={leave.isPending} onClick={confirm}>
            {leave.isPending && <Loader2 className="animate-spin" />}
            {t('chats.folderTab.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
