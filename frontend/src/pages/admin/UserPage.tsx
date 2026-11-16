import { ArrowLeft, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime, formatNumber } from '@/lib/format'

import {
  actorLabel,
  LIMIT_KINDS,
  RESTRICTIONS,
  useAdminUser,
  useUserActions,
  type AdminUser,
  type LimitKind,
  type Restriction,
  type UserRole,
} from './queries'

const STATE_BADGE = { trial: 'default', active: 'success', grace: 'warning', expired: 'danger' } as const

/** Asks for a reason before blocking: the reason is shown to the user and written to the audit log. */
function BlockDialog({ open, onOpenChange, onConfirm, busy, error }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onConfirm: (reason: string) => void
  busy: boolean
  error: unknown
}) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('admin.user.blockTitle')}</DialogTitle>
          <DialogDescription>{t('admin.user.blockHint')}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1">
          <Label htmlFor="block-reason">{t('admin.user.reason')}</Label>
          <Input id="block-reason" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
        </div>
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={busy || !reason.trim()} onClick={() => onConfirm(reason)}>
            {t('admin.user.block')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ActionsCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  const { user: me } = useAuth()
  const actions = useUserActions(card.id)
  const [blocking, setBlocking] = useState(false)
  const [role, setRole] = useState<UserRole>(card.role)
  const [notice, setNotice] = useState<string | null>(null)
  const isOwner = me?.role === 'owner'
  const self = me?.id === card.id
  const locked = (card.role !== 'user' && !isOwner) || self // the server refuses these as well
  const error = [actions.unblock, actions.role, actions.stopCampaigns, actions.resetPassword, actions.logout].find((m) => m.error)?.error
  useEffect(() => setRole(card.role), [card.role])

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.actions')}</CardTitle>
        {locked && <CardDescription>{t(self ? 'admin.user.selfHint' : 'admin.user.lockedHint')}</CardDescription>}
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {error != null && <Alert>{errorMessage(t, error)}</Alert>}
        {notice && <Alert variant="info">{notice}</Alert>}
        {actions.resetPassword.data && (
          <Alert variant="info">
            <p>{t('admin.user.passwordIs')}</p>
            <p className="mt-1 font-mono text-base select-all">{actions.resetPassword.data.temporary_password}</p>
            <p className="mt-1 text-xs">{t('admin.user.passwordHint')}</p>
          </Alert>
        )}
        <div className="flex flex-wrap gap-2">
          {card.status === 'blocked' ? (
            <Button variant="outline" disabled={locked || actions.unblock.isPending} onClick={() => actions.unblock.mutate()}>
              {t('admin.user.unblock')}
            </Button>
          ) : (
            <Button variant="destructive" disabled={locked} onClick={() => setBlocking(true)}>
              {t('admin.user.block')}
            </Button>
          )}
          <Button
            variant="outline"
            disabled={locked || actions.stopCampaigns.isPending}
            onClick={() => {
              if (window.confirm(t('admin.user.stopConfirm'))) actions.stopCampaigns.mutate(undefined, { onSuccess: (r) => setNotice(t('admin.user.stopped', { count: r.stopped })) })
            }}
          >
            {t('admin.user.stopCampaigns')}
          </Button>
          <Button
            variant="outline"
            disabled={locked || actions.logout.isPending}
            onClick={() => actions.logout.mutate(undefined, { onSuccess: () => setNotice(t('admin.user.loggedOut')) })}
          >
            {t('admin.user.endSessions')}
          </Button>
          <Button
            variant="outline"
            disabled={locked || actions.resetPassword.isPending}
            onClick={() => {
              if (window.confirm(t('admin.user.resetConfirm'))) actions.resetPassword.mutate()
            }}
          >
            {t('admin.user.resetPassword')}
          </Button>
        </div>
        {isOwner && !self && (
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="user-role">{t('admin.users.role')}</Label>
              <Select id="user-role" className="w-40" value={role} onChange={(e) => setRole(e.target.value as UserRole)}>
                {['user', 'admin', 'owner'].map((r) => (
                  <option key={r} value={r}>
                    {t(`admin.roles.${r}`)}
                  </option>
                ))}
              </Select>
            </div>
            <Button variant="outline" disabled={role === card.role || actions.role.isPending} onClick={() => actions.role.mutate(role)}>
              {t('common.save')}
            </Button>
          </div>
        )}
      </CardContent>
      <BlockDialog
        open={blocking}
        onOpenChange={setBlocking}
        busy={actions.block.isPending}
        error={actions.block.error}
        onConfirm={(reason) => actions.block.mutate(reason, { onSuccess: () => setBlocking(false) })}
      />
    </Card>
  )
}

function SubscriptionCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  const actions = useUserActions(card.id)
  const [plan, setPlan] = useState('pro')
  const [days, setDays] = useState('30')
  const sub = card.subscription
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{t('billing.currentPlan', { plan: sub.plan.name })}</CardTitle>
          <Badge variant={STATE_BADGE[sub.state]}>{t(`billing.state.${sub.state}`)}</Badge>
        </div>
        <CardDescription>{sub.active_until ? t('admin.user.until', { date: formatDateTime(sub.active_until) }) : t('billing.until.none')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {actions.grant.error && <Alert>{errorMessage(t, actions.grant.error)}</Alert>}
        <p className="text-sm text-muted-foreground">{t('admin.user.grantHint')}</p>
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex flex-col gap-1">
            <Label htmlFor="grant-plan">{t('admin.users.plan')}</Label>
            <Select id="grant-plan" className="w-40" value={plan} onChange={(e) => setPlan(e.target.value)}>
              {['start', 'pro', 'business'].map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor="grant-days">{t('admin.user.days')}</Label>
            <Input id="grant-days" className="w-24" type="number" min={1} max={3650} value={days} onChange={(e) => setDays(e.target.value)} />
          </div>
          <Button disabled={actions.grant.isPending || !(Number(days) >= 1)} onClick={() => actions.grant.mutate({ plan_code: plan, days: Number(days) })}>
            {t('admin.user.grant')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** Own limits: empty = the plan's value, a number, or "unlimited"; plus forbidden features. */
function LimitsCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  const actions = useUserActions(card.id)
  type Draft = { value: string; unlimited: boolean }
  const fromCard = (): Record<LimitKind, Draft> =>
    Object.fromEntries(
      LIMIT_KINDS.map((k) => {
        const own = card.limit_overrides[k]
        return [k, k in card.limit_overrides ? { value: own == null ? '' : String(own), unlimited: own == null } : { value: '', unlimited: false }]
      }),
    ) as Record<LimitKind, Draft>
  const [draft, setDraft] = useState(fromCard)
  const [banned, setBanned] = useState<Set<Restriction>>(new Set(card.restrictions))
  useEffect(() => {
    setDraft(fromCard())
    setBanned(new Set(card.restrictions))
  }, [card.limit_overrides, card.restrictions]) // eslint-disable-line react-hooks/exhaustive-deps

  function save() {
    const limit_overrides: Partial<Record<LimitKind, number | null>> = {}
    for (const k of LIMIT_KINDS) {
      const d = draft[k]
      if (d.unlimited) limit_overrides[k] = null
      else if (d.value.trim() !== '') limit_overrides[k] = Math.max(0, Math.floor(Number(d.value)))
    }
    actions.restrictions.mutate({ limit_overrides, restrictions: [...banned] })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.limitsTitle')}</CardTitle>
        <CardDescription>{t('admin.user.limitsHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {actions.restrictions.error && <Alert>{errorMessage(t, actions.restrictions.error)}</Alert>}
        <ul className="flex flex-col gap-3">
          {card.subscription.limits.map((l) => {
            const d = draft[l.kind]
            return (
              <li key={l.kind} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <span className="min-w-48 flex-1">{t(`billing.limit.${l.kind}`)}</span>
                <span className={`w-28 tabular-nums ${l.over ? 'text-destructive' : 'text-muted-foreground'}`}>
                  {formatNumber(l.used)} / {l.limit == null ? t('billing.unlimited') : formatNumber(l.limit)}
                </span>
                <Input
                  aria-label={t('admin.user.ownLimit', { limit: t(`billing.limit.${l.kind}`) })}
                  className="w-28"
                  type="number"
                  min={0}
                  placeholder={t('admin.user.planValue')}
                  disabled={d.unlimited}
                  value={d.value}
                  onChange={(e) => setDraft({ ...draft, [l.kind]: { value: e.target.value, unlimited: false } })}
                />
                <Label className="flex items-center gap-1.5 font-normal">
                  <Checkbox
                    checked={d.unlimited}
                    onChange={(e) => setDraft({ ...draft, [l.kind]: { value: '', unlimited: e.target.checked } })}
                    aria-label={t('admin.user.unlimitedFor', { limit: t(`billing.limit.${l.kind}`) })}
                  />
                  {t('billing.unlimited')}
                </Label>
              </li>
            )
          })}
        </ul>
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium">{t('admin.user.forbid')}</p>
          {RESTRICTIONS.map((r) => (
            <Label key={r} className="flex items-center gap-2 font-normal">
              <Checkbox
                checked={banned.has(r)}
                onChange={(e) => setBanned((prev) => (e.target.checked ? new Set(prev).add(r) : new Set([...prev].filter((x) => x !== r))))}
              />
              {t(`admin.restriction.${r}`)}
            </Label>
          ))}
        </div>
        <Button className="w-fit" disabled={actions.restrictions.isPending} onClick={save}>
          {t('common.save')}
        </Button>
      </CardContent>
    </Card>
  )
}

function NoteCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  const actions = useUserActions(card.id)
  const [note, setNote] = useState(card.admin_note ?? '')
  useEffect(() => setNote(card.admin_note ?? ''), [card.admin_note])
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.noteTitle')}</CardTitle>
        <CardDescription>{t('admin.user.noteHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {actions.note.error && <Alert>{errorMessage(t, actions.note.error)}</Alert>}
        <textarea
          aria-label={t('admin.user.noteTitle')}
          className="min-h-24 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          maxLength={4000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <Button className="w-fit" disabled={actions.note.isPending || note === (card.admin_note ?? '')} onClick={() => actions.note.mutate(note.trim() || null)}>
          {t('common.save')}
        </Button>
      </CardContent>
    </Card>
  )
}

function ActivityCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  const counts = card.counts
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.profile')}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
          {(
            [
              ['id', `#${card.id}`],
              ['telegram', card.tg_user_id ? String(card.tg_user_id) : '—'],
              ['timezone', card.timezone],
              ['registered', formatDateTime(card.created_at)],
              ['lastLogin', formatDateTime(card.last_login_at)],
              ['source', describeSource(t, card.signup_source, card.signup_link)],
              ['firstSource', describeSource(t, card.first_source, null)],
            ] as const
          ).map(([k, v]) => (
            <div key={k}>
              <dt className="text-xs text-muted-foreground">{t(`admin.user.${k}`)}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        <dl className="grid grid-cols-3 gap-2 text-sm sm:grid-cols-6">
          {(Object.keys(counts) as (keyof typeof counts)[]).map((k) => (
            <div key={k} className="rounded-md border p-2">
              <dt className="text-xs text-muted-foreground">{t(`admin.user.counts.${k}`)}</dt>
              <dd className="text-lg font-semibold tabular-nums">{formatNumber(counts[k])}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}

function PaymentsCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('billing.history.title')}</CardTitle>
      </CardHeader>
      <CardContent>
        {card.payments.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('billing.history.none')}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {card.payments.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <span className="w-40 text-muted-foreground">{formatDateTime(p.created_at)}</span>
                <span className="w-24">{p.plan_name}</span>
                <span className="w-28 tabular-nums">
                  {p.amount} {p.currency}
                </span>
                <Badge variant={p.status === 'paid' ? 'success' : p.status === 'expired' ? 'muted' : 'warning'}>{t(`billing.payStatus.${p.status}`)}</Badge>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

function AuditCard({ card }: { card: AdminUser }) {
  const { t } = useTranslation()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.user.recentAudit')}</CardTitle>
        <Link to={`/admin/audit?actor=${card.id}`} className="w-fit text-sm text-primary hover:underline">
          {t('admin.user.allAudit')} →
        </Link>
      </CardHeader>
      <CardContent>
        {card.audit.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('admin.audit.none')}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {card.audit.map((e) => (
              <li key={e.id} className="flex flex-wrap gap-x-3 gap-y-0.5 py-2">
                <span className="w-40 text-muted-foreground">{formatDateTime(e.created_at)}</span>
                <span className="font-mono text-xs">{e.action}</span>
                <span className="text-muted-foreground">{actorLabel(e, t('admin.audit.system'))}</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

export function UserPage() {
  const { t } = useTranslation()
  const id = Number(useParams().id)
  const user = useAdminUser(id)
  const card = user.data
  return (
    <div className="flex flex-col gap-4">
      <Link to="/admin/users" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> {t('admin.users.back')}
      </Link>
      {user.error && <Alert>{errorMessage(t, user.error)}</Alert>}
      {user.isPending && <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />}
      {card && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-semibold">{card.email ?? card.username ?? `#${card.id}`}</h2>
            <Badge variant="default">{t(`admin.roles.${card.role}`)}</Badge>
            {card.status === 'blocked' && <Badge variant="danger">{t('admin.status.blocked')}</Badge>}
          </div>
          {card.status === 'blocked' && (
            <Alert>{t('admin.user.blockedReason', { reason: card.blocked_reason ?? '—' })}</Alert>
          )}
          <ActivityCard card={card} />
          <ActionsCard card={card} />
          <SubscriptionCard card={card} />
          <LimitsCard card={card} />
          <NoteCard card={card} />
          <PaymentsCard card={card} />
          <AuditCard card={card} />
        </>
      )}
    </div>
  )
}

/** «Telegram channel X» / «utm: lolz · forum · review» / «Search: google.com» / «Direct» (ADR-054). */
function describeSource(t: TFunction, source: Record<string, unknown> | null | undefined, linkName: string | null | undefined): string {
  if (!source) return linkName ?? '—'
  const kind = String(source.kind ?? 'unknown')
  const parts = [source.source, source.medium, source.campaign].filter((v): v is string => typeof v === 'string' && !!v)
  const what = kind === 'link' ? (linkName ?? String(source.ref ?? '')) : parts.join(' · ')
  return [t(`admin.traffic.kind.${kind}`, { defaultValue: kind }), what].filter(Boolean).join(': ')
}

