import { Crown, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { countryFlag, countryName } from '@/lib/country'
import { formatRelative } from '@/lib/format'
import { CountryMark } from '@/pages/accounts/CountryMark'
import { Pager, useDebounced } from '@/pages/analytics/common'

import { MODERATION_PAGE, useAdminAccountCountries, useAdminAccounts } from './queries'

export const STATUS_BADGE = { active: 'success', paused: 'warning', dead: 'danger', disconnected: 'muted' } as const

/** Every Telegram account of the service (docs/modules/admin.md, section 3). */
export function AccountsPage() {
  const { t, i18n } = useTranslation()
  const [text, setText] = useState('')
  const [owner, setOwner] = useState('')
  const [status, setStatus] = useState('')
  const [premium, setPremium] = useState('')
  const [spam, setSpam] = useState('')
  const [country, setCountry] = useState('')
  const [page, setPage] = useState(0)
  const countries = useAdminAccountCountries().data ?? []
  const accounts = useAdminAccounts(
    { q: useDebounced(text.trim()), owner: useDebounced(owner.trim()), status, premium, spam, country },
    page,
  )
  const rows = accounts.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-q">{t('admin.accounts.search')}</Label>
          <Input id="a-q" value={text} placeholder={t('admin.accounts.searchHint')} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-owner">{t('admin.moderation.owner')}</Label>
          <Input id="a-owner" value={owner} placeholder={t('admin.moderation.ownerHint')} onChange={(e) => reset(setOwner)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-status">{t('admin.users.status')}</Label>
          <Select id="a-status" value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['active', 'paused', 'dead', 'disconnected'].map((s) => (
              <option key={s} value={s}>
                {t(`status.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-premium">Premium</Label>
          <Select id="a-premium" value={premium} onChange={(e) => reset(setPremium)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            <option value="yes">{t('admin.moderation.yes')}</option>
            <option value="no">{t('admin.moderation.no')}</option>
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-spam">{t('admin.accounts.spam')}</Label>
          <Select id="a-spam" value={spam} onChange={(e) => reset(setSpam)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['free', 'limited', 'blocked', 'unknown'].map((s) => (
              <option key={s} value={s}>
                {t(`spam.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="a-country">{t('country.title')}</Label>
          <Select id="a-country" value={country} onChange={(e) => reset(setCountry)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {countries.map((c) => (
              <option key={c.code ?? 'none'} value={c.code ?? 'none'}>
                {c.code ? `${countryFlag(c.code)} ${countryName(c.code, i18n.language)}` : t('country.unknown')} ({c.accounts})
              </option>
            ))}
          </Select>
        </div>
      </div>

      {accounts.error && <Alert>{errorMessage(t, accounts.error)}</Alert>}
      {accounts.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.accounts.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.accounts.account')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.moderation.owner')}</th>
                <th className="px-3 py-2 font-medium">{t('country.title')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.users.status')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.accounts.groups')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.accounts.failed24')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.accounts.lastSend')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((a) => (
                <tr key={a.id} className="align-top">
                  <td className="px-3 py-2">
                    <Link to={`/admin/moderation/accounts/${a.id}`} className="inline-flex items-center gap-1 font-medium hover:underline">
                      {a.name}
                      {a.is_premium && <Crown className="size-3.5 text-amber-500" aria-label="Premium" />}
                    </Link>
                    <div className="text-xs text-muted-foreground">
                      #{a.id} · {[a.username && `@${a.username}`, a.phone].filter(Boolean).join(' · ') || a.tg_user_id}
                      {a.has_proxy && ` · ${t('admin.accounts.proxy')}`}
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <Link to={`/admin/users/${a.user_id}`} className="hover:underline">
                      {a.owner_email ?? `#${a.user_id}`}
                    </Link>
                  </td>
                  <td className="px-3 py-2">
                    <CountryMark place={a} />
                  </td>
                  <td className="px-3 py-2">
                    <Badge variant={STATUS_BADGE[a.status]}>{t(`status.${a.status}`)}</Badge>
                    {(a.spam_status === 'limited' || a.spam_status === 'blocked') && <Badge variant="warning" className="ml-1">{t(`spam.${a.spam_status}`)}</Badge>}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">{a.chats}</td>
                  <td className={`px-3 py-2 text-right tabular-nums ${a.failed_24h > 0 ? 'text-destructive' : ''}`}>{a.failed_24h}</td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{a.last_activity_at ? formatRelative(a.last_activity_at) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager page={page} pageSize={MODERATION_PAGE} total={accounts.data?.total ?? 0} shown={rows.length} onPage={setPage} />
    </div>
  )
}
