import { Loader2, Pause, Play, Square } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'

import { useControl, type CampaignStatus } from './queries'

/** Start / pause / stop for a campaign, with the sensible buttons for its status; stopping asks first. */
export function ControlButtons({ id, status, size = 'sm', onResult }: { id: number; status: CampaignStatus; size?: 'sm' | 'default'; onResult?: (message: string) => void }) {
  const { t } = useTranslation()
  const control = useControl()
  const [confirmStop, setConfirmStop] = useState(false)

  function run(action: 'start' | 'pause' | 'stop') {
    control.mutate(
      { id, action },
      {
        onSuccess: (r) => {
          setConfirmStop(false)
          onResult?.(r.skipped_sends > 0 ? t('campaignView.skippedSends', { count: r.skipped_sends }) : t(`campaignView.done.${action}`))
        },
        onError: () => setConfirmStop(false),
      },
    )
  }

  const busy = control.isPending
  return (
    <>
      {(status === 'draft' || status === 'paused' || status === 'finished') && (
        <Button type="button" size={size} disabled={busy} onClick={() => run('start')}>
          {busy ? <Loader2 className="animate-spin" /> : <Play />}
          {t(`campaignView.start.${status}`)}
        </Button>
      )}
      {status === 'active' && (
        <Button type="button" size={size} variant="secondary" disabled={busy} onClick={() => run('pause')}>
          <Pause />
          {t('campaignView.pause')}
        </Button>
      )}
      {(status === 'active' || status === 'paused') && (
        <Button type="button" size={size} variant="outline" disabled={busy} onClick={() => setConfirmStop(true)}>
          <Square />
          {t('campaignView.stop')}
        </Button>
      )}
      {control.error && !confirmStop && <ControlError error={control.error} />}
      {confirmStop && (
        <Dialog open onOpenChange={(o) => !o && setConfirmStop(false)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t('campaignView.stopTitle')}</DialogTitle>
              <DialogDescription>{t('campaignView.stopText')}</DialogDescription>
            </DialogHeader>
            {control.error && <ControlError error={control.error} />}
            <DialogFooter>
              <Button variant="outline" onClick={() => setConfirmStop(false)}>
                {t('common.cancel')}
              </Button>
              <Button variant="destructive" disabled={busy} onClick={() => run('stop')}>
                {busy && <Loader2 className="animate-spin" />}
                {t('campaignView.stop')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

function ControlError({ error }: { error: unknown }) {
  const { t } = useTranslation()
  return <Alert className="basis-full">{errorMessage(t, error)}</Alert>
}
