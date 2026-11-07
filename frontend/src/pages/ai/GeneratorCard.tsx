import { Loader2, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatNumber } from '@/lib/format'
import { useEmoji } from '@/pages/posts/queries'

import { useGenerate, useTemplates } from './queries'
import { titleFrom } from './state'
import { VariantCard } from './VariantCard'

const MAX_TASK = 4000

export function GeneratorCard() {
  const { t } = useTranslation()
  const [task, setTask] = useState('')
  const [templateId, setTemplateId] = useState('')
  const [variants, setVariants] = useState('3')
  const [withMedia, setWithMedia] = useState(false)
  const [premium, setPremium] = useState(false)
  const templates = useTemplates()
  const emoji = useEmoji()
  const generate = useGenerate()
  const template = templates.data?.find((x) => String(x.id) === templateId)
  const emojiCount = emoji.data?.length ?? 0

  function submit() {
    generate.mutate(
      templateId
        ? { template_id: Number(templateId), variants: Number(variants), with_media: false, premium_emoji: false }
        : { task, variants: Number(variants), with_media: withMedia, premium_emoji: premium && emojiCount > 0 },
    )
  }

  const canGenerate = (templateId !== '' || task.trim() !== '') && !generate.isPending
  const name = template ? template.name : task

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('ai.generateTitle')}</CardTitle>
        <CardDescription>{t('ai.generateHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor="ai-template">{t('ai.template')}</Label>
          <Select id="ai-template" value={templateId} onChange={(e) => { setTemplateId(e.target.value); if (e.target.value) setVariants(String(templates.data?.find((x) => String(x.id) === e.target.value)?.variants ?? 3)) }}>
            <option value="">{t('ai.noTemplate')}</option>
            {templates.data?.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </Select>
        </div>

        {template ? (
          <div className="rounded-md border bg-muted/40 p-3 text-sm">
            <p className="line-clamp-4 whitespace-pre-wrap">{template.task}</p>
            {template.brand && <p className="mt-1 text-xs text-muted-foreground">{t('ai.hasBrand')}</p>}
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            <Label htmlFor="ai-task">{t('ai.task')}</Label>
            <textarea
              id="ai-task"
              rows={5}
              maxLength={MAX_TASK}
              value={task}
              onChange={(e) => setTask(e.target.value)}
              placeholder={t('ai.taskPlaceholder')}
              className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm"
            />
            <p className="text-xs text-muted-foreground">{formatNumber(task.length)} / {formatNumber(MAX_TASK)}</p>
          </div>
        )}

        <div className="flex flex-wrap items-end gap-4">
          <div className="flex w-28 flex-col gap-2">
            <Label htmlFor="ai-variants">{t('ai.variants')}</Label>
            <Input id="ai-variants" type="number" min={1} max={5} value={variants} onChange={(e) => setVariants(e.target.value)} />
          </div>
          {!template && (
            <>
              <label className="flex items-center gap-2 pb-2 text-sm">
                <Checkbox checked={withMedia} onChange={(e) => setWithMedia(e.target.checked)} />
                {t('ai.withMedia')}
              </label>
              <label className={`flex items-center gap-2 pb-2 text-sm ${emojiCount === 0 ? 'opacity-50' : ''}`} title={emojiCount === 0 ? t('ai.noEmoji') : undefined}>
                <Checkbox checked={premium && emojiCount > 0} disabled={emojiCount === 0} onChange={(e) => setPremium(e.target.checked)} />
                {t('ai.useEmoji', { count: emojiCount })}
              </label>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" disabled={!canGenerate} onClick={submit}>
            {generate.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
            {t('ai.generate')}
          </Button>
          {generate.isPending && <span className="text-xs text-muted-foreground">{t('ai.wait')}</span>}
        </div>
        {generate.error && <Alert>{errorMessage(t, generate.error)}</Alert>}

        {generate.data && (
          <div className="flex flex-col gap-3">
            <p className="text-xs text-muted-foreground">
              {t('ai.spent', { tokens: formatNumber(generate.data.usage.total), model: generate.data.model })}
            </p>
            {generate.data.variants.length === 0 && <Alert>{t('ai.noVariants')}</Alert>}
            <div className="grid gap-3 lg:grid-cols-2">
              {generate.data.variants.map((v, i) => (
                <VariantCard key={`${generate.submittedAt}-${i}`} variant={v} title={titleFrom(name)} />
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
