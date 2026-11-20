import { StickyNote } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

import { useUpdateConnection } from './queries'
import type { AccountDetail } from './state'

const NOTE_MAX = 500

/** The user's own note about the account (ADR-061): shown in the accounts list, found by the search. */
export function NoteCard({ account }: { account: AccountDetail }) {
  const { t } = useTranslation()
  const update = useUpdateConnection(account.id)
  const [text, setText] = useState(account.note ?? '')
  const [saved, setSaved] = useState(false)
  useEffect(() => setText(account.note ?? ''), [account.note])
  const changed = text.trim() !== (account.note ?? '')

  function submit(e: FormEvent) {
    e.preventDefault()
    setSaved(false)
    update.mutate({ note: text.trim() || null }, { onSuccess: () => setSaved(true) })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <StickyNote className="size-5" aria-hidden />
          {t('account.note.title')}
        </CardTitle>
        <CardDescription>{t('account.note.hint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex flex-col gap-2" onSubmit={submit}>
          <textarea
            rows={2}
            maxLength={NOTE_MAX}
            aria-label={t('account.note.title')}
            className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm"
            value={text}
            placeholder={t('account.note.placeholder')}
            onChange={(e) => {
              setText(e.target.value)
              setSaved(false)
            }}
          />
          <div className="flex items-center gap-3">
            <Button type="submit" size="sm" disabled={!changed || update.isPending}>
              {t('account.note.save')}
            </Button>
            <span className="text-xs text-muted-foreground">
              {text.length}/{NOTE_MAX}
            </span>
            {saved && !changed && (
              <span role="status" className="text-xs text-primary">
                {t('account.note.saved')}
              </span>
            )}
          </div>
          {update.error && <Alert>{errorMessage(t, update.error)}</Alert>}
        </form>
      </CardContent>
    </Card>
  )
}
