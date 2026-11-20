import { useQueryClient } from '@tanstack/react-query'
import { Loader2, ShieldCheck } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { JobProgress } from '@/components/JobProgress'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatRelative } from '@/lib/format'
import { useJobs } from '@/lib/jobs'

import { useClearPhotos, usePrivacy } from './queries'
import type { AccountDetail } from './state'

type Step = 'hide_phone' | 'block_calls' | 'check' | 'photos'
type Wanted = { hide_phone?: boolean; block_calls?: boolean }

/** Profile photos and privacy of one account: clear all photos, hide the phone number, forbid calls.
 *  A change shows at once as the user asked for it (with a spinner on that very row) and is confirmed, or taken back with
 *  the reason, when Telegram has answered: no waiting in the dark, no page to reload. */
export function PrivacyCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const privacy = usePrivacy()
  const photos = useClearPhotos()
  const [wanted, setWanted] = useState<Wanted>({})
  const [step, setStep] = useState<Step | null>(null)
  const [skipped, setSkipped] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  // A change asked for while another one is being applied waits here and goes right after it: both boxes can be
  // ticked one after the other without waiting (one change at a time keeps the account's requests in order).
  const [pending, setPendingState] = useState<Wanted>({})
  const pendingRef = useRef<Wanted>({})
  const setPending = (next: Wanted) => {
    pendingRef.current = next
    setPendingState(next)
  }
  // When it is over the data is read again first, and only then the row stops showing "what was asked for".
  const jobs = useJobs(() => {
    void client.invalidateQueries({ queryKey: ['accounts'] }).then(() => {
      const next = pendingRef.current
      if (Object.keys(next).length > 0) {
        setPending({})
        send(next, Object.keys(next)[0] as Step)
      } else {
        setWanted({})
      }
    })
  })
  const usable = account.status !== 'dead' && account.status !== 'disconnected'
  const working = privacy.isPending || photos.isPending || jobs.running

  function started(r: { jobs: { id: number; job_id: string }[]; skipped: { code: string }[] }, undo: () => void) {
    if (r.skipped.length > 0) {
      undo()
      setStep(null)
      setSkipped(r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })).join('; '))
    } else {
      jobs.start(r.jobs)
    }
  }

  function giveUp() {
    setWanted({})
    setPending({})
    setStep(null)
  }

  function send(body: Wanted, which: Step) {
    setSkipped(null)
    jobs.reset()
    setStep(which)
    privacy.mutate({ ids: [account.id], ...body }, { onSuccess: (r) => started(r, giveUp), onError: giveUp })
  }

  function change(body: Wanted, which: Step) {
    setWanted((w) => ({ ...w, ...body })) // shown at once, as asked
    if (working) setPending({ ...pendingRef.current, ...body })
    else send(body, which)
  }

  const rows = [
    { key: 'hide_phone' as const, value: account.phone_hidden },
    { key: 'block_calls' as const, value: account.calls_blocked },
  ]
  const label = t(`actions.running.${step === 'photos' ? 'photos' : 'privacy'}`)
  const done = step === 'photos' ? t('actions.finished.photos') : step === 'check' ? t('privacy.checked') : t('actions.finished.privacy')

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ShieldCheck className="size-5" aria-hidden />
          {t('account.privacy.title')}
        </CardTitle>
        <CardDescription>{t('account.privacy.hint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ul className="flex flex-col gap-3">
          {rows.map((row) => {
            const applying = (working && step === row.key) || row.key in pending
            const checked = wanted[row.key] ?? row.value === true
            return (
              <li key={row.key}>
                <label className="flex items-start gap-3 text-sm">
                  <Checkbox
                    className="mt-0.5"
                    disabled={!usable}
                    checked={checked}
                    aria-label={t(`account.privacy.${row.key}`)}
                    aria-busy={applying}
                    onChange={(e) => change({ [row.key]: e.target.checked }, row.key)}
                  />
                  <span className="flex-1">
                    <span className="font-medium">{t(`account.privacy.${row.key}`)}</span>
                    <span className="block text-xs text-muted-foreground">{t(`account.privacy.${row.key}Hint`)}</span>
                  </span>
                  {applying && <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden />}
                  {!applying && row.value === null && <Badge variant="muted">{t('account.privacy.unknown')}</Badge>}
                </label>
              </li>
            )
          })}
        </ul>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" disabled={!usable || working} onClick={() => change({}, 'check')}>
            {working && step === 'check' && <Loader2 className="animate-spin" />}
            {t('account.privacy.check')}
          </Button>
          {account.privacy_checked_at && (
            <span className="text-xs text-muted-foreground">{t('account.privacy.checkedAt', { when: formatRelative(account.privacy_checked_at) })}</span>
          )}
        </div>

        <div className="flex flex-col gap-2 border-t pt-4">
          <p className="text-sm font-medium">{t('account.privacy.photosTitle')}</p>
          <p className="text-xs text-muted-foreground">{t('account.privacy.photosHint')}</p>
          <div>
            <Button variant="outline" disabled={!usable || working} onClick={() => setConfirming(true)}>
              {working && step === 'photos' && <Loader2 className="animate-spin" />}
              {t('account.privacy.clearPhotos')}
            </Button>
          </div>
        </div>
        {!usable && <p className="text-xs text-muted-foreground">{t('account.privacy.notActive')}</p>}
        {step && (working || jobs.outcome) && (
          <JobProgress running={working} finished={jobs.finished} total={jobs.total} outcome={jobs.outcome} label={label} doneText={done} />
        )}
        {skipped && <Alert>{skipped}</Alert>}
        {(privacy.error || photos.error) && <Alert>{errorMessage(t, privacy.error ?? photos.error)}</Alert>}
      </CardContent>
      {confirming && (
        <Dialog open onOpenChange={(o) => !o && setConfirming(false)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t('account.privacy.clearTitle')}</DialogTitle>
              <DialogDescription>{t('account.privacy.clearText')}</DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button variant="outline" onClick={() => setConfirming(false)}>
                {t('common.cancel')}
              </Button>
              <Button
                variant="destructive"
                disabled={photos.isPending}
                onClick={() => {
                  setSkipped(null)
                  jobs.reset()
                  setStep('photos')
                  photos.mutate([account.id], {
                    onSuccess: (r) => {
                      setConfirming(false)
                      started(r, () => undefined)
                    },
                    onError: () => setStep(null),
                  })
                }}
              >
                {photos.isPending && <Loader2 className="animate-spin" />}
                {t('account.privacy.clearConfirm')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </Card>
  )
}
