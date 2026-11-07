import { useTranslation } from 'react-i18next'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useEmoji } from '@/pages/posts/queries'

/** The Premium emoji the AI may use for this user: collected from their own posts (a custom emoji is an id nobody guesses). */
export function EmojiCard() {
  const { t } = useTranslation()
  const emoji = useEmoji()
  const list = emoji.data ?? []
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('ai.emoji.title')}</CardTitle>
        <CardDescription>{t('ai.emoji.description')}</CardDescription>
      </CardHeader>
      <CardContent>
        {list.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('ai.emoji.empty')}</p>
        ) : (
          <ul className="flex flex-wrap gap-1.5" aria-label={t('ai.emoji.title')}>
            {list.map((e) => (
              <li key={e.document_id} title={e.document_id} className="flex size-9 items-center justify-center rounded-md border text-lg">
                {e.char}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}
