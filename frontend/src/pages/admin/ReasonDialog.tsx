import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** Asks an admin for the reason of an action: it goes to the audit log (and, for posts and accounts, to the owner). */
export function ReasonDialog({
  open,
  onOpenChange,
  title,
  hint,
  confirmLabel,
  onConfirm,
  busy,
  error,
  children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  hint?: string
  confirmLabel: string
  onConfirm: (reason: string) => void
  busy: boolean
  error: unknown
  children?: React.ReactNode // extra fields (e.g. the length of a pause)
}) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const ready = reason.trim().length >= 3
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {hint && <DialogDescription>{hint}</DialogDescription>}
        </DialogHeader>
        {children}
        <div className="flex flex-col gap-1">
          <Label htmlFor="reason-input">{t('admin.moderation.reason')}</Label>
          <Input id="reason-input" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
        </div>
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={busy || !ready} onClick={() => onConfirm(reason.trim())}>
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
