import { Loader2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { utcToZoned, zonedToUtc } from '@/pages/campaigns/state'
import { usePosts } from '@/pages/posts/queries'

import {
  useOwnerTask,
  useOwnerTaskOptions,
  usePreviewExecutors,
  useSaveOwnerTask,
  type OwnerExecutors,
  type OwnerTask,
  type OwnerTaskBody,
} from './ownerTasks'

type Form = {
  title: string
  target_kind: OwnerTaskBody['target_kind']
  target: string
  auto_join: boolean
  mode: OwnerExecutors['mode']
  plan_codes: string[]
  premium: '' | 'yes' | 'no'
  countries: string[]
  user_ids: string
  account_ids: string
  content_kind: OwnerTaskBody['content_kind']
  post_id: string
  ai_task: string
  ai_tone: string
  ai_language: string
  ai_length: 'short' | 'medium' | 'long'
  schedule_kind: NonNullable<OwnerTaskBody['schedule_kind']>
  start_at: string // wall time in the owner's time zone
  daily_time: string
  interval_minutes: string
  window_from: string
  window_to: string
  ends_at: string
  delay_min: string
  delay_max: string
}

const EMPTY: Form = {
  title: '', target_kind: 'chat', target: '', auto_join: true, mode: 'all', plan_codes: [], premium: '', countries: [],
  user_ids: '', account_ids: '', content_kind: 'ai', post_id: '', ai_task: '', ai_tone: '', ai_language: '',
  ai_length: 'medium', schedule_kind: 'once', start_at: '', daily_time: '10:00', interval_minutes: '60', window_from: '',
  window_to: '', ends_at: '', delay_min: '30', delay_max: '90',
} // fmt: skip

const ids = (value: string): number[] =>
  value
    .split(/[\s,;]+/)
    .map((v) => Number(v))
    .filter((n) => Number.isInteger(n) && n > 0)

const num = (value: string): number | null => (value.trim() === '' ? null : Number(value))

function fromTask(task: OwnerTask, tz: string): Form {
  const ex = task.executors as Partial<OwnerExecutors>
  return {
    title: task.title, target_kind: task.target_kind, target: task.target, auto_join: task.auto_join,
    mode: ex.mode ?? 'all', plan_codes: ex.plan_codes ?? [], premium: ex.premium == null ? '' : ex.premium ? 'yes' : 'no',
    countries: ex.countries ?? [], user_ids: (ex.user_ids ?? []).join(', '), account_ids: (ex.account_ids ?? []).join(', '),
    content_kind: task.content_kind, post_id: task.post_id ? String(task.post_id) : '', ai_task: task.ai_task ?? '',
    ai_tone: task.ai_tone ?? '', ai_language: task.ai_language ?? '', ai_length: (task.ai_length as Form['ai_length']) ?? 'medium',
    schedule_kind: task.schedule_kind, start_at: utcToZoned(task.start_at, tz), daily_time: task.daily_time ?? '10:00',
    interval_minutes: String(task.interval_minutes ?? 60), window_from: task.window_from?.toString() ?? '',
    window_to: task.window_to?.toString() ?? '', ends_at: utcToZoned(task.ends_at, tz), delay_min: String(task.delay_min),
    delay_max: String(task.delay_max),
  } // fmt: skip
}

function executorsOf(f: Form): OwnerExecutors {
  return {
    mode: f.mode,
    plan_codes: f.mode === 'filter' ? f.plan_codes : [],
    premium: f.mode === 'filter' && f.premium ? f.premium === 'yes' : null,
    countries: f.mode === 'filter' ? f.countries : [],
    user_ids: f.mode === 'filter' ? ids(f.user_ids) : [],
    account_ids: f.mode === 'accounts' ? ids(f.account_ids) : [],
  }
}

function toBody(f: Form, tz: string): OwnerTaskBody {
  const repeat = f.schedule_kind !== 'once'
  return {
    title: f.title.trim(),
    target_kind: f.target_kind,
    target: f.target.trim(),
    auto_join: f.auto_join,
    executors: executorsOf(f),
    content_kind: f.content_kind,
    post_id: f.content_kind === 'post' ? num(f.post_id) : null,
    ai_task: f.content_kind === 'ai' ? f.ai_task : null,
    ai_tone: f.ai_tone.trim() || null,
    ai_language: f.ai_language.trim() || null,
    ai_length: f.ai_length,
    schedule_kind: f.schedule_kind,
    start_at: f.start_at ? zonedToUtc(f.start_at, tz) : null,
    daily_time: f.schedule_kind === 'daily' ? f.daily_time : null,
    interval_minutes: f.schedule_kind === 'interval' ? num(f.interval_minutes) : null,
    window_from: f.schedule_kind === 'interval' ? num(f.window_from) : null,
    window_to: f.schedule_kind === 'interval' ? num(f.window_to) : null,
    ends_at: repeat && f.ends_at ? zonedToUtc(f.ends_at, tz) : null,
    timezone: tz,
    delay_min: Number(f.delay_min) || 0,
    delay_max: Number(f.delay_max) || 0,
  }
}

function Toggle({ list, value, onChange, label }: { list: string[]; value: string; onChange: (next: string[]) => void; label: string }) {
  const on = list.includes(value)
  return (
    <label className="flex items-center gap-2 text-sm">
      <Checkbox checked={on} onChange={() => onChange(on ? list.filter((v) => v !== value) : [...list, value])} />
      {label}
    </label>
  )
}

function ExecutorsPreview({ executors }: { executors: OwnerExecutors }) {
  const { t } = useTranslation()
  const preview = usePreviewExecutors(executors)
  if (!preview.data) return null
  return (
    <p className="text-sm text-muted-foreground" role="status">
      {t('admin.tasks.form.preview', preview.data)}
    </p>
  )
}

export function OwnerTaskForm() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { id } = useParams()
  const taskId = id ? Number(id) : null
  const existing = useOwnerTask(taskId, false)
  const tz = useAuth().user?.timezone || 'UTC'
  const options = useOwnerTaskOptions()
  const posts = usePosts({ limit: 100, offset: 0 })
  const save = useSaveOwnerTask(taskId)
  const [f, setF] = useState<Form>(EMPTY)
  const [loaded, setLoaded] = useState(taskId === null)
  const set = <K extends keyof Form>(key: K, value: Form[K]) => setF((prev) => ({ ...prev, [key]: value }))
  const executors = useMemo(() => executorsOf(f), [f])

  useEffect(() => {
    if (taskId !== null && existing.data && !loaded) {
      setF(fromTask(existing.data, existing.data.timezone || tz))
      setLoaded(true)
    }
  }, [taskId, existing.data, loaded, tz])

  if (taskId !== null && !loaded) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />

  const targetHint = t(`admin.tasks.form.targetHint.${f.target_kind}`)
  return (
    <form
      className="flex max-w-3xl flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(toBody(f, tz), { onSuccess: (task) => navigate(`/admin/tasks/${task.id}`) })
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">{taskId === null ? t('admin.tasks.new') : t('admin.tasks.edit')}</h2>
        <Link className="text-sm text-muted-foreground hover:underline" to={taskId === null ? '/admin/tasks' : `/admin/tasks/${taskId}`}>
          {t('common.cancel')}
        </Link>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.tasks.form.targetTitle')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <Label htmlFor="ot-title">{t('admin.tasks.title')}</Label>
            <Input id="ot-title" required maxLength={255} value={f.title} onChange={(e) => set('title', e.target.value)} />
          </div>
          <div className="grid gap-3 sm:grid-cols-[14rem_1fr]">
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-kind">{t('admin.tasks.form.targetKind')}</Label>
              <Select id="ot-kind" value={f.target_kind} onChange={(e) => set('target_kind', e.target.value as Form['target_kind'])}>
                {(['chat', 'comments', 'user'] as const).map((k) => (
                  <option key={k} value={k}>
                    {t(`admin.tasks.targetKind.${k}`)}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-target">{t('admin.tasks.target')}</Label>
              <Input id="ot-target" required maxLength={255} placeholder={targetHint} value={f.target} onChange={(e) => set('target', e.target.value)} />
            </div>
          </div>
          {f.target_kind !== 'user' && (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={f.auto_join} onChange={(e) => set('auto_join', e.target.checked)} />
              {t('admin.tasks.form.autoJoin')}
            </label>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.tasks.form.executorsTitle')}</CardTitle>
          <CardDescription>{t('admin.tasks.form.executorsHint')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-wrap gap-4" role="radiogroup" aria-label={t('admin.tasks.form.executorsTitle')}>
            {(['all', 'filter', 'accounts'] as const).map((m) => (
              <label key={m} className="flex items-center gap-2 text-sm">
                <input type="radio" name="ot-mode" className="accent-primary" checked={f.mode === m} onChange={() => set('mode', m)} />
                {t(`admin.tasks.form.mode.${m}`)}
              </label>
            ))}
          </div>
          {f.mode === 'filter' && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="flex flex-col gap-1">
                <span className="text-sm font-medium">{t('admin.tasks.form.plans')}</span>
                {(options.data?.plans ?? []).map((p) => (
                  <Toggle key={p.code} list={f.plan_codes} value={p.code} label={p.name} onChange={(v) => set('plan_codes', v)} />
                ))}
              </div>
              <div className="flex flex-col gap-3">
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-premium">Premium</Label>
                  <Select id="ot-premium" value={f.premium} onChange={(e) => set('premium', e.target.value as Form['premium'])}>
                    <option value="">{t('admin.tasks.form.any')}</option>
                    <option value="yes">{t('admin.tasks.form.premiumYes')}</option>
                    <option value="no">{t('admin.tasks.form.premiumNo')}</option>
                  </Select>
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-users">{t('admin.tasks.form.userIds')}</Label>
                  <Input id="ot-users" placeholder="12, 15" value={f.user_ids} onChange={(e) => set('user_ids', e.target.value)} />
                </div>
              </div>
              <div className="flex flex-col gap-1 sm:col-span-2">
                <span className="text-sm font-medium">{t('admin.tasks.form.countries')}</span>
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {(options.data?.countries ?? []).map((c) => (
                    <Toggle key={c.code} list={f.countries} value={c.code} label={`${c.code} (${c.name})`} onChange={(v) => set('countries', v)} />
                  ))}
                </div>
              </div>
            </div>
          )}
          {f.mode === 'accounts' && (
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-accounts">{t('admin.tasks.form.accountIds')}</Label>
              <Input id="ot-accounts" placeholder="3, 8, 21" value={f.account_ids} onChange={(e) => set('account_ids', e.target.value)} />
            </div>
          )}
          <ExecutorsPreview executors={executors} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.tasks.form.contentTitle')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="flex flex-wrap gap-4" role="radiogroup" aria-label={t('admin.tasks.form.contentTitle')}>
            {(['ai', 'post'] as const).map((k) => (
              <label key={k} className="flex items-center gap-2 text-sm">
                <input type="radio" name="ot-content" className="accent-primary" checked={f.content_kind === k} onChange={() => set('content_kind', k)} />
                {t(`admin.tasks.form.content.${k}`)}
              </label>
            ))}
          </div>
          {f.content_kind === 'ai' ? (
            <>
              <div className="flex flex-col gap-1">
                <Label htmlFor="ot-ai-task">{t('admin.tasks.form.aiTask')}</Label>
                <textarea
                  id="ot-ai-task"
                  required
                  maxLength={4000}
                  className="min-h-24 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  placeholder={t('admin.tasks.form.aiTaskHint')}
                  value={f.ai_task}
                  onChange={(e) => set('ai_task', e.target.value)}
                />
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-tone">{t('admin.tasks.form.tone')}</Label>
                  <Input id="ot-tone" maxLength={64} placeholder={t('admin.tasks.form.toneHint')} value={f.ai_tone} onChange={(e) => set('ai_tone', e.target.value)} />
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-lang">{t('admin.tasks.form.language')}</Label>
                  <Input id="ot-lang" maxLength={64} placeholder={t('admin.tasks.form.languageHint')} value={f.ai_language} onChange={(e) => set('ai_language', e.target.value)} />
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-length">{t('admin.tasks.form.length')}</Label>
                  <Select id="ot-length" value={f.ai_length} onChange={(e) => set('ai_length', e.target.value as Form['ai_length'])}>
                    {(['short', 'medium', 'long'] as const).map((l) => (
                      <option key={l} value={l}>
                        {t(`admin.tasks.form.lengths.${l}`)}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>
              <p className="text-xs text-muted-foreground">{t('admin.tasks.form.aiNote')}</p>
            </>
          ) : (
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-post">{t('admin.tasks.form.post')}</Label>
              <Select id="ot-post" required value={f.post_id} onChange={(e) => set('post_id', e.target.value)}>
                <option value="">—</option>
                {(posts.data?.items ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title || p.text_preview.slice(0, 60) || `#${p.id}`}
                  </option>
                ))}
              </Select>
              <p className="text-xs text-muted-foreground">{t('admin.tasks.form.postNote')}</p>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('admin.tasks.scheduleTitle')}</CardTitle>
          <CardDescription>{t('admin.tasks.form.timezone', { tz })}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-schedule">{t('admin.tasks.form.scheduleKind')}</Label>
              <Select id="ot-schedule" value={f.schedule_kind} onChange={(e) => set('schedule_kind', e.target.value as Form['schedule_kind'])}>
                {(['once', 'daily', 'interval'] as const).map((k) => (
                  <option key={k} value={k}>
                    {t(`admin.tasks.form.scheduleKinds.${k}`)}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-start">{f.schedule_kind === 'once' ? t('admin.tasks.form.startOnce') : t('admin.tasks.form.notBefore')}</Label>
              <Input id="ot-start" type="datetime-local" value={f.start_at} onChange={(e) => set('start_at', e.target.value)} />
            </div>
            {f.schedule_kind === 'daily' && (
              <div className="flex flex-col gap-1">
                <Label htmlFor="ot-daily">{t('admin.tasks.form.dailyTime')}</Label>
                <Input id="ot-daily" type="time" required value={f.daily_time} onChange={(e) => set('daily_time', e.target.value)} />
              </div>
            )}
            {f.schedule_kind === 'interval' && (
              <>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-interval">{t('admin.tasks.form.intervalMinutes')}</Label>
                  <Input id="ot-interval" type="number" min={5} required value={f.interval_minutes} onChange={(e) => set('interval_minutes', e.target.value)} />
                </div>
                <div className="flex flex-col gap-1">
                  <Label htmlFor="ot-window-from">{t('admin.tasks.form.window')}</Label>
                  <div className="flex items-center gap-2">
                    <Input id="ot-window-from" type="number" min={0} max={23} placeholder="9" value={f.window_from} onChange={(e) => set('window_from', e.target.value)} />
                    <span>–</span>
                    <Input aria-label={t('admin.tasks.form.windowTo')} type="number" min={1} max={24} placeholder="21" value={f.window_to} onChange={(e) => set('window_to', e.target.value)} />
                  </div>
                </div>
              </>
            )}
            {f.schedule_kind !== 'once' && (
              <div className="flex flex-col gap-1">
                <Label htmlFor="ot-ends">{t('admin.tasks.form.endsAt')}</Label>
                <Input id="ot-ends" type="datetime-local" value={f.ends_at} onChange={(e) => set('ends_at', e.target.value)} />
              </div>
            )}
            <div className="flex flex-col gap-1">
              <Label htmlFor="ot-delay-min">{t('admin.tasks.form.delay')}</Label>
              <div className="flex items-center gap-2">
                <Input id="ot-delay-min" type="number" min={0} max={3600} value={f.delay_min} onChange={(e) => set('delay_min', e.target.value)} />
                <span>–</span>
                <Input aria-label={t('admin.tasks.form.delayTo')} type="number" min={0} max={3600} value={f.delay_max} onChange={(e) => set('delay_max', e.target.value)} />
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
      <Button type="submit" className="w-fit" disabled={save.isPending}>
        {taskId === null ? t('admin.tasks.form.create') : t('admin.tasks.form.save')}
      </Button>
    </form>
  )
}
