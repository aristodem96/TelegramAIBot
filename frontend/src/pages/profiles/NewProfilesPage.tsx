import { ImagePlus, Loader2, Sparkles, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { AccountPicker } from '@/components/AccountPicker'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { useAccounts } from '@/pages/accounts/queries'
import { MediaPicker } from '@/pages/posts/MediaPicker'
import { MediaThumb } from '@/pages/posts/MediaThumb'
import type { Media } from '@/pages/posts/queries'

import { useCreateBatch } from './queries'
import { customVariables, EMPTY_TEMPLATES, FIELDS, hasTemplates, sample, type Field, type Templates } from './state'

export const LANGUAGES = ['', 'uk', 'en', 'ru', 'es', 'pl', 'de', 'fr', 'pt', 'tr', 'it']
const MAX_AVATARS = 100

type Mode = 'template' | 'ai'

function Steps({ step }: { step: 1 | 2 }) {
  const { t } = useTranslation()
  return (
    <ol className="flex gap-4 text-sm" aria-label={t('profiles.steps')}>
      {([1, 2] as const).map((n) => (
        <li key={n} aria-current={step === n ? 'step' : undefined} className={step === n ? 'font-semibold' : 'text-muted-foreground'}>
          {n}. {t(`profiles.step${n}`)}
        </li>
      ))}
    </ol>
  )
}

/** A wizard: accounts -> what to change (templates or AI, avatars) -> a draft that opens as the preview table. */
export function NewProfilesPage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const [step, setStep] = useState<1 | 2>(1)
  // "Change profile" on an account page opens the wizard with that account already chosen.
  const preselected = Number(useSearchParams()[0].get('account'))
  const [picked, setPicked] = useState<Set<number>>(new Set(preselected > 0 ? [preselected] : []))
  const [mode, setMode] = useState<Mode>('template')
  const [templates, setTemplates] = useState<Templates>(EMPTY_TEMPLATES)
  const [variables, setVariables] = useState<Record<string, string>>({})
  const [description, setDescription] = useState('')
  const [language, setLanguage] = useState('')
  const [withUsername, setWithUsername] = useState(false)
  const [avatars, setAvatars] = useState<Media[]>([])
  const [pickerOpen, setPickerOpen] = useState(false)
  const [note, setNote] = useState('')
  const create = useCreateBatch()
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)

  const used = customVariables(templates)
  const first = accounts.data?.items.find((a) => picked.has(a.id))
  const preview = sample(templates, variables, first ?? {})
  const languageNames = new Intl.DisplayNames(i18n.language, { type: 'language' })

  const hasContent =
    avatars.length > 0 || (mode === 'template' ? hasTemplates(templates) : description.trim() !== '')

  function submit() {
    create.mutate(
      {
        account_ids: [...picked],
        templates: mode === 'template' ? templates : undefined,
        variables: mode === 'template' ? Object.fromEntries(used.map((v) => [v, variables[v] ?? ''])) : undefined,
        ai: mode === 'ai' ? { description, language: language || null, with_username: withUsername } : undefined,
        avatar_media_ids: avatars.map((m) => m.id),
        note: note.trim() || null,
      },
      { onSuccess: (batch) => navigate(`/profiles/${batch.id}`) },
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link to="/profiles" className="text-sm text-muted-foreground hover:underline">
          ← {t('profiles.back')}
        </Link>
        <h1 className="text-2xl font-semibold">{t('profiles.newTitle')}</h1>
        <Steps step={step} />
      </div>

      {step === 1 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('profiles.step1')}</CardTitle>
            <CardDescription>{t('profiles.step1Hint')}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <AccountPicker value={picked} onChange={setPicked} />
            <div className="flex justify-end">
              <Button disabled={picked.size === 0} onClick={() => setStep(2)}>
                {t('common.next')}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {step === 2 && (
        <>
          <Card>
            <CardHeader>
              <CardTitle>{t('profiles.step2')}</CardTitle>
              <CardDescription>{t('profiles.step2Hint', { count: picked.size })}</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div role="radiogroup" aria-label={t('profiles.mode')} className="grid gap-2 sm:grid-cols-2">
                {(['template', 'ai'] as const).map((m) => (
                  <label
                    key={m}
                    className={`flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-sm ${mode === m ? 'border-primary ring-1 ring-primary' : ''}`}
                  >
                    <span className="flex items-center gap-2 font-medium">
                      <input type="radio" name="mode" checked={mode === m} onChange={() => setMode(m)} className="accent-primary" />
                      {m === 'ai' && <Sparkles className="size-4" aria-hidden />}
                      {t(`profiles.mode_${m}`)}
                    </span>
                    <span className="text-xs text-muted-foreground">{t(`profiles.mode_${m}_hint`)}</span>
                  </label>
                ))}
              </div>

              {mode === 'template' ? (
                <div className="flex flex-col gap-4">
                  <p className="text-xs text-muted-foreground">{t('profiles.templateHint')}</p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {FIELDS.map((f: Field) => (
                      <div key={f} className="flex flex-col gap-1">
                        <Label htmlFor={`tpl-${f}`}>{t(`profiles.field.${f}`)}</Label>
                        <Input
                          id={`tpl-${f}`}
                          value={templates[f]}
                          onChange={(e) => setTemplates({ ...templates, [f]: e.target.value })}
                          placeholder={f === 'last_name' ? undefined : t(`profiles.placeholder.${f}`)}
                          className={f === 'bio' ? 'sm:col-span-2' : undefined}
                        />
                        {preview[f] && <span className="text-xs text-muted-foreground">{t('profiles.sample', { value: preview[f] })}</span>}
                      </div>
                    ))}
                  </div>
                  {used.length > 0 && (
                    <div className="flex flex-col gap-2 rounded-md border p-3">
                      <p className="text-sm font-medium">{t('profiles.variables')}</p>
                      <div className="grid gap-3 sm:grid-cols-2">
                        {used.map((v) => (
                          <div key={v} className="flex flex-col gap-1">
                            <Label htmlFor={`var-${v}`}>{`{${v}}`}</Label>
                            <Input id={`var-${v}`} value={variables[v] ?? ''} onChange={(e) => setVariables({ ...variables, [v]: e.target.value })} />
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <div className="flex flex-col gap-4">
                  <div className="flex flex-col gap-1">
                    <Label htmlFor="ai-description">{t('profiles.aiDescription')}</Label>
                    <textarea
                      id="ai-description"
                      rows={4}
                      maxLength={3000}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder={t('profiles.aiPlaceholder')}
                      className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm"
                    />
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="flex flex-col gap-1">
                      <Label htmlFor="ai-language">{t('profiles.aiLanguage')}</Label>
                      <Select id="ai-language" value={language} onChange={(e) => setLanguage(e.target.value)}>
                        {LANGUAGES.map((l) => (
                          <option key={l} value={l}>
                            {l ? languageNames.of(l) : t('profiles.aiLanguageAuto')}
                          </option>
                        ))}
                      </Select>
                    </div>
                    <label className="flex items-center gap-2 text-sm sm:self-end sm:pb-2">
                      <Checkbox checked={withUsername} onChange={(e) => setWithUsername(e.target.checked)} />
                      {t('profiles.aiUsernames')}
                    </label>
                  </div>
                  <p className="text-xs text-muted-foreground">{t('profiles.aiHint')}</p>
                </div>
              )}

              <div className="flex flex-col gap-2 border-t pt-4">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-medium">{t('profiles.avatars', { count: avatars.length })}</p>
                  <Button type="button" variant="outline" size="sm" onClick={() => setPickerOpen(true)} disabled={avatars.length >= MAX_AVATARS}>
                    <ImagePlus />
                    {t('profiles.addAvatars')}
                  </Button>
                </div>
                <p className="text-xs text-muted-foreground">{t('profiles.avatarsHint')}</p>
                {avatars.length > 0 && (
                  <ul className="flex flex-wrap gap-2">
                    {avatars.map((m) => (
                      <li key={m.id} className="relative">
                        <MediaThumb id={m.id} kind={m.kind} name={m.filename} className="size-16" />
                        <button
                          type="button"
                          aria-label={t('profiles.removeAvatar', { name: m.filename })}
                          onClick={() => setAvatars(avatars.filter((a) => a.id !== m.id))}
                          className="absolute -top-1 -right-1 rounded-full bg-background p-0.5 shadow ring-1 ring-border"
                        >
                          <X className="size-3" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="flex flex-col gap-1 border-t pt-4 sm:max-w-sm">
                <Label htmlFor="batch-note">{t('profiles.note')}</Label>
                <Input id="batch-note" maxLength={255} value={note} onChange={(e) => setNote(e.target.value)} />
              </div>
            </CardContent>
          </Card>

          {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
          <div className="flex justify-between gap-2">
            <Button variant="outline" onClick={() => setStep(1)} disabled={create.isPending}>
              {t('common.back')}
            </Button>
            <Button disabled={!hasContent || create.isPending} onClick={submit}>
              {create.isPending && <Loader2 className="animate-spin" />}
              {create.isPending && mode === 'ai' ? t('profiles.aiWorking') : t('profiles.makePreview')}
            </Button>
          </div>
        </>
      )}

      <MediaPicker
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        taken={avatars.map((m) => m.id)}
        room={MAX_AVATARS - avatars.length}
        kinds={['photo']}
        onPick={(items) => setAvatars([...avatars, ...items])}
      />
    </div>
  )
}
