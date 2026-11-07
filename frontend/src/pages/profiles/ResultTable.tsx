import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { MediaThumb } from '@/pages/posts/MediaThumb'
import { formatDateTime } from '@/lib/format'

import type { BatchItem } from './queries'
import { FIELDS, changedFields, itemStatusVariant, type Field } from './state'

function Change({ item, field }: { item: BatchItem; field: Field }) {
  const { t } = useTranslation()
  const next = item[field]
  const old = item[`old_${field}` as const]
  return (
    <p className="text-xs">
      <span className="text-muted-foreground">{t(`profiles.field.${field}`)}: </span>
      {item.status === 'done' && old !== null && old !== undefined && (
        <span className="text-muted-foreground line-through">{old || t('profiles.empty')} </span>
      )}
      <span className="font-medium">{next === '' ? t('profiles.cleared') : next}</span>
    </p>
  )
}

/** Applied (or applying) batch: what changed on each account, the previous values, the result and its problem. */
export function ResultTable({ items }: { items: BatchItem[] }) {
  const { t } = useTranslation()
  return (
    <ul className="divide-y rounded-lg border text-sm">
      {items.map((item) => {
        const fields = changedFields(item)
        return (
          <li key={item.id} className="flex flex-col gap-2 p-3 sm:flex-row sm:items-start sm:gap-4">
            <div className="min-w-0 sm:w-1/4">
              <p className="truncate font-medium">{item.account_name}</p>
              {item.account_username && <p className="truncate text-xs text-muted-foreground">@{item.account_username}</p>}
            </div>
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              {FIELDS.filter((f) => fields.includes(f)).map((f) => (
                <Change key={f} item={item} field={f} />
              ))}
              {item.avatar_media_id && (
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-muted-foreground">{t('profiles.field.avatar')}:</span>
                  <MediaThumb id={item.avatar_media_id} kind="photo" name={t('profiles.field.avatar')} className="size-10" />
                </div>
              )}
              {item.status === 'skipped' && fields.length === 0 && (
                <p className="text-xs text-muted-foreground">{t('profiles.nothingToChange')}</p>
              )}
            </div>
            <div className="flex flex-col items-start gap-1 sm:w-1/4">
              <Badge variant={itemStatusVariant[item.status]}>{t(`profiles.itemStatus.${item.status}`)}</Badge>
              {item.status === 'pending' && item.scheduled_at && (
                <span className="text-xs text-muted-foreground">{t('profiles.plannedAt', { time: formatDateTime(item.scheduled_at) })}</span>
              )}
              {item.applied_at && <span className="text-xs text-muted-foreground">{formatDateTime(item.applied_at)}</span>}
              {item.error_code && (
                <span className={`text-xs ${item.status === 'failed' ? 'text-destructive' : 'text-amber-700 dark:text-amber-300'}`}>
                  {t(`profileErrors.${item.error_code}`, { defaultValue: item.error_text ?? item.error_code })}
                </span>
              )}
            </div>
          </li>
        )
      })}
    </ul>
  )
}
