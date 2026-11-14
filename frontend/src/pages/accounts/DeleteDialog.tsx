import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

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

import { useAction } from './queries'

/** Removing accounts from the service; optionally ending their Telegram sessions too (a few at a time). */
type Props = { ids: number[]; open: boolean; onOpenChange: (open: boolean) => void; onDone?: () => void }

const LOG_OUT_MAX = 10

export function DeleteDialog({ ids, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const [logOut, setLogOut] = useState(false)
  const action = useAction()
  const canLogOut = ids.length <= LOG_OUT_MAX
  const skipped = action.data?.skipped ?? []

  function confirm() {
    action.mutate(
      { action: 'delete', ids, log_out: logOut && canLogOut, replace: false },
      {
        onSuccess: (result) => {
          if (result.skipped.length === 0) {
            onOpenChange(false)
            onDone?.()
          }
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('delete.title', { count: ids.length })}</DialogTitle>
          <DialogDescription>{t('delete.description')}</DialogDescription>
        </DialogHeader>
        <label className={`flex items-start gap-2 text-sm ${canLogOut ? '' : 'opacity-50'}`}>
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-primary"
            disabled={!canLogOut}
            checked={logOut && canLogOut}
            onChange={(e) => setLogOut(e.target.checked)}
          />
          <span>
            {t('delete.logOut')}
            <span className="block text-xs text-muted-foreground">
              {canLogOut ? t('delete.logOutHint') : t('delete.logOutLimit', { max: LOG_OUT_MAX })}
            </span>
          </span>
        </label>
        {action.error && <Alert>{errorMessage(t, action.error)}</Alert>}
        {skipped.length > 0 && (
          <Alert>{skipped.map((s) => `#${s.id}: ${t(`errors.${s.code}`, { defaultValue: s.code })}`).join('; ')}</Alert>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={action.isPending} onClick={confirm}>
            {action.isPending && <Loader2 className="animate-spin" />}
            {t('delete.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
