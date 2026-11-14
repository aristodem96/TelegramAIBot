import { FolderOpen, Library, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatRelative } from '@/lib/format'

import { useAddToCatalog, useCollections, type Collection } from './queries'

const VARIANT = { joining: 'warning', building: 'warning', sharing: 'warning', done: 'success', failed: 'danger' } as const

function CollectionCard({ c, isStaff, onNotice }: { c: Collection; isStaff: boolean; onNotice: (text: string) => void }) {
  const { t } = useTranslation()
  const { fromCollection } = useAddToCatalog()
  const linked = c.folders.some((f) => f.link)
  const running = c.status === 'joining' || c.status === 'building' || c.status === 'sharing'
  return (
    <Card className="flex flex-col gap-2 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{c.topic}</span>
        <Badge variant={VARIANT[c.status]}>
          {running && <Loader2 className="size-3 animate-spin" />}
          {t(`discovery.collections.status.${c.status}`)}
        </Badge>
        <span className="text-xs text-muted-foreground">
          {t('discovery.collections.chats', { count: c.chats.length })} · {formatRelative(c.created_at)}
        </span>
      </div>
      {running && c.join && c.join.total > 0 && (
        <p className="text-sm text-muted-foreground">
          {t('discovery.collections.joinProgress', { done: c.join.done, total: c.join.total, failed: c.join.failed })}
        </p>
      )}
      {c.folders.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm">
          {c.folders.map((f) => (
            <li key={`${f.account_id}:${f.title}`} className="flex flex-wrap items-center gap-2">
              <FolderOpen className="size-4 text-muted-foreground" aria-hidden />
              {c.target_folder_id && <span className="text-xs text-muted-foreground">{t('discovery.collections.addedTo')}</span>}
              <span className="font-medium">{f.title}</span>
              <span className="text-xs text-muted-foreground">{t('discovery.collections.chats', { count: f.chats_count })}</span>
              {f.link && (
                <a href={f.link} target="_blank" rel="noreferrer" className="text-xs text-primary hover:underline">
                  {t('discovery.collections.link')}
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
      {isStaff && linked && (
        <div className="flex flex-col gap-2">
          <Button
            size="sm"
            variant="secondary"
            className="self-start"
            disabled={fromCollection.isPending}
            onClick={() =>
              fromCollection.mutate(
                { collection_id: c.id },
                { onSuccess: (r) => onNotice(t('discovery.catalog.foldersDone', { added: r.added.length, skipped: r.skipped.length })) },
              )
            }
          >
            <Library />
            {t('discovery.catalog.addFolders')}
          </Button>
          {fromCollection.error && <Alert>{errorMessage(t, fromCollection.error)}</Alert>}
        </div>
      )}
      {c.error_code && (
        <p className={`text-sm ${c.status === 'failed' ? 'text-destructive' : 'text-muted-foreground'}`}>
          {t(`discovery.collections.notes.${c.error_code}`, { defaultValue: c.error_text ?? c.error_code, count: Number(c.error_text) || 0 })}
        </p>
      )}
    </Card>
  )
}

/** What the user built from found groups: joining, the folders, their share links. */
export function Collections({ isStaff = false, onNotice = () => {} }: { isStaff?: boolean; onNotice?: (text: string) => void }) {
  const { t } = useTranslation()
  const list = useCollections()
  const items = list.data ?? []
  if (items.length === 0) return null
  return (
    <section className="flex flex-col gap-2" aria-label={t('discovery.collections.title')}>
      <h2 className="text-lg font-semibold">{t('discovery.collections.title')}</h2>
      {items.map((c) => (
        <CollectionCard key={c.id} c={c} isStaff={isStaff} onNotice={onNotice} />
      ))}
    </section>
  )
}
