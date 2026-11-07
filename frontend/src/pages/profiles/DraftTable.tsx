import { ImagePlus, Loader2, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { MediaPicker } from '@/pages/posts/MediaPicker'
import { MediaThumb } from '@/pages/posts/MediaThumb'

import type { BatchItem, ItemUpdate } from './queries'
import { FIELDS, type Field } from './state'

const GRID = 'lg:grid lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.6fr)_minmax(0,1fr)_5rem] lg:items-start lg:gap-3'

/** One editable cell: saved when the focus leaves it and the text changed. Empty = keep the current value. */
function Cell({ item, field, onSave }: { item: BatchItem; field: Field; onSave: (body: ItemUpdate) => void }) {
  const { t } = useTranslation()
  const stored = item[field] ?? ''
  const [value, setValue] = useState(stored)
  const [seen, setSeen] = useState(stored)
  if (stored !== seen) {
    // The server's value changed (AI refill, saved edit): follow it unless the user is typing something else.
    setSeen(stored)
    setValue(stored)
  }
  const problem = item.problems.find((p) => p.field === field)
  const limit = field === 'bio' ? item.bio_limit : undefined
  return (
    <div className="flex flex-col gap-1">
      <span className="text-xs text-muted-foreground lg:hidden">{t(`profiles.field.${field}`)}</span>
      <Input
        aria-label={`${t(`profiles.field.${field}`)} — ${item.account_name}`}
        value={value}
        aria-invalid={problem ? true : undefined}
        placeholder={t('profiles.keep')}
        onChange={(e) => setValue(e.target.value)}
        onBlur={() => {
          if (value !== stored) onSave({ [field]: value === '' ? null : value })
        }}
      />
      {limit !== undefined && value.length > 0 && (
        <span className={`text-xs ${value.length > limit ? 'text-destructive' : 'text-muted-foreground'}`}>
          {value.length}/{limit}
        </span>
      )}
      {problem && <span className="text-xs text-destructive">{t(`profiles.problem.${problem.code}`, { limit: problem.limit })}</span>}
    </div>
  )
}

type Props = {
  items: BatchItem[]
  onSave: (itemId: number, body: ItemUpdate) => void
  saving: boolean
}

/** The preview: a row per account with editable new values; the account's current name is shown for comparison. */
export function DraftTable({ items, onSave, saving }: Props) {
  const { t } = useTranslation()
  const [avatarFor, setAvatarFor] = useState<BatchItem | null>(null)
  return (
    <div className="flex flex-col gap-2">
      <div className={`hidden px-3 text-xs font-medium text-muted-foreground ${GRID}`}>
        <span>{t('profiles.account')}</span>
        {FIELDS.map((f) => (
          <span key={f}>{t(`profiles.field.${f}`)}</span>
        ))}
        <span>{t('profiles.field.avatar')}</span>
      </div>
      <ul className="flex flex-col gap-2">
        {items.map((item) => {
          const accountProblem = item.problems.find((p) => p.field === 'account')
          return (
            <li key={item.id} className={`flex flex-col gap-3 rounded-lg border p-3 ${GRID}`}>
              <div className="min-w-0 text-sm">
                <p className="truncate font-medium">{item.account_name}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {item.account_username ? `@${item.account_username}` : t('profiles.noUsername')}
                </p>
                <div className="mt-1 flex flex-wrap gap-1">
                  {item.is_premium && <Badge variant="default">Premium</Badge>}
                  {accountProblem && <Badge variant="danger">{t('profiles.problem.NOT_ACTIVE')}</Badge>}
                </div>
              </div>
              {FIELDS.map((f) => (
                <Cell key={f} item={item} field={f} onSave={(body) => onSave(item.id, body)} />
              ))}
              <div className="flex items-center gap-2">
                {item.avatar_media_id ? (
                  <>
                    <MediaThumb id={item.avatar_media_id} kind="photo" name={t('profiles.field.avatar')} className="size-12" />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      onClick={() => onSave(item.id, { avatar_media_id: null })}
                    >
                      <X />
                      <span className="sr-only">{t('profiles.removeAvatar', { name: item.account_name })}</span>
                    </Button>
                  </>
                ) : (
                  <Button type="button" variant="outline" size="icon" className="size-12" onClick={() => setAvatarFor(item)}>
                    <ImagePlus />
                    <span className="sr-only">{t('profiles.setAvatar', { name: item.account_name })}</span>
                  </Button>
                )}
              </div>
            </li>
          )
        })}
      </ul>
      {saving && <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />}
      <MediaPicker
        open={avatarFor !== null}
        onOpenChange={(open) => !open && setAvatarFor(null)}
        taken={[]}
        room={1}
        kinds={['photo']}
        onPick={(picked) => {
          if (avatarFor && picked[0]) onSave(avatarFor.id, { avatar_media_id: picked[0].id })
        }}
      />
    </div>
  )
}
