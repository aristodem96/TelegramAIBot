import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'

import {
  useAdminPlans,
  useServiceSettings,
  useSetAccountLimits,
  useSetAnnouncement,
  useSetMaintenance,
  useUpdatePlan,
  type AdminPlan,
  type LocalizedText,
} from './queries'

const LANGS = ['uk', 'en', 'ru'] as const
const LANG_NAMES = { uk: 'Українська', en: 'English', ru: 'Русский' } as const

function TextFields({ value, onChange, disabled }: { value: LocalizedText; onChange: (v: LocalizedText) => void; disabled: boolean }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-3">
      {LANGS.map((lang) => (
        <div key={lang} className="flex flex-col gap-1">
          <Label htmlFor={`text-${lang}-${disabled}`}>{t('admin.settings.textFor', { lang: LANG_NAMES[lang] })}</Label>
          <Input id={`text-${lang}-${disabled}`} maxLength={1000} disabled={disabled} value={value[lang]} onChange={(e) => onChange({ ...value, [lang]: e.target.value })} />
        </div>
      ))}
      <p className="text-xs text-muted-foreground">{t('admin.settings.textHint')}</p>
    </div>
  )
}

function MaintenanceCard({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation()
  const settings = useServiceSettings().data
  const save = useSetMaintenance()
  const [enabled, setEnabled] = useState(false)
  const [text, setText] = useState<LocalizedText>({ uk: '', en: '', ru: '' })
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (settings) {
      setEnabled(settings.maintenance.enabled)
      setText(settings.maintenance.text ?? { uk: '', en: '', ru: '' })
    }
  }, [settings])
  const confirmOn = () => !enabled || settings?.maintenance.enabled || window.confirm(t('admin.settings.maintenanceConfirm'))
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{t('admin.settings.maintenanceTitle')}</CardTitle>
          {settings?.maintenance.enabled && <Badge variant="danger">{t('common.on')}</Badge>}
        </div>
        <CardDescription>{t('admin.settings.maintenanceHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
        {saved && <Alert variant="info">{t('admin.settings.saved')}</Alert>}
        <Label className="flex items-center gap-2 font-normal">
          <Checkbox checked={enabled} disabled={!canEdit} onChange={(e) => setEnabled(e.target.checked)} />
          {t('admin.settings.maintenanceOn')}
        </Label>
        <TextFields value={text} onChange={setText} disabled={!canEdit} />
        {canEdit && (
          <Button
            className="w-fit"
            disabled={save.isPending}
            onClick={() => confirmOn() && save.mutate({ enabled, text }, { onSuccess: () => setSaved(true) })}
          >
            {t('common.save')}
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

const LIMIT_GROUPS = [
  { key: 'sending', fields: ['tg_max_messages_per_hour', 'tg_max_messages_per_day', 'tg_max_comments_per_hour', 'tg_max_comments_per_day', 'tg_max_direct_per_hour', 'tg_max_direct_per_day'] },
  {
    key: 'interaction',
    fields: [
      'interaction_max_messages_per_hour',
      'interaction_max_messages_per_day',
      'interaction_max_new_dialogs_per_day',
      'interaction_max_active_dialogs',
      'interaction_max_messages_per_group_day',
    ],
  },
  { key: 'autoReply', fields: ['auto_reply_max_per_hour', 'auto_reply_max_per_day'] },
] as const

/** Per-account limits of sending (defaults; an account's own values win), interaction and auto-replies: empty = the server default. */
function LimitsCard({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation()
  const settings = useServiceSettings().data
  const save = useSetAccountLimits()
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (settings) {
      const own = new Set(settings.limits.overridden)
      setDraft(Object.fromEntries(Object.entries(settings.limits.values).map(([k, v]) => [k, own.has(k) ? String(v) : ''])))
    }
  }, [settings])
  if (!settings) return null
  const { defaults } = settings.limits
  const wrong = (field: string) => {
    const raw = (draft[field] ?? '').trim()
    const min = field === 'interaction_max_active_dialogs' ? 1 : 0
    return raw !== '' && !(/^\d+$/.test(raw) && Number(raw) >= min && Number(raw) <= 100000)
  }
  const invalid = LIMIT_GROUPS.some((g) => g.fields.some(wrong))
  function submit() {
    const body = Object.fromEntries(
      LIMIT_GROUPS.flatMap((g) => g.fields).map((f) => [f, (draft[f] ?? '').trim() === '' ? null : Number(draft[f])]),
    )
    save.mutate(body, { onSuccess: () => setSaved(true) })
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.settings.limitsTitle')}</CardTitle>
        <CardDescription>{t('admin.settings.limitsHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
        {saved && <Alert variant="info">{t('admin.settings.saved')}</Alert>}
        {LIMIT_GROUPS.map((group) => (
          <fieldset key={group.key} className="flex flex-col gap-3">
            <legend className="mb-1 text-sm font-medium">{t(`admin.settings.limitGroups.${group.key}`)}</legend>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {group.fields.map((field) => (
                <div key={field} className="flex flex-col gap-1">
                  <Label htmlFor={`limit-${field}`}>{t(`admin.settings.limits.${field}`)}</Label>
                  <Input
                    id={`limit-${field}`}
                    inputMode="numeric"
                    disabled={!canEdit}
                    value={draft[field] ?? ''}
                    placeholder={t('admin.settings.limitDefault', { value: defaults[field] })}
                    aria-invalid={wrong(field) ? true : undefined}
                    onChange={(e) => (setDraft({ ...draft, [field]: e.target.value }), setSaved(false))}
                  />
                </div>
              ))}
            </div>
          </fieldset>
        ))}
        <p className="text-xs text-muted-foreground">{t('admin.settings.limitsNote')}</p>
        {canEdit && (
          <Button className="w-fit" disabled={save.isPending || invalid} onClick={submit}>
            {t('common.save')}
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

function AnnouncementCard({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation()
  const settings = useServiceSettings().data
  const save = useSetAnnouncement()
  const [enabled, setEnabled] = useState(false)
  const [level, setLevel] = useState<'info' | 'warning'>('info')
  const [text, setText] = useState<LocalizedText>({ uk: '', en: '', ru: '' })
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (settings) {
      setEnabled(settings.announcement.enabled)
      setLevel(settings.announcement.level ?? 'info')
      setText(settings.announcement.text ?? { uk: '', en: '', ru: '' })
    }
  }, [settings])
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.settings.announcementTitle')}</CardTitle>
        <CardDescription>{t('admin.settings.announcementHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
        {saved && <Alert variant="info">{t('admin.settings.saved')}</Alert>}
        <Label className="flex items-center gap-2 font-normal">
          <Checkbox checked={enabled} disabled={!canEdit} onChange={(e) => setEnabled(e.target.checked)} />
          {t('admin.settings.announcementOn')}
        </Label>
        <div className="flex flex-col gap-1">
          <Label htmlFor="ann-level">{t('admin.settings.level')}</Label>
          <Select id="ann-level" className="w-48" disabled={!canEdit} value={level} onChange={(e) => setLevel(e.target.value as 'info' | 'warning')}>
            <option value="info">{t('admin.settings.info')}</option>
            <option value="warning">{t('admin.settings.warning')}</option>
          </Select>
        </div>
        <TextFields value={text} onChange={setText} disabled={!canEdit} />
        {canEdit && (
          <Button className="w-fit" disabled={save.isPending} onClick={() => save.mutate({ enabled, level, text }, { onSuccess: () => setSaved(true) })}>
            {t('common.save')}
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

const LIMITS = [
  'max_accounts',
  'max_chats_per_account',
  'max_publications_per_day',
  'max_ai_generations',
  'max_active_campaigns',
  'max_searches_per_day',
  'max_direct_per_day',
  'max_search_results',
] as const
const LIMIT_LABEL = {
  max_accounts: 'accounts',
  max_chats_per_account: 'chats_per_account',
  max_publications_per_day: 'publications_per_day',
  max_ai_generations: 'ai_generations',
  max_active_campaigns: 'active_campaigns',
  max_searches_per_day: 'searches_per_day',
  max_direct_per_day: 'direct_per_day',
  max_search_results: 'search_results',
} as const

const TERM_DAYS = [7, 365] as const // the terms besides the base period (ADR-058)
type TermDraft = { usdt: string; uah: string; rub: string }
const str = (v: number | null | undefined) => (v == null ? '' : String(v))
const num = (v: string) => (v.trim() === '' ? null : Number(v))

type Draft = { terms: Record<number, TermDraft>; name: string; price: string; priceUah: string; priceRub: string; period: string; analytics: AdminPlan['analytics']; catalog: boolean; active: boolean } & Record<(typeof LIMITS)[number], string>

const draftOf = (p: AdminPlan): Draft => ({
  terms: Object.fromEntries(
    TERM_DAYS.map((d) => {
      const term = (p.terms ?? []).find((x) => x.days === d)
      return [d, { usdt: str(term?.price_usdt), uah: str(term?.price_uah), rub: str(term?.price_rub) }]
    }),
  ),
  name: p.name,
  price: String(p.price_usdt),
  priceUah: p.price_uah == null ? '' : String(p.price_uah),
  priceRub: p.price_rub == null ? '' : String(p.price_rub),
  period: String(p.period_days),
  analytics: p.analytics,
  catalog: p.catalog,
  active: p.is_active,
  max_accounts: p.max_accounts == null ? '' : String(p.max_accounts),
  max_chats_per_account: p.max_chats_per_account == null ? '' : String(p.max_chats_per_account),
  max_publications_per_day: p.max_publications_per_day == null ? '' : String(p.max_publications_per_day),
  max_ai_generations: p.max_ai_generations == null ? '' : String(p.max_ai_generations),
  max_active_campaigns: p.max_active_campaigns == null ? '' : String(p.max_active_campaigns),
  max_searches_per_day: p.max_searches_per_day == null ? '' : String(p.max_searches_per_day),
  max_direct_per_day: p.max_direct_per_day == null ? '' : String(p.max_direct_per_day),
  max_search_results: p.max_search_results == null ? '' : String(p.max_search_results),
})

function PlanCard({ plan, canEdit }: { plan: AdminPlan; canEdit: boolean }) {
  const { t } = useTranslation()
  const save = useUpdatePlan()
  const [draft, setDraft] = useState(() => draftOf(plan))
  const [saved, setSaved] = useState(false)
  useEffect(() => setDraft(draftOf(plan)), [plan])
  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }))

  function submit() {
    const body: Record<string, unknown> = {
      name: draft.name.trim(),
      price_usdt: Number(draft.price),
      price_uah: draft.priceUah.trim() === '' ? null : Number(draft.priceUah),
      price_rub: draft.priceRub.trim() === '' ? null : Number(draft.priceRub),
      period_days: Number(draft.period),
      analytics: draft.analytics,
      catalog: draft.catalog,
      is_active: draft.active,
    }
    for (const field of LIMITS) body[field] = draft[field].trim() === '' ? null : Math.max(0, Math.floor(Number(draft[field])))
    body.terms = TERM_DAYS.filter((d) => draft.terms[d].usdt.trim() !== '').map((d) => ({
      days: d,
      price_usdt: Number(draft.terms[d].usdt),
      price_uah: num(draft.terms[d].uah),
      price_rub: num(draft.terms[d].rub),
    }))
    save.mutate({ code: plan.code, body }, { onSuccess: () => setSaved(true) })
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{plan.code}</CardTitle>
          {!plan.is_active && <Badge variant="muted">{t('admin.settings.hidden')}</Badge>}
          <span className="text-sm text-muted-foreground">{t('admin.settings.usersOn', { count: plan.users })}</span>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
        {saved && <Alert variant="info">{t('admin.settings.planSaved')}</Alert>}
        <div className="grid gap-3 sm:grid-cols-4">
          <div className="flex flex-col gap-1">
            <Label htmlFor={`name-${plan.code}`}>{t('admin.settings.name')}</Label>
            <Input id={`name-${plan.code}`} disabled={!canEdit} value={draft.name} onChange={(e) => set({ name: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={`price-${plan.code}`}>{t('admin.settings.price')}</Label>
            <Input id={`price-${plan.code}`} type="number" min={0.01} step="0.01" disabled={!canEdit} value={draft.price} onChange={(e) => set({ price: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={`period-${plan.code}`}>{t('admin.settings.period')}</Label>
            <Input id={`period-${plan.code}`} type="number" min={1} disabled={!canEdit} value={draft.period} onChange={(e) => set({ period: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={`analytics-${plan.code}`}>{t('admin.settings.analytics')}</Label>
            <Select id={`analytics-${plan.code}`} disabled={!canEdit} value={draft.analytics} onChange={(e) => set({ analytics: e.target.value as Draft['analytics'] })}>
              {(['basic', 'full', 'full_export'] as const).map((a) => (
                <option key={a} value={a}>
                  {t(`billing.analyticsLevel.${a}`)}
                </option>
              ))}
            </Select>
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {(['priceUah', 'priceRub'] as const).map((field) => (
            <div key={field} className="flex flex-col gap-1">
              <Label htmlFor={`${field}-${plan.code}`}>{t(`admin.settings.${field}`)}</Label>
              <Input
                id={`${field}-${plan.code}`}
                type="number"
                min={1}
                step="1"
                disabled={!canEdit}
                placeholder={t('admin.settings.cardOff')}
                value={draft[field]}
                onChange={(e) => set({ [field]: e.target.value })}
              />
            </div>
          ))}
          <p className="text-xs text-muted-foreground sm:col-span-2">{t('admin.settings.cardHint')}</p>
        </div>
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium">{t('admin.settings.termsTitle')}</p>
          {TERM_DAYS.map((d) => (
            <div key={d} className="grid items-end gap-3 sm:grid-cols-4">
              <p className="text-sm sm:pb-2">{t(`billing.termFor.${d}`)}</p>
              {(['usdt', 'uah', 'rub'] as const).map((cur) => (
                <div key={cur} className="flex flex-col gap-1">
                  <Label htmlFor={`term-${d}-${cur}-${plan.code}`}>{t(`admin.settings.termPrice.${cur}`)}</Label>
                  <Input
                    id={`term-${d}-${cur}-${plan.code}`}
                    type="number"
                    min={cur === 'usdt' ? 0.01 : 1}
                    step={cur === 'usdt' ? '0.01' : '1'}
                    disabled={!canEdit}
                    placeholder={t('admin.settings.cardOff')}
                    value={draft.terms[d][cur]}
                    onChange={(e) => set({ terms: { ...draft.terms, [d]: { ...draft.terms[d], [cur]: e.target.value } } })}
                  />
                </div>
              ))}
            </div>
          ))}
          <p className="text-xs text-muted-foreground">{t('admin.settings.termsHint')}</p>
        </div>
        <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {LIMITS.map((field) => (
            <div key={field} className="flex flex-col gap-1">
              <Label htmlFor={`${field}-${plan.code}`}>{t(`billing.limit.${LIMIT_LABEL[field]}`)}</Label>
              <Input
                id={`${field}-${plan.code}`}
                type="number"
                min={0}
                disabled={!canEdit}
                placeholder={t('billing.unlimited')}
                value={draft[field]}
                onChange={(e) => set({ [field]: e.target.value })}
              />
            </div>
          ))}
        </div>
        <Label className="flex items-center gap-2 font-normal">
          <Checkbox checked={draft.catalog} disabled={!canEdit} onChange={(e) => set({ catalog: e.target.checked })} />
          {t('admin.settings.catalog')}
        </Label>
        <Label className="flex items-center gap-2 font-normal">
          <Checkbox checked={draft.active} disabled={!canEdit} onChange={(e) => set({ active: e.target.checked })} />
          {t('admin.settings.active')}
        </Label>
        {canEdit && (
          <Button className="w-fit" disabled={save.isPending} onClick={submit}>
            {t('common.save')}
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

/** Service settings: maintenance mode, the announcement and the plans. Everyone in the admin area reads them, only the owner changes. */
export function SettingsPage() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const canEdit = user?.role === 'owner'
  const settings = useServiceSettings()
  const plans = useAdminPlans()
  return (
    <div className="flex flex-col gap-4">
      {!canEdit && <Alert variant="info">{t('admin.settings.ownerOnly')}</Alert>}
      {settings.error && <Alert>{errorMessage(t, settings.error)}</Alert>}
      {settings.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : (
        <>
          <MaintenanceCard canEdit={canEdit} />
          <AnnouncementCard canEdit={canEdit} />
          <LimitsCard canEdit={canEdit} />
        </>
      )}
      <div>
        <h2 className="text-lg font-semibold">{t('admin.settings.plansTitle')}</h2>
        <p className="text-sm text-muted-foreground">{t('admin.settings.plansHint')}</p>
      </div>
      {plans.error && <Alert>{errorMessage(t, plans.error)}</Alert>}
      {(plans.data ?? []).map((p) => (
        <PlanCard key={p.code} plan={p} canEdit={canEdit} />
      ))}
    </div>
  )
}
