import { Loader2 } from 'lucide-react'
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

import { useChatAction } from './queries'

type Props = {
  items: components['schemas']['ChatRef'][]
  open: boolean
  onOpenChange: (open: boolean) => void
  onDone?: (result: components['schemas']['ChatActionResult']) => void
}

/** Leaving groups is not reversible from here (the account can join again only through a link): ask first. */
export function LeaveDialog({ items, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const action = useChatAction()

  function confirm() {
    action.mutate(
      { action: 'leave', items },
      {
        onSuccess: (result) => {
          onOpenChange(false)
          onDone?.(result)
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('chats.leaveTitle', { count: items.length })}</DialogTitle>
          <DialogDescription>{t('chats.leaveDescription')}</DialogDescription>
        </DialogHeader>
        {action.error && <Alert>{errorMessage(t, action.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={action.isPending} onClick={confirm}>
            {action.isPending && <Loader2 className="animate-spin" />}
            {t('chats.leaveConfirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
