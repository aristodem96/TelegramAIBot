import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatRelative } from '@/lib/format'
import { Pager, useDebounced } from '@/pages/analytics/common'

import { USERS_PAGE, useAdminUsers } from './queries'

const STATE_BADGE = { trial: 'default', active: 'success', grace: 'warning', expired: 'muted' } as const

export function UsersPage() {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [role, setRole] = useState('')
  const [params] = useSearchParams()
  const [status, setStatus] = useState(params.get('status') ?? '')
  const [plan, setPlan] = useState('')
  const [planState, setPlanState] = useState('')
  const [active, setActive] = useState('')
  const [page, setPage] = useState(0)
  const q = useDebounced(text.trim())
  const users = useAdminUsers({ q, role, status, plan, planState, activeDays: active ? Number(active) : undefined }, page)
  const rows = users.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
          <Label htmlFor="u-q">{t('admin.users.search')}</Label>
          <Input id="u-q" value={text} placeholder={t('admin.users.searchHint')} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="u-role">{t('admin.users.role')}</Label>
          <Select id="u-role" value={role} onChange={(e) => reset(setRole)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['user', 'admin', 'owner'].map((r) => (
              <option key={r} value={r}>
                {t(`admin.roles.${r}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="u-status">{t('admin.users.status')}</Label>
          <Select id="u-status" value={status} onChange={(e) => reset(setStatus)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            <option value="active">{t('admin.status.active')}</option>
            <option value="blocked">{t('admin.status.blocked')}</option>
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="u-plan">{t('admin.users.plan')}</Label>
          <Select id="u-plan" value={plan} onChange={(e) => reset(setPlan)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['start', 'pro', 'business'].map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="u-state">{t('admin.users.subscription')}</Label>
          <Select id="u-state" value={planState} onChange={(e) => reset(setPlanState)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            {['trial', 'active', 'grace', 'expired'].map((s) => (
              <option key={s} value={s}>
                {t(`billing.state.${s}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="u-active">{t('admin.users.activity')}</Label>
          <Select id="u-active" value={active} onChange={(e) => reset(setActive)(e.target.value)}>
            <option value="">{t('admin.users.any')}</option>
            <option value="1">{t('admin.users.active1')}</option>
            <option value="7">{t('admin.users.active7')}</option>
            <option value="30">{t('admin.users.active30')}</option>
          </Select>
        </div>
      </div>

      {users.error && <Alert>{errorMessage(t, users.error)}</Alert>}
      {users.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.users.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.users.user')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.users.plan')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.users.accounts')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.users.campaigns')}</th>
                <th className="px-3 py-2 text-right font-medium">{t('admin.users.sends7')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.users.lastLogin')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((u) => (
                <tr key={u.id} className="align-top">
                  <td className="px-3 py-2">
                    <Link to={`/admin/users/${u.id}`} className="font-medium hover:underline">
                      {u.email ?? u.username ?? `#${u.id}`}
                    </Link>
                    <div className="mt-0.5 flex flex-wrap gap-1">
                      <span className="text-xs text-muted-foreground">#{u.id}</span>
                      {u.role !== 'user' && <Badge variant="default">{t(`admin.roles.${u.role}`)}</Badge>}
                      {u.status === 'blocked' && <Badge variant="danger">{t('admin.status.blocked')}</Badge>}
                      {u.restricted && <Badge variant="warning">{t('admin.users.restricted')}</Badge>}
                      {u.has_note && <Badge variant="muted">{t('admin.users.note')}</Badge>}
                    </div>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    {u.plan_code ?? '—'} <Badge variant={STATE_BADGE[u.plan_state]}>{t(`billing.state.${u.plan_state}`)}</Badge>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">{u.accounts}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{u.active_campaigns}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                    {u.sent_7d}
                    {u.failed_7d > 0 && <span className="text-destructive"> / {u.failed_7d}</span>}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{u.last_login_at ? formatRelative(u.last_login_at) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager page={page} pageSize={USERS_PAGE} total={users.data?.total ?? 0} shown={rows.length} onPage={setPage} />
    </div>
  )
}
