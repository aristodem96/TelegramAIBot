import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'

import { DateTimePicker, type Preset } from '@/components/DateTimePicker'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { addMinutes } from '@/lib/wallTime'
import { timeZones, utcToZoned } from '@/pages/campaigns/state'

import { BROWSE_CHANCE, BROWSE_SCOPES, formProblems, INTENSITIES, LANGUAGES, type GroupForm } from './state'

const HOURS = Array.from({ length: 24 }, (_, i) => i)
const two = (n: number) => String(n).padStart(2, '0')

type Props = { form: GroupForm; onChange: (patch: Partial<GroupForm>) => void }

/** Name, intensity, working hours with a time zone, dialog language and the end date — shared by "new" and "edit". */
export function GroupFields({ form, onChange }: Props) {
  const { t, i18n } = useTranslation()
  const zones = useMemo(timeZones, [])
  const names = new Intl.DisplayNames(i18n.language, { type: 'language' })
  const problems = formProblems(form)
  const now = utcToZoned(new Date().toISOString(), form.timezone)
  const presets: Preset[] = [
    { label: t('picker.plus1day'), value: addMinutes(now, 24 * 60) },
    { label: t('picker.plus1week'), value: addMinutes(now, 7 * 24 * 60) },
    { label: t('interaction.plus30days'), value: addMinutes(now, 30 * 24 * 60) },
  ]
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-1 sm:max-w-md">
        <Label htmlFor="g-name">{t('interaction.name')}</Label>
        <Input id="g-name" maxLength={255} value={form.name} aria-invalid={problems.includes('name') ? true : undefined} onChange={(e) => onChange({ name: e.target.value })} />
      </div>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-sm font-medium">{t('interaction.intensity')}</legend>
        <div role="radiogroup" className="grid gap-2 sm:grid-cols-3">
          {INTENSITIES.map((level) => (
            <label key={level} className={`flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-sm ${form.intensity === level ? 'border-primary ring-1 ring-primary' : ''}`}>
              <span className="flex items-center gap-2 font-medium">
                <input type="radio" name="intensity" className="accent-primary" checked={form.intensity === level} onChange={() => onChange({ intensity: level })} />
                {t(`interaction.intensities.${level}`)}
              </span>
              <span className="text-xs text-muted-foreground">{t(`interaction.intensities.${level}Hint`)}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className="flex flex-col gap-3 rounded-lg border p-3 sm:max-w-2xl">
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-primary" checked={form.browse} onChange={(e) => onChange({ browse: e.target.checked })} />
          <span>
            <span className="font-medium">{t('interaction.browse.label')}</span>
            <span className="block text-xs text-muted-foreground">{form.browse ? t('interaction.browse.hint') : t('interaction.browse.offHint')}</span>
          </span>
        </label>
        {form.browse && (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Label htmlFor="g-browse-scope">{t('interaction.browse.scope')}</Label>
              <Select id="g-browse-scope" value={form.browseScope} onChange={(e) => onChange({ browseScope: e.target.value as GroupForm['browseScope'] })}>
                {BROWSE_SCOPES.map((s) => (
                  <option key={s} value={s}>
                    {t(`interaction.browse.scopes.${s}`)}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="g-browse-chance">{t('interaction.browse.chance')}</Label>
              <Input
                id="g-browse-chance"
                inputMode="numeric"
                value={form.browseChance}
                placeholder={t('interaction.browse.chanceDefault', { value: BROWSE_CHANCE[form.intensity] })}
                aria-invalid={problems.includes('browseChance') ? true : undefined}
                onChange={(e) => onChange({ browseChance: e.target.value })}
              />
              <p className={`text-xs ${problems.includes('browseChance') ? 'text-destructive' : 'text-muted-foreground'}`}>{t('interaction.browse.chanceHint')}</p>
            </div>
          </div>
        )}
      </fieldset>

      <div className="grid gap-3 sm:grid-cols-3 sm:max-w-2xl">
        <div className="flex flex-col gap-1">
          <Label htmlFor="g-from">{t('interaction.hoursFrom')}</Label>
          <Select id="g-from" value={form.from} onChange={(e) => onChange({ from: Number(e.target.value) })}>
            {HOURS.map((h) => (
              <option key={h} value={h}>{`${two(h)}:00`}</option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="g-to">{t('interaction.hoursTo')}</Label>
          <Select id="g-to" value={form.to} onChange={(e) => onChange({ to: Number(e.target.value) })}>
            {HOURS.map((h) => (
              <option key={h} value={h}>{`${two(h)}:00`}</option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="g-tz">{t('interaction.timezone')}</Label>
          <Input id="g-tz" list="g-tz-list" value={form.timezone} aria-invalid={problems.includes('timezone') ? true : undefined} onChange={(e) => onChange({ timezone: e.target.value })} />
          <datalist id="g-tz-list">
            {zones.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
        </div>
        <p className="text-xs text-muted-foreground sm:col-span-3">
          {form.from === form.to ? t('interaction.hoursRound') : t('interaction.hoursHint')}
          {problems.includes('timezone') && <span className="text-destructive"> {t('interaction.badTimezone')}</span>}
        </p>
      </div>

      <div className="flex flex-col gap-1 sm:max-w-sm">
        <Label htmlFor="g-language">{t('interaction.language')}</Label>
        <Select id="g-language" value={form.language} onChange={(e) => onChange({ language: e.target.value })}>
          <option value="">{t('interaction.languageOwn')}</option>
          {LANGUAGES.map((l) => (
            <option key={l} value={l}>
              {names.of(l)}
            </option>
          ))}
        </Select>
        <p className="text-xs text-muted-foreground">{form.language ? t('interaction.languageSet') : t('interaction.languageOwnHint')}</p>
      </div>

      <div className="flex flex-col gap-1 sm:max-w-sm">
        <Label htmlFor="g-ends">{t('interaction.endsAt')}</Label>
        <DateTimePicker id="g-ends" value={form.endsAt} onChange={(endsAt) => onChange({ endsAt })} placeholder={t('interaction.endsAtEmpty')} now={now} notBeforeNow presets={presets} />
        {problems.includes('endsAt') && <p className="text-xs text-destructive">{t('picker.inThePast')}</p>}
      </div>
    </div>
  )
}
