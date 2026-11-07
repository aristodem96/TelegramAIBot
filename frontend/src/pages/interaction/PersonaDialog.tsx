import { Loader2, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'

import { useGeneratePersona, usePersona, useSavePersona, type PersonaOut } from './queries'
import { EMOJI_HABITS, LANGUAGES, MAX_INTERESTS, MESSAGE_LENGTHS, splitInterests } from './state'

type Draft = { language: string; style: string; interests: string; message_length: string; emoji: string; quirks: string }

const draftOf = (p: PersonaOut['persona']): Draft => ({
  language: String(p?.language ?? ''),
  style: String(p?.style ?? ''),
  interests: Array.isArray(p?.interests) ? (p.interests as string[]).join(', ') : '',
  message_length: String(p?.message_length ?? 'short'),
  emoji: String(p?.emoji ?? 'rarely'),
  quirks: String(p?.quirks ?? ''),
})

function Form({ accountId, persona, onClose }: { accountId: number; persona: PersonaOut; onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const [draft, setDraft] = useState<Draft>(() => draftOf(persona.persona))
  const [hint, setHint] = useState('')
  const save = useSavePersona(accountId)
  const generate = useGeneratePersona(accountId)
  const names = new Intl.DisplayNames(i18n.language, { type: 'language' })
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch })
  const interests = splitInterests(draft.interests)
  const languages = draft.language && !LANGUAGES.includes(draft.language) ? [draft.language, ...LANGUAGES] : LANGUAGES
  const valid = draft.language !== '' && interests.length <= MAX_INTERESTS

  return (
    <>
      <div className="flex flex-col gap-3 rounded-md border p-3">
        <Label htmlFor="persona-hint">{t('interaction.persona.hint')}</Label>
        <Input id="persona-hint" maxLength={500} value={hint} placeholder={t('interaction.persona.hintPlaceholder')} onChange={(e) => setHint(e.target.value)} />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={generate.isPending}
            onClick={() => generate.mutate(hint)}
          >
            {generate.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
            {persona.persona || generate.isSuccess ? t('interaction.persona.regenerate') : t('interaction.persona.generate')}
          </Button>
          <span className="text-xs text-muted-foreground">{t('interaction.persona.generateHint')}</span>
        </div>
        {generate.error && <Alert>{errorMessage(t, generate.error)}</Alert>}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-language">{t('interaction.persona.language')}</Label>
          <Select id="p-language" value={draft.language} onChange={(e) => set({ language: e.target.value })}>
            {draft.language === '' && <option value="">—</option>}
            {languages.map((l) => (
              <option key={l} value={l}>
                {names.of(l) ?? l}
              </option>
            ))}
          </Select>
          {persona.default_language && <span className="text-xs text-muted-foreground">{t('interaction.persona.sessionLanguage', { language: names.of(persona.default_language) ?? persona.default_language })}</span>}
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-length">{t('interaction.persona.length')}</Label>
          <Select id="p-length" value={draft.message_length} onChange={(e) => set({ message_length: e.target.value })}>
            {MESSAGE_LENGTHS.map((l) => (
              <option key={l} value={l}>
                {t(`interaction.persona.lengths.${l}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-emoji">{t('interaction.persona.emoji')}</Label>
          <Select id="p-emoji" value={draft.emoji} onChange={(e) => set({ emoji: e.target.value })}>
            {EMOJI_HABITS.map((l) => (
              <option key={l} value={l}>
                {t(`interaction.persona.emojis.${l}`)}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="p-interests">{t('interaction.persona.interests')}</Label>
          <Input id="p-interests" value={draft.interests} onChange={(e) => set({ interests: e.target.value })} />
          <span className={`text-xs ${interests.length > MAX_INTERESTS ? 'text-destructive' : 'text-muted-foreground'}`}>
            {t('interaction.persona.interestsHint', { max: MAX_INTERESTS })}
          </span>
        </div>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <Label htmlFor="p-style">{t('interaction.persona.style')}</Label>
          <Input id="p-style" maxLength={500} value={draft.style} onChange={(e) => set({ style: e.target.value })} />
        </div>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <Label htmlFor="p-quirks">{t('interaction.persona.quirks')}</Label>
          <Input id="p-quirks" maxLength={500} value={draft.quirks} onChange={(e) => set({ quirks: e.target.value })} />
        </div>
      </div>
      {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>
          {t('common.close')}
        </Button>
        <Button
          disabled={!valid || save.isPending}
          onClick={() =>
            save.mutate(
              {
                language: draft.language,
                style: draft.style,
                interests,
                message_length: draft.message_length as (typeof MESSAGE_LENGTHS)[number],
                emoji: draft.emoji as (typeof EMOJI_HABITS)[number],
                quirks: draft.quirks,
              },
              { onSuccess: onClose },
            )
          }
        >
          {save.isPending && <Loader2 className="animate-spin" />}
          {t('common.save')}
        </Button>
      </DialogFooter>
    </>
  )
}

/** How an account writes in dialogs: written by AI, editable by hand. The language of the group overrides it. */
export function PersonaDialog({ accountId, open, onOpenChange }: { accountId: number; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t } = useTranslation()
  const persona = usePersona(accountId, open)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('interaction.persona.title', { name: persona.data?.account_name ?? '' })}</DialogTitle>
          <DialogDescription>{persona.data && !persona.data.persona ? t('interaction.persona.none') : t('interaction.persona.description')}</DialogDescription>
        </DialogHeader>
        {persona.error && <Alert>{errorMessage(t, persona.error)}</Alert>}
        {persona.isPending ? (
          <Loader2 className="size-5 animate-spin" aria-label={t('common.loading')} />
        ) : persona.data ? (
          // Remount when a newer persona arrives (generated), so the fields follow it.
          <Form key={JSON.stringify(persona.data.persona)} accountId={accountId} persona={persona.data} onClose={() => onOpenChange(false)} />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
