import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'
import { Pager, useDebounced } from '@/pages/analytics/common'

import { actorLabel, AUDIT_PAGE, useAudit, useAuditActions, useAuditActors, userLabel, type AuditEntry } from './queries'

/** A short text for the details of an entry: `key: value` pairs. */
function details(data: AuditEntry['data']): string {
  if (!data) return ''
  return Object.entries(data)
    .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
    .join(', ')
}

/** Local `YYYY-MM-DD` start of day as an ISO instant (the end of the range is the start of the next day). */
/** "campaign #12", or just the kind when the entry has no object id ("setting", "me"). */
function target(e: AuditEntry): string {
  if (!e.target_type) return '—'
  return e.target_id != null ? `${e.target_type} #${e.target_id}` : e.target_type
}

function dayStart(value: string, plusDays = 0): string | undefined {
  if (!value) return undefined
  const date = new Date(`${value}T00:00:00`)
  date.setDate(date.getDate() + plusDays)
  return date.toISOString()
}

export function AuditPage() {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  // The user filter lives in the address (`?actor=<id>`): the user card links here with it.
  const [params, setParams] = useSearchParams()
  const actorId = Number(params.get('actor')) || undefined
  const [action, setAction] = useState('')
  const [adminOnly, setAdminOnly] = useState(false)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(0)
  const q = useDebounced(text.trim())
  const audit = useAudit({ q, actorId, action, adminOnly, dateFrom: dayStart(from), dateTo: dayStart(to, 1) }, page)
  const actions = useAuditActions()
  const actors = useAuditActors()
  const known = actors.data ?? []
  // A user from a link may be missing from the list (e.g. one who has no entries yet): keep them selectable.
  const actorOptions = actorId && !known.some((a) => a.id === actorId) ? [{ id: actorId, email: null, username: null, entries: 0 }, ...known] : known
  const setActor = (value: string) => {
    setParams((p) => {
      if (value) p.set('actor', value)
      else p.delete('actor')
      return p
    })
    setPage(0)
  }
  const rows = audit.data?.items ?? []
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">{t('admin.audit.hint')}</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-q">{t('admin.audit.search')}</Label>
          <Input id="audit-q" value={text} placeholder={t('admin.audit.searchHint')} onChange={(e) => reset(setText)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-user">{t('admin.audit.user')}</Label>
          <Select id="audit-user" value={actorId ? String(actorId) : ''} onChange={(e) => setActor(e.target.value)}>
            <option value="">{t('admin.audit.allUsers')}</option>
            {actorOptions.map((a) => (
              <option key={a.id} value={a.id}>
                {userLabel(a)}
                {a.entries ? ` (${a.entries})` : ''}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-action">{t('admin.audit.action')}</Label>
          <Select id="audit-action" value={action} onChange={(e) => reset(setAction)(e.target.value)}>
            <option value="">{t('admin.audit.allActions')}</option>
            {(actions.data ?? []).map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-from">{t('admin.audit.from')}</Label>
          <Input id="audit-from" type="date" value={from} onChange={(e) => reset(setFrom)(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="audit-to">{t('admin.audit.to')}</Label>
          <Input id="audit-to" type="date" value={to} onChange={(e) => reset(setTo)(e.target.value)} />
        </div>
      </div>
      <Label className="flex w-fit items-center gap-2 font-normal">
        <Checkbox checked={adminOnly} onChange={(e) => reset(setAdminOnly)(e.target.checked)} />
        {t('admin.audit.adminOnly')}
      </Label>

      {audit.error && <Alert>{errorMessage(t, audit.error)}</Alert>}
      {audit.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.audit.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.audit.time')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.audit.who')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.audit.what')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.audit.target')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.audit.details')}</th>
                <th className="px-3 py-2 font-medium">IP</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((e) => (
                <tr key={e.id} className="align-top">
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{formatDateTime(e.created_at)}</td>
                  <td className="max-w-52 px-3 py-2">
                    {e.actor_id ? (
                      <Link
                        to={`/admin/users/${e.actor_id}`}
                        title={actorLabel(e, t('admin.audit.system'))}
                        className="block truncate text-primary hover:underline"
                      >
                        {actorLabel(e, t('admin.audit.system'))}
                      </Link>
                    ) : (
                      t('admin.audit.system')
                    )}
                  </td>
                  <td className="px-3 py-2 font-mono text-xs [overflow-wrap:anywhere]">{e.action}</td>
                  <td className="px-3 py-2 whitespace-nowrap">{target(e)}</td>
                  <td className="max-w-md px-3 py-2 text-muted-foreground">
                    <span className="line-clamp-2 [overflow-wrap:anywhere]" title={details(e.data) || undefined}>
                      {details(e.data) || '—'}
                    </span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{e.ip ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager page={page} pageSize={AUDIT_PAGE} total={audit.data?.total ?? 0} shown={rows.length} onPage={setPage} />
    </div>
  )
}
