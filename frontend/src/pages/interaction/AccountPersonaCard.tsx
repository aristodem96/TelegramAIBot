import { Loader2, Theater } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

import { PersonaDialog } from './PersonaDialog'
import { usePersona } from './queries'

/** The account's persona on its page: a short summary and the editor. */
export function AccountPersonaCard({ accountId }: { accountId: number }) {
  const { t, i18n } = useTranslation()
  const persona = usePersona(accountId)
  const [open, setOpen] = useState(false)
  const p = persona.data?.persona
  const names = new Intl.DisplayNames(i18n.language, { type: 'language' })
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div>
          <CardTitle>{t('interaction.persona.cardTitle')}</CardTitle>
          <CardDescription>{t('interaction.persona.cardHint')}</CardDescription>
        </div>
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          <Theater />
          {p ? t('interaction.persona.edit') : t('interaction.persona.create')}
        </Button>
      </CardHeader>
      <CardContent>
        {persona.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : p ? (
          <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
            <dt className="text-muted-foreground">{t('interaction.persona.language')}</dt>
            <dd>{names.of(String(p.language)) ?? String(p.language)}</dd>
            <dt className="text-muted-foreground">{t('interaction.persona.style')}</dt>
            <dd>{String(p.style ?? '—')}</dd>
            <dt className="text-muted-foreground">{t('interaction.persona.interests')}</dt>
            <dd>{Array.isArray(p.interests) && p.interests.length > 0 ? (p.interests as string[]).join(', ') : '—'}</dd>
          </dl>
        ) : (
          <p className="text-sm text-muted-foreground">{t('interaction.persona.none')}</p>
        )}
      </CardContent>
      {open && <PersonaDialog accountId={accountId} open onOpenChange={setOpen} />}
    </Card>
  )
}
