import { Check, Loader2, Save } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { IssueList } from '@/pages/posts/IssueList'
import { Preview } from '@/pages/posts/Preview'

import { useSaveVariant, type Variant } from './queries'
import { hasPremiumEmoji } from './state'

type Props = {
  variant: Variant
  title: string
  /** Media of the post being edited: a saved edit keeps them. */
  mediaIds?: number[]
  /** Extra buttons, e.g. "use in the editor". */
  actions?: ReactNode
}

/** One AI variant: how it will look, whether it fits, and a button to keep it as a post. */
export function VariantCard({ variant, title, mediaIds = [], actions }: Props) {
  const { t } = useTranslation()
  const save = useSaveVariant()
  const [savedId, setSavedId] = useState<number | null>(null)

  return (
    <Card className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={variant.ok ? 'success' : 'danger'}>{variant.ok ? t('ai.variantOk') : t('ai.variantBad')}</Badge>
        <span className="text-xs text-muted-foreground">{t('editor.length', { count: variant.length })}</span>
        {hasPremiumEmoji(variant) && <Badge variant="warning">Premium</Badge>}
      </div>
      <Preview report={variant} media={[]} />
      {variant.format_errors.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-destructive">
          {variant.format_errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
      <IssueList issues={variant.issues} />
      {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          disabled={!variant.ok || save.isPending || savedId !== null}
          onClick={() =>
            save.mutate(
              { html: variant.html, title, mediaIds, premium: hasPremiumEmoji(variant) },
              { onSuccess: (p) => setSavedId(p.id) },
            )
          }
        >
          {save.isPending ? <Loader2 className="animate-spin" /> : savedId ? <Check /> : <Save />}
          {savedId ? t('ai.saved') : t('ai.saveAsPost')}
        </Button>
        {actions}
        {savedId !== null && (
          <Link to={`/posts/${savedId}`} className="text-sm text-primary hover:underline">
            {t('ai.openPost', { id: savedId })}
          </Link>
        )}
      </div>
    </Card>
  )
}
