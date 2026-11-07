import { Loader2, Wand2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'

import { useEditWithAi, type EditAction } from './queries'
import { ACTIONS, titleFrom } from './state'
import { VariantCard } from './VariantCard'

type Props = {
  /** The text in the editor right now (may be unsaved): this is what the AI edits. */
  html: string
  hasMedia: boolean
  mediaIds: number[]
  title: string
  /** Put a version into the editor instead of saving it as a new post. */
  onUse: (html: string) => void
}

/** Rewrite / shorten / expand / translate the post in the editor; versions can replace the text or become new posts. */
export function AiEditPanel({ html, hasMedia, mediaIds, title, onUse }: Props) {
  const { t } = useTranslation()
  const [action, setAction] = useState<EditAction>('rewrite')
  const [language, setLanguage] = useState('')
  const [instruction, setInstruction] = useState('')
  const [variants, setVariants] = useState('1')
  const edit = useEditWithAi()
  const ready = html.trim() !== '' && (action !== 'translate' || language.trim() !== '')

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('ai.edit.title')}</CardTitle>
        <CardDescription>{t('ai.edit.hint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid gap-2 sm:grid-cols-2">
          <Select aria-label={t('ai.edit.action')} value={action} onChange={(e) => setAction(e.target.value as EditAction)}>
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {t(`ai.edit.actions.${a}`)}
              </option>
            ))}
          </Select>
          {action === 'translate' ? (
            <Input aria-label={t('ai.edit.language')} placeholder={t('ai.edit.languagePlaceholder')} value={language} onChange={(e) => setLanguage(e.target.value)} />
          ) : (
            <Select aria-label={t('ai.variants')} value={variants} onChange={(e) => setVariants(e.target.value)}>
              {[1, 2, 3].map((n) => (
                <option key={n} value={n}>
                  {t('ai.edit.versions', { count: n })}
                </option>
              ))}
            </Select>
          )}
        </div>
        <Input aria-label={t('ai.edit.instruction')} placeholder={t('ai.edit.instructionPlaceholder')} maxLength={1000} value={instruction} onChange={(e) => setInstruction(e.target.value)} />
        <div className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            variant="outline"
            disabled={!ready || edit.isPending}
            onClick={() =>
              edit.mutate({
                html,
                with_media: hasMedia,
                action,
                language: action === 'translate' ? language.trim() : null,
                instruction: instruction.trim() || null,
                variants: action === 'translate' ? 1 : Number(variants),
              })
            }
          >
            {edit.isPending ? <Loader2 className="animate-spin" /> : <Wand2 />}
            {t('ai.edit.run')}
          </Button>
          {edit.isPending && <span className="text-xs text-muted-foreground">{t('ai.wait')}</span>}
        </div>
        {edit.error && <Alert>{errorMessage(t, edit.error)}</Alert>}
        {edit.data && (
          <div className="flex flex-col gap-3">
            {edit.data.variants.length === 0 && <Alert>{t('ai.noVariants')}</Alert>}
            {edit.data.variants.map((v, i) => (
              <VariantCard
                key={`${edit.submittedAt}-${i}`}
                variant={v}
                title={titleFrom(title || v.text, `AI ${t(`ai.edit.actions.${action}`).toLowerCase()}`)}
                mediaIds={mediaIds}
                actions={
                  <Button type="button" variant="secondary" size="sm" disabled={!v.ok} onClick={() => onUse(v.html)}>
                    {t('ai.edit.use')}
                  </Button>
                }
              />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
