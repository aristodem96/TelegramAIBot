import { Loader2, RotateCcw, Sparkles, Square, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { DraftTable } from './DraftTable'
import { LANGUAGES } from './NewProfilesPage'
import { useAiFill, useBatch, useBatchAction, useDeleteDraft, useUpdateItem, type BatchAction, type BatchDetail } from './queries'
import { batchStatusVariant, progress } from './state'
import { ResultTable } from './ResultTable'

type Confirm = BatchAction | 'delete' | null

function AiRefill({ batchId }: { batchId: number }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const [description, setDescription] = useState('')
  const [language, setLanguage] = useState('')
  const fill = useAiFill(batchId)
  const names = new Intl.DisplayNames(i18n.language, { type: 'language' })
  if (!open) {
    return (
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <Sparkles />
        {t('profiles.aiRefill')}
      </Button>
    )
  }
  return (
    <Card className="w-full">
      <CardContent className="flex flex-col gap-3 pt-6">
        <p className="text-xs text-muted-foreground">{t('profiles.aiRefillHint')}</p>
        <Label htmlFor="refill-description">{t('profiles.aiDescription')}</Label>
        <textarea
          id="refill-description"
          rows={3}
          maxLength={3000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-ring md:text-sm"
        />
        <Select aria-label={t('profiles.aiLanguage')} className="sm:w-60" value={language} onChange={(e) => setLanguage(e.target.value)}>
          {LANGUAGES.map((l) => (
            <option key={l} value={l}>
              {l ? names.of(l) : t('profiles.aiLanguageAuto')}
            </option>
          ))}
        </Select>
        {fill.error && <Alert>{errorMessage(t, fill.error)}</Alert>}
        <div className="flex gap-2">
          <Button
            size="sm"
            disabled={description.trim() === '' || fill.isPending}
            onClick={() => fill.mutate({ description, language: language || null, with_username: false }, { onSuccess: () => setOpen(false) })}
          >
            {fill.isPending && <Loader2 className="animate-spin" />}
            {fill.isPending ? t('profiles.aiWorking') : t('profiles.aiRun')}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
            {t('common.cancel')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function Header({ batch }: { batch: BatchDetail }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-2">
      <Link to="/profiles" className="text-sm text-muted-foreground hover:underline">
        ← {t('profiles.back')}
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold">{t('profiles.batchTitle', { id: batch.id })}</h1>
        <Badge variant={batchStatusVariant[batch.status]}>{t(`profiles.status.${batch.status}`)}</Badge>
        {batch.reverts_batch_id && (
          <Link to={`/profiles/${batch.reverts_batch_id}`} className="text-sm underline">
            {t('profiles.rollbackOf', { id: batch.reverts_batch_id })}
          </Link>
        )}
        {batch.reverted_by_batch_id && (
          <Link to={`/profiles/${batch.reverted_by_batch_id}`} className="text-sm underline">
            {t('profiles.rolledBackBy', { id: batch.reverted_by_batch_id })}
          </Link>
        )}
      </div>
      <p className="text-sm text-muted-foreground">
        {formatDateTime(batch.created_at)}
        {batch.note && ` · ${batch.note}`}
      </p>
    </div>
  )
}

/** One batch: the preview table while it is a draft, then progress and the per-account result with rollback. */
export function BatchPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const id = Number(useParams().id)
  const batch = useBatch(id)
  const update = useUpdateItem(id)
  const action = useBatchAction(id)
  const remove = useDeleteDraft()
  const [confirm, setConfirm] = useState<Confirm>(null)

  if (batch.isPending) return <Loader2 className="size-5 animate-spin" aria-label={t('common.loading')} />
  if (batch.error || !batch.data) return <Alert>{errorMessage(t, batch.error)}</Alert>
  const b = batch.data
  const draft = b.status === 'draft'
  const busy = action.isPending || remove.isPending
  const changing = b.items.filter((i) => i.first_name !== null || i.last_name !== null || i.bio !== null || i.username !== null || i.avatar_media_id)

  function run() {
    if (confirm === 'delete') {
      remove.mutate(id, { onSuccess: () => navigate('/profiles') })
    } else if (confirm) {
      action.mutate(confirm, {
        onSuccess: (result) => {
          setConfirm(null)
          if (confirm === 'rollback') navigate(`/profiles/${result.id}`)
        },
        onError: () => setConfirm(null),
      })
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <Header batch={b} />

      {(action.error || remove.error || update.error) && (
        <Alert>{errorMessage(t, action.error ?? remove.error ?? update.error)}</Alert>
      )}

      {draft && (
        <>
          <p className="text-sm text-muted-foreground">{t('profiles.draftHint')}</p>
          <div className="flex flex-wrap items-start gap-2">
            <AiRefill batchId={id} />
          </div>
          <DraftTable items={b.items} saving={update.isPending} onSave={(itemId, body) => update.mutate({ itemId, body })} />
          <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-2 border-t bg-background py-3">
            <Button variant="ghost" onClick={() => setConfirm('delete')} disabled={busy}>
              <Trash2 />
              {t('profiles.deleteDraft')}
            </Button>
            <div className="flex items-center gap-3">
              {b.problems_count > 0 && <span className="text-sm text-destructive">{t('profiles.problemsLeft', { count: b.problems_count })}</span>}
              <Button disabled={b.problems_count > 0 || changing.length === 0 || busy} onClick={() => setConfirm('apply')}>
                {t('profiles.apply', { count: changing.length })}
              </Button>
            </div>
          </div>
        </>
      )}

      {!draft && (
        <>
          <div className="flex flex-col gap-2">
            <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={progress(b)} aria-valuemin={0} aria-valuemax={100}>
              <div className="h-full bg-primary transition-all" style={{ width: `${progress(b)}%` }} />
            </div>
            <p className="text-sm text-muted-foreground">
              {t('profiles.counts', { done: b.done, failed: b.failed, skipped: b.skipped, pending: b.pending, total: b.total })}
              {b.warnings > 0 && ` · ${t('profiles.warnings', { count: b.warnings })}`}
            </p>
            {b.status === 'applying' && <p className="text-xs text-muted-foreground">{t('profiles.pacing')}</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            {b.status === 'applying' && (
              <Button variant="outline" onClick={() => setConfirm('cancel')} disabled={busy}>
                <Square />
                {t('profiles.cancel')}
              </Button>
            )}
            {b.can_rollback && (
              <Button variant="outline" onClick={() => setConfirm('rollback')} disabled={busy}>
                <RotateCcw />
                {t('profiles.rollback')}
              </Button>
            )}
          </div>
          <ResultTable items={b.items} />
        </>
      )}

      <Dialog open={confirm !== null} onOpenChange={(open) => !open && setConfirm(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{confirm && t(`profiles.confirm.${confirm}.title`, { count: confirm === 'apply' ? changing.length : b.done })}</DialogTitle>
            <DialogDescription>{confirm && t(`profiles.confirm.${confirm}.text`)}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)}>
              {t('common.cancel')}
            </Button>
            <Button variant={confirm === 'apply' || confirm === 'rollback' ? 'default' : 'destructive'} disabled={busy} onClick={run}>
              {busy && <Loader2 className="animate-spin" />}
              {confirm && t(`profiles.confirm.${confirm}.button`)}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
