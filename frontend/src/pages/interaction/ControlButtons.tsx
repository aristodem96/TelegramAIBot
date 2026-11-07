import { Loader2, Pause, Play, Square } from 'lucide-react'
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

import { useGroupAction, type GroupStatus } from './queries'

/** Start / pause / stop. Stopping closes the open dialogs, so it asks first. */
export function ControlButtons({ id, status, started, size = 'sm' }: { id: number; status: GroupStatus; started: boolean; size?: 'sm' | 'default' }) {
  const { t } = useTranslation()
  const action = useGroupAction()
  const [confirmStop, setConfirmStop] = useState(false)
  const busy = action.isPending
  return (
    <div className="flex flex-wrap items-center gap-2">
      {status !== 'active' && (
        <Button size={size} disabled={busy} onClick={() => action.mutate({ id, action: 'start' })}>
          {busy ? <Loader2 className="animate-spin" /> : <Play />}
          {status === 'paused' && started ? t('interaction.resume') : t('interaction.start')}
        </Button>
      )}
      {status === 'active' && (
        <Button size={size} variant="outline" disabled={busy} onClick={() => action.mutate({ id, action: 'pause' })}>
          <Pause />
          {t('interaction.pause')}
        </Button>
      )}
      {status !== 'stopped' && (
        <Button size={size} variant="outline" disabled={busy} onClick={() => setConfirmStop(true)}>
          <Square />
          {t('interaction.stop')}
        </Button>
      )}
      {action.error && <Alert className="w-full">{errorMessage(t, action.error)}</Alert>}
      <Dialog open={confirmStop} onOpenChange={setConfirmStop}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('interaction.stopTitle')}</DialogTitle>
            <DialogDescription>{t('interaction.stopText')}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmStop(false)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              disabled={busy}
              onClick={() => action.mutate({ id, action: 'stop' }, { onSuccess: () => setConfirmStop(false) })}
            >
              {t('interaction.stop')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
