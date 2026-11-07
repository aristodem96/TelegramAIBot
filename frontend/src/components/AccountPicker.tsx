import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

const LIMIT = 200 // the API page maximum; the search narrows a bigger list

type Props = {
  value: ReadonlySet<number>
  onChange: (value: Set<number>) => void
  /** Accounts that cannot be chosen here (already in the group …). */
  exclude?: ReadonlySet<number>
  className?: string
}

/** A searchable checklist of the user's working accounts (dead and disconnected sessions are hidden) with "all" / "none". */
export function AccountPicker({ value, onChange, exclude, className }: Props) {
  const { t } = useTranslation()
  const [q, setQ] = useState('')
  const accounts = useAccounts({ q: q.trim() || undefined, limit: LIMIT, offset: 0 }, false)
  const usable = (accounts.data?.items ?? []).filter(
    (a) => a.status !== 'dead' && a.status !== 'disconnected' && !exclude?.has(a.id),
  )

  function toggle(id: number) {
    const next = new Set(value)
    if (!next.delete(id)) next.add(id)
    onChange(next)
  }

  return (
    <fieldset className={`flex flex-col gap-2 ${className ?? ''}`}>
      <legend className="mb-1 flex w-full flex-wrap items-center justify-between gap-2 text-sm font-medium">
        <span>{t('accountPicker.accounts', { count: value.size })}</span>
        <span className="flex gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={() => onChange(new Set([...value, ...usable.map((a) => a.id)]))}>
            {t('accountPicker.all')}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => onChange(new Set())}>
            {t('accountPicker.none')}
          </Button>
        </span>
      </legend>
      <Input type="search" aria-label={t('accountPicker.search')} placeholder={t('accountPicker.search')} value={q} onChange={(e) => setQ(e.target.value)} />
      {accounts.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : usable.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('accountPicker.noAccounts')}</p>
      ) : (
        <ul className="grid max-h-56 gap-1 overflow-y-auto rounded-md border p-2 sm:grid-cols-2">
          {usable.map((a) => (
            <li key={a.id}>
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={value.has(a.id)} onChange={() => toggle(a.id)} />
                <span className="truncate">{accountTitle(a)}</span>
                {a.username && a.first_name && <span className="truncate text-xs text-muted-foreground">@{a.username}</span>}
                {a.is_premium && <Badge variant="default">Premium</Badge>}
                {a.status === 'paused' && <Badge variant="warning">{t('status.paused')}</Badge>}
              </label>
            </li>
          ))}
        </ul>
      )}
      {(accounts.data?.total ?? 0) > LIMIT && <p className="text-xs text-muted-foreground">{t('accountPicker.truncated', { count: LIMIT })}</p>}
    </fieldset>
  )
}
