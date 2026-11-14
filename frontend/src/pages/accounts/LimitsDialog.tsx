import { Loader2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { useSetLimits } from './queries'

const FIELDS = [
  'send_interval_seconds',
  'max_messages_per_hour',
  'max_messages_per_day',
  'max_comments_per_hour',
  'max_comments_per_day',
  'max_direct_per_hour',
  'max_direct_per_day',
] as const
type Field = (typeof FIELDS)[number]
type Values = Record<Field, string>

/** A field left empty is not changed; the "default" checkbox puts it back to the service default (null). */
type Props = {
  ids: number[]
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Values to start from (one account): empty for several. */
  initial?: Partial<Record<Field, number | null>>
}

export function LimitsDialog({ ids, open, onOpenChange, initial }: Props) {
  const { t } = useTranslation()
  const blank = () => Object.fromEntries(FIELDS.map((f) => [f, initial?.[f] != null ? String(initial[f]) : ''])) as Values
  const [values, setValues] = useState<Values>(blank)
  const [defaults, setDefaults] = useState<Record<Field, boolean>>(
    () => Object.fromEntries(FIELDS.map((f) => [f, false])) as Record<Field, boolean>,
  )
  const mutation = useSetLimits()

  function submit(e: FormEvent) {
    e.preventDefault()
    const body: Record<string, number | null | number[]> = { ids }
    for (const f of FIELDS) {
      if (defaults[f]) body[f] = null
      else if (values[f].trim() !== '') body[f] = Number(values[f])
    }
    mutation.mutate(body as never, { onSuccess: () => onOpenChange(false) })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('limits.title', { count: ids.length })}</DialogTitle>
          <DialogDescription>{t('limits.description')}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          {mutation.error && <Alert>{errorMessage(t, mutation.error)}</Alert>}
          {FIELDS.map((f) => (
            <div key={f} className="flex flex-col gap-1.5">
              <Label htmlFor={f}>{t(`limits.${f}`)}</Label>
              <div className="flex items-center gap-3">
                <Input
                  id={f}
                  inputMode="numeric"
                  disabled={defaults[f]}
                  value={defaults[f] ? '' : values[f]}
                  placeholder={defaults[f] ? t('limits.defaultValue') : t('limits.unchanged')}
                  onChange={(e) => setValues({ ...values, [f]: e.target.value.replace(/\D/g, '') })}
                />
                <label className="flex items-center gap-1.5 text-xs whitespace-nowrap">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    checked={defaults[f]}
                    onChange={(e) => setDefaults({ ...defaults, [f]: e.target.checked })}
                  />
                  {t('limits.useDefault')}
                </label>
              </div>
            </div>
          ))}
          <p className="text-xs text-muted-foreground">{t('limits.hint')}</p>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {mutation.isPending && <Loader2 className="animate-spin" />}
              {t('common.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
