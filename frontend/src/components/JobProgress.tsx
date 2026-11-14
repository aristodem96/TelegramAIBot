import { CheckCircle2, TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { JobOutcome } from '@/lib/jobs'
import { cn } from '@/lib/utils'

type Props = {
  running: boolean
  finished: number
  total: number
  outcome: JobOutcome | null
  /** What is being done, as a verb phrase: "Checking @SpamBot…". */
  label: string
  /** What to say when it is over without a problem. */
  doneText: string
  /** A line of explanation while it runs, e.g. why it is slow on purpose. */
  hint?: string
  className?: string
}

/** The wait for background work, made visible: a bar that runs while one thing is done, a filled bar with "3 of 7" when
 *  there are several, then the result. Nothing for the user to reload or to guess. */
export function JobProgress({ running, finished, total, outcome, label, doneText, hint, className }: Props) {
  const { t } = useTranslation()
  if (running) {
    const several = total > 1
    return (
      <div className={cn('flex flex-col gap-1.5', className)} role="status" aria-live="polite">
        <p className="text-sm text-muted-foreground">
          {label}
          {several && <span className="ml-1 tabular-nums">{t('jobs.progress', { done: finished, total })}</span>}
        </p>
        <div
          className="h-1.5 overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={several ? total : undefined}
          aria-valuenow={several ? finished : undefined}
        >
          {several ? (
            <div className="h-full rounded-full bg-primary transition-all duration-500" style={{ width: `${Math.max((finished / total) * 100, 4)}%` }} />
          ) : (
            <div className="bar-run h-full w-1/3 rounded-full bg-primary" />
          )}
        </div>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
    )
  }
  if (!outcome) return null
  if (outcome.timedOut) return <p role="status" className="text-sm text-muted-foreground">{t('jobs.timedOut')}</p>
  if (outcome.failed.length > 0) {
    const reason = outcome.failed[0].replace(/^failed\s*/, '')
    return (
      <p role="alert" className={cn('flex items-start gap-1.5 text-sm text-destructive', className)}>
        <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
        <span>
          {outcome.total > 1 ? t('jobs.failedSome', { failed: outcome.failed.length, total: outcome.total }) : t('jobs.failed')}
          {reason ? ` (${t(`jobs.reasons.${reason}`, { defaultValue: reason })})` : ''}
        </span>
      </p>
    )
  }
  return (
    <p role="status" className={cn('flex items-center gap-1.5 text-sm text-primary', className)}>
      <CheckCircle2 className="size-4 shrink-0" aria-hidden />
      {doneText}
    </p>
  )
}

/** A run of unknown length: a thin bar that moves, with what is being done. For a request the user waits for. */
export function BusyBar({ label, className }: { label: string; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-1.5', className)} role="status" aria-live="polite">
      <p className="text-sm text-muted-foreground">{label}</p>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label={label}>
        <div className="bar-run h-full w-1/3 rounded-full bg-primary" />
      </div>
    </div>
  )
}
