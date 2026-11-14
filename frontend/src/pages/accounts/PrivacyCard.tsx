import { useQueryClient } from '@tanstack/react-query'
import { Loader2, ShieldCheck } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatRelative } from '@/lib/format'

import { useClearPhotos, usePrivacy } from './queries'
import type { AccountDetail } from './state'

const WATCH_MS = 60_000 // the worker needs seconds: the card looks again for a minute after a request

/** Profile photos and privacy of one account: clear all photos, hide the phone number, forbid calls. */
export function PrivacyCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const privacy = usePrivacy()
  const photos = useClearPhotos()
  const [confirming, setConfirming] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [watchUntil, setWatchUntil] = useState(0)
  const usable = account.status !== 'dead' && account.status !== 'disconnected'

  useEffect(() => {
    if (watchUntil <= Date.now()) return
    const id = setInterval(() => {
      void client.invalidateQueries({ queryKey: ['accounts'] })
      if (Date.now() > watchUntil) clearInterval(id)
    }, 3000)
    return () => clearInterval(id)
  }, [watchUntil, client])

  function change(body: { hide_phone?: boolean; block_calls?: boolean }, message: string) {
    setNotice(null)
    privacy.mutate(
      { ids: [account.id], ...body },
      {
        onSuccess: (r) => {
          setNotice(r.skipped.length ? r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })).join('; ') : message)
          setWatchUntil(Date.now() + WATCH_MS)
        },
      },
    )
  }

  const rows = [
    { key: 'hide_phone', value: account.phone_hidden, field: 'hide_phone' as const },
    { key: 'block_calls', value: account.calls_blocked, field: 'block_calls' as const },
  ]
  const busy = privacy.isPending || photos.isPending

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
          {rows.map((row) => (
            <li key={row.key}>
              <label className="flex items-start gap-3 text-sm">
                <Checkbox
                  className="mt-0.5"
                  disabled={!usable || busy}
                  checked={row.value === true}
                  aria-label={t(`account.privacy.${row.key}`)}
                  onChange={(e) =>
                    change({ [row.field]: e.target.checked }, t(e.target.checked ? `account.privacy.started.${row.key}` : 'account.privacy.started.undo'))
                  }
                />
                <span className="flex-1">
                  <span className="font-medium">{t(`account.privacy.${row.key}`)}</span>
                  <span className="block text-xs text-muted-foreground">{t(`account.privacy.${row.key}Hint`)}</span>
                </span>
                {row.value === null && <Badge variant="muted">{t('account.privacy.unknown')}</Badge>}
              </label>
            </li>
          ))}
        </ul>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" disabled={!usable || busy} onClick={() => change({}, t('account.privacy.started.check'))}>
            {privacy.isPending && <Loader2 className="animate-spin" />}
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
            <Button variant="outline" disabled={!usable || busy} onClick={() => setConfirming(true)}>
              {t('account.privacy.clearPhotos')}
            </Button>
          </div>
        </div>
        {!usable && <p className="text-xs text-muted-foreground">{t('account.privacy.notActive')}</p>}
        {notice && (
          <p role="status" className="text-sm text-primary">
            {notice}
          </p>
        )}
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
                onClick={() =>
                  photos.mutate([account.id], {
                    onSuccess: (r) => {
                      setConfirming(false)
                      setNotice(r.skipped.length ? r.skipped.map((s) => t(`errors.${s.code}`, { defaultValue: s.code })).join('; ') : t('account.privacy.started.photos'))
                    },
                  })
                }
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
