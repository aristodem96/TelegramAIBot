import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { DateTimePicker, type Preset } from '@/components/DateTimePicker'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { addMinutes, nextDayAt } from '@/lib/wallTime'
import { useAutoReplyTemplates } from '@/pages/autoReplies/queries'

import { Check, Choices, Field } from './fields'
import { formatDuration } from './labels'
import { limitedByHour, LoadNotice } from './LoadNotice'
import type { ScheduleCheck } from './queries'
import { CRON_PRESETS, estimateRuns, intervalSeconds, MIN_INTERVAL_SECONDS, scheduleTypePatch, timeZones, usesInterval, utcToZoned, type IntervalUnit } from './state'
import type { StepProps } from './steps1'

export function ScheduleStep({ form, set, load }: StepProps & { load?: ScheduleCheck }) {
  const { t } = useTranslation()
  const zones = useMemo(timeZones, [])
  const once = form.scheduleType === 'once'
  const continuous = form.scheduleType === 'continuous'
  const seconds = intervalSeconds(form.intervalValue, form.intervalUnit)
  const tooShort = usesInterval(form) && seconds !== null && seconds < MIN_INTERVAL_SECONDS
  const runs = estimateRuns(form)
  const now = utcToZoned(new Date().toISOString(), form.timezone)
  const presets = (from: string): Preset[] => [
    { label: t('picker.in5min'), value: addMinutes(from, 5) },
    { label: t('picker.in1hour'), value: addMinutes(from, 60) },
    { label: t('picker.tomorrow9'), value: nextDayAt(from, 9) },
  ]
  const endFrom = form.startsAt && form.startsAt > now ? form.startsAt : now
  const endPresets: Preset[] = [
    { label: t('picker.plus1hour'), value: addMinutes(endFrom, 60) },
    { label: t('picker.plus1day'), value: addMinutes(endFrom, 24 * 60) },
    { label: t('picker.plus1week'), value: addMinutes(endFrom, 7 * 24 * 60) },
  ]
  return (
    <div className="flex flex-col gap-6">
      <Choices
        name={t('campaignForm.schedule')}
        value={form.scheduleType}
        onChange={(scheduleType) => set(scheduleTypePatch(form, scheduleType))}
        options={(['once', 'continuous', 'cron'] as const).map((v) => ({ value: v, label: t(`campaignForm.schedules.${v}`), hint: t(`campaignForm.schedules.${v}Hint`) }))}
      />

      <Field label={t('campaignForm.timezone')} htmlFor="c-tz" hint={t('campaignForm.timezoneHint')} className="max-w-sm">
        <Input id="c-tz" list="c-tz-list" value={form.timezone} onChange={(e) => set({ timezone: e.target.value })} />
        <datalist id="c-tz-list">
          {zones.map((z) => (
            <option key={z} value={z} />
          ))}
        </datalist>
      </Field>

      {once && (
        <Field label={t('campaignForm.runAt')} htmlFor="c-run" hint={t('campaignForm.runAtHint')} className="max-w-sm">
          <DateTimePicker id="c-run" value={form.runAt} onChange={(runAt) => set({ runAt })} placeholder={t('campaignForm.runAtEmpty')} now={now} notBeforeNow presets={presets(now)} />
          {form.runAt && form.runAt < now && <p className="text-xs text-destructive">{t('picker.inThePast')}</p>}
        </Field>
      )}

      <PaceFields form={form} set={set} load={load} />

      {usesInterval(form) && (
        <div className="flex max-w-md flex-col gap-2">
          <p className="text-sm font-medium">{continuous ? t('campaignForm.continuousGap') : t('campaignForm.every')}</p>
          <div className="flex gap-2">
            <Input type="number" min={form.intervalUnit === 'seconds' ? MIN_INTERVAL_SECONDS : 1} aria-label={continuous ? t('campaignForm.continuousGap') : t('campaignForm.every')} aria-invalid={tooShort} value={form.intervalValue} onChange={(e) => set({ intervalValue: e.target.value })} />
            <Select aria-label={t('campaignForm.unit')} className="w-40" value={form.intervalUnit} onChange={(e) => set({ intervalUnit: e.target.value as IntervalUnit })}>
              {(['seconds', 'minutes', 'hours', 'days'] as const).map((u) => (
                <option key={u} value={u}>
                  {t(`campaignForm.units.${u}`)}
                </option>
              ))}
            </Select>
          </div>
          {tooShort ? (
            <p role="alert" className="text-xs text-destructive">
              {t('campaignForm.problems.INTERVAL_TOO_SHORT')}
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">{continuous ? t('campaignForm.continuousGapHint') : t('campaignForm.intervalHint')}</p>
          )}
        </div>
      )}

      {!once && <LoadNotice check={load} continuous={form.scheduleType === 'continuous'} />}

      {form.scheduleType === 'cron' && (
        <div className="flex max-w-xl flex-col gap-2">
          <Field label={t('campaignForm.cron')} htmlFor="c-cron" hint={t('campaignForm.cronHint')}>
            <Input id="c-cron" className="font-mono" value={form.cron} onChange={(e) => set({ cron: e.target.value })} />
          </Field>
          <div className="flex flex-wrap gap-2">
            {CRON_PRESETS.map((p) => (
              <Button key={p.key} type="button" variant="outline" size="sm" onClick={() => set({ cron: p.cron })}>
                {t(`campaignForm.cronPresets.${p.key}`)}
              </Button>
            ))}
          </div>
        </div>
      )}

      {!once && (
        <div className="grid max-w-xl gap-4 sm:grid-cols-2">
          <Field label={t('campaignForm.startsAt')} htmlFor="c-start" hint={t('campaignForm.startsAtHint')}>
            <DateTimePicker id="c-start" value={form.startsAt} onChange={(startsAt) => set({ startsAt })} placeholder={t('campaignForm.startsAtEmpty')} now={now} notBeforeNow presets={presets(now)} />
          </Field>
          <Field label={t('campaignForm.endsAt')} htmlFor="c-end" hint={t('campaignForm.endsAtHint')}>
            <DateTimePicker id="c-end" value={form.endsAt} onChange={(endsAt) => set({ endsAt })} placeholder={t('campaignForm.endsAtEmpty')} now={now} notBeforeNow min={form.startsAt || undefined} presets={endPresets} />
            {form.endsAt && form.endsAt < (form.startsAt && form.startsAt > now ? form.startsAt : now) && (
              <p className="text-xs text-destructive">{form.startsAt && form.startsAt > now ? t('picker.beforeStart') : t('picker.inThePast')}</p>
            )}
          </Field>
          <p className="text-xs text-muted-foreground sm:col-span-2">
            {form.endsAt ? (runs !== null ? t('campaignForm.scheduleRuns', { count: runs }) : null) : t('campaignForm.scheduleNoEnd')}
          </p>
        </div>
      )}
    </div>
  )
}

