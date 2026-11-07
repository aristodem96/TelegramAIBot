import { Loader2 } from 'lucide-react'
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

import { useRetry, type RetryResult } from './queries'

type Props = {
  ids: number[]
  open: boolean
  onOpenChange: (open: boolean) => void
  onDone: (result: RetryResult) => void
}

/** A retry sends a real message again, so it is confirmed first. */
export function RetryDialog({ ids, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const retry = useRetry()

  function confirm() {
    retry.mutate(ids, {
      onSuccess: (result) => {
        onOpenChange(false)
        onDone(result)
      },
    })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('history.retryTitle')}</DialogTitle>
          <DialogDescription>{t('history.retryText', { count: ids.length })}</DialogDescription>
        </DialogHeader>
        {retry.error && <Alert>{errorMessage(t, retry.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button disabled={retry.isPending} onClick={confirm}>
            {retry.isPending && <Loader2 className="animate-spin" />}
            {t('history.retryConfirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