/** The auto-reply template of the campaign (ADR-038): its accounts answer private messages while it runs. */
function AutoReplySection({ form, set }: StepProps) {
  const { t } = useTranslation()
  const templates = useAutoReplyTemplates()
  const items = templates.data ?? []
  return (
    <section className="flex flex-col gap-3">
      <h3 className="text-sm font-medium">{t('campaignForm.autoReplyTitle')}</h3>
      <Field label={t('campaignForm.autoReply')} htmlFor="c-autoreply" hint={t('campaignForm.autoReplyHint')} className="max-w-md">
        <Select id="c-autoreply" value={form.autoReplyId ?? ''} onChange={(e) => set({ autoReplyId: e.target.value ? Number(e.target.value) : null })}>
          <option value="">{t('campaignForm.autoReplyNone')}</option>
          {items.map((tpl) => (
            <option key={tpl.id} value={tpl.id}>
              {tpl.name}
            </option>
          ))}
        </Select>
      </Field>
      <Link to="/auto-replies" className="text-xs text-primary hover:underline">
        {items.length ? t('campaignForm.autoReplyManage') : t('campaignForm.autoReplyCreate')}
      </Link>
    </section>
  )
}

export function OptionsStep({ form, set }: StepProps & { load?: ScheduleCheck }) {
  const { t } = useTranslation()
  const comments = form.targetMode === 'channels' || form.targetMode === 'mixed'
  const direct = form.targetMode === 'direct'
  return (
    <div className="flex flex-col gap-8">
      <section className="flex flex-col gap-3">
        <h3 className="text-sm font-medium">{t('campaignForm.senderTitle')}</h3>
        <Choices
          name={t('campaignForm.senderTitle')}
          value={form.senderMode}
          onChange={(senderMode) => set({ senderMode })}
          options={(['all', 'any', 'round_robin', 'fixed'] as const).map((v) => ({ value: v, label: t(`campaignForm.senders.${v}`), hint: t(`campaignForm.senders.${v}Hint`) }))}
        />
        {form.senderMode !== 'all' && <Check checked={form.allowFallback} onChange={(allowFallback) => set({ allowFallback })} label={t('campaignForm.fallback')} hint={t('campaignForm.fallbackHint')} />}
      </section>

      {comments && (
        <section className="flex flex-col gap-3">
          <h3 className="text-sm font-medium">{t('campaignForm.commentsTitle')}</h3>
          <div className="grid max-w-md grid-cols-2 gap-3">
            <Field label={t('campaignForm.commentFrom')} htmlFor="c-offset">
              <Input id="c-offset" type="number" min={1} max={100} value={form.commentPostOffset} onChange={(e) => set({ commentPostOffset: e.target.value })} />
            </Field>
            <Field label={t('campaignForm.commentTo')} htmlFor="c-offset-to">
              <Input
                id="c-offset-to"
                type="number"
                min={1}
                max={100}
                placeholder={t('campaignForm.commentToEmpty')}
                value={form.commentPostOffsetTo ?? ''}
                onChange={(e) => set({ commentPostOffsetTo: e.target.value })}
              />
            </Field>
          </div>
          <p className="-mt-1 text-xs text-muted-foreground">{t('campaignForm.commentRangeHint', { max: 10 })}</p>
          <Check checked={form.skipAlreadyCommented} onChange={(skipAlreadyCommented) => set({ skipAlreadyCommented })} label={t('campaignForm.skipCommented')} hint={t('campaignForm.skipCommentedHint')} />
        </section>
      )}

      <section className="flex flex-col gap-3">
        <h3 className="text-sm font-medium">{t('campaignForm.messageTitle')}</h3>
        {!direct && <Check checked={form.pin} onChange={(pin) => set({ pin })} label={t('campaignForm.pin')} hint={t('campaignForm.pinHint')} />}
        <Check checked={form.silent} onChange={(silent) => set({ silent })} label={t('campaignForm.silent')} />
        {!direct && <Check checked={form.deletePrevious} onChange={(deletePrevious) => set({ deletePrevious })} label={t('campaignForm.deletePrevious')} hint={t('campaignForm.deletePreviousHint')} />}
      </section>

      <section className="flex flex-col gap-3">
        <h3 className="text-sm font-medium">{t('campaignForm.activityTitle')}</h3>
        <Check checked={form.idleActivity} onChange={(idleActivity) => set({ idleActivity })} label={t('campaignForm.activity')} hint={t('campaignForm.activityHint')} />
        {form.idleActivity && (
          <div className="grid max-w-xl gap-4 sm:grid-cols-2">
            <Field label={t('campaignForm.activityScope')} htmlFor="c-scope">
              <Select id="c-scope" value={form.activityScope} onChange={(e) => set({ activityScope: e.target.value as typeof form.activityScope })}>
                {(['both', 'groups', 'channels', 'selected'] as const).map((s) => (
                  <option key={s} value={s}>
                    {t(`campaignForm.scopes.${s}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t('campaignForm.reactionChance')} htmlFor="c-chance" hint={t('campaignForm.reactionChanceHint')}>
              <Input id="c-chance" type="number" min={0} max={100} value={form.activityReactionChance} onChange={(e) => set({ activityReactionChance: e.target.value })} />
            </Field>
          </div>
        )}
      </section>

      <AutoReplySection form={form} set={set} />
    </div>
  )
}

/** The pause between two sends of one account, in the schedule step (owner 2026-11-11: one place for the pace). In the
 *  non-stop mode it is "each account writes once every 45–55 s"; the hourly limit may make it slower (ADR-040). */
function PaceFields({ form, set, load }: StepProps & { load?: ScheduleCheck }) {
  const { t } = useTranslation()
  const continuous = form.scheduleType === 'continuous'
  const wrong = Number(form.pauseMin) > Number(form.pauseMax) && form.pauseMin.trim() !== '' && form.pauseMax.trim() !== ''
  return (
    <section className="flex max-w-md flex-col gap-2">
      <p className="text-sm font-medium">{continuous ? t('campaignForm.continuousPace') : t('campaignForm.pauseTitle')}</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('campaignForm.pauseMin')} htmlFor="c-pmin">
          <Input id="c-pmin" type="number" min={0} placeholder={t('campaignForm.byDefault')} aria-invalid={wrong || undefined} value={form.pauseMin} onChange={(e) => set({ pauseMin: e.target.value })} />
        </Field>
        <Field label={t('campaignForm.pauseMax')} htmlFor="c-pmax">
          <Input id="c-pmax" type="number" min={0} placeholder={t('campaignForm.byDefault')} aria-invalid={wrong || undefined} value={form.pauseMax} onChange={(e) => set({ pauseMax: e.target.value })} />
        </Field>
      </div>
      {wrong ? (
        <p role="alert" className="text-xs text-destructive">
          {t('campaignForm.problems.PAUSE_RANGE')}
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">{continuous ? t('campaignForm.continuousPaceHint') : t('campaignForm.pauseHint')}</p>
      )}
      {limitedByHour(load) && (
        <p role="note" className="text-xs font-medium text-amber-700 dark:text-amber-300">
          {t('campaignForm.paceLimited', { account: load.account_name ?? '—', perHour: load.limit_per_hour, pause: formatDuration(t, load.pause_seconds) })}
        </p>
      )}
    </section>
  )
}
