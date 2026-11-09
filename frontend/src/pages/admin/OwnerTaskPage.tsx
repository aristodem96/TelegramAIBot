import { ExternalLink, Loader2, Pause, Pencil, Play, Square, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { RunCounts, scheduleText, TASK_STATUS_VARIANT } from './OwnerTasksPage'
import { useOwnerTask, useOwnerTaskActions, useRunItems, type OwnerExecutors, type OwnerItemStatus, type OwnerTaskDetail } from './ownerTasks'

const ITEM_VARIANT = { waiting: 'muted', pending: 'default', retry: 'warning', sent: 'success', failed: 'danger', skipped: 'muted' } as const
const ITEM_STATUSES: OwnerItemStatus[] = ['sent', 'pending', 'retry', 'waiting', 'failed', 'skipped']

function executorsText(t: (key: string, o?: Record<string, unknown>) => string, ex: Partial<OwnerExecutors>): string {
  if (ex.mode === 'accounts') return t('admin.tasks.executors.accounts', { ids: (ex.account_ids ?? []).join(', ') })
  if (ex.mode !== 'filter') return t('admin.tasks.executors.all')
  const parts = [
    ex.plan_codes?.length ? t('admin.tasks.executors.plans', { list: ex.plan_codes.join(', ') }) : '',
    ex.premium != null ? (ex.premium ? t('admin.tasks.form.premiumYes') : t('admin.tasks.form.premiumNo')) : '',
    ex.countries?.length ? t('admin.tasks.executors.countries', { list: ex.countries.join(', ') }) : '',
    ex.user_ids?.length ? t('admin.tasks.executors.users', { ids: ex.user_ids.join(', ') }) : '',
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : t('admin.tasks.executors.all')
}

function Info({ task }: { task: OwnerTaskDetail }) {
  const { t } = useTranslation()
  const rows: [string, string][] = [
    [t('admin.tasks.target'), `${t(`admin.tasks.targetKind.${task.target_kind}`)}: ${task.target}${task.target_kind !== 'user' && !task.auto_join ? ` (${t('admin.tasks.noJoin')})` : ''}`],
    [t('admin.tasks.form.executorsTitle'), executorsText(t, task.executors as Partial<OwnerExecutors>)],
    [
      t('admin.tasks.form.contentTitle'),
      task.content_kind === 'post'
        ? t('admin.tasks.postNumber', { id: task.post_id ?? '—' })
        : [task.ai_task, task.ai_tone, task.ai_language, task.ai_length && t(`admin.tasks.form.lengths.${task.ai_length}`)].filter(Boolean).join(' · '),
    ],
    [t('admin.tasks.scheduleTitle'), `${scheduleText(t, task)} · ${t('admin.tasks.delayValue', { from: task.delay_min, to: task.delay_max })}`],
    [t('admin.tasks.nextRun'), formatDateTime(task.next_run_at)],
  ]
  return (
    <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[12rem_1fr]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="break-words whitespace-pre-line">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

function Items({ taskId, runId }: { taskId: number; runId: number }) {
  const { t } = useTranslation()
  const [status, setStatus] = useState<OwnerItemStatus | ''>('')
  const items = useRunItems(taskId, runId, status)
  const rows = items.data ?? []
  return (
    <div className="flex flex-col gap-2">
      <div className="w-48">
        <Select aria-label={t('admin.tasks.status')} value={status} onChange={(e) => setStatus(e.target.value as OwnerItemStatus | '')}>
          <option value="">{t('admin.tasks.allStatuses')}</option>
          {ITEM_STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`admin.tasks.itemStatuses.${s}`)}
            </option>
          ))}
        </Select>
      </div>
      {items.error && <Alert>{errorMessage(t, items.error)}</Alert>}
      {items.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.tasks.noItems')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.account')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.status')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.text')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.when')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.result')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((item) => (
                <tr key={item.id} className="align-top">
                  <td className="px-3 py-2">
                    <Link className="hover:underline" to={`/admin/moderation/accounts/${item.account_id}`}>
                      {item.account_name}
                    </Link>
                    <span className="block text-xs text-muted-foreground">{item.user_email ?? `#${item.user_id}`}</span>
                  </td>
                  <td className="px-3 py-2">
                    <Badge variant={ITEM_VARIANT[item.status]}>{t(`admin.tasks.itemStatuses.${item.status}`)}</Badge>
                    {item.joined && <span className="mt-1 block text-xs text-muted-foreground">{t('admin.tasks.joined')}</span>}
                  </td>
                  <td className="max-w-md px-3 py-2">
                    <span className="line-clamp-3 whitespace-pre-line" title={item.text ?? ''}>
                      {item.text ?? '—'}
                    </span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{formatDateTime(item.sent_at ?? item.scheduled_at)}</td>
                  <td className="px-3 py-2">
                    {item.message_link ? (
                      <a className="inline-flex items-center gap-1 text-primary hover:underline" href={item.message_link} target="_blank" rel="noreferrer">
                        {t('admin.tasks.open')} <ExternalLink className="size-3" />
                      </a>
                    ) : item.error_code ? (
                      <span className="text-xs">
                        <span className="font-mono">{item.error_code}</span>
                        {item.error_text && <span className="block text-muted-foreground">{item.error_text}</span>}
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export function OwnerTaskPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const taskId = Number(useParams().id)
  const task = useOwnerTask(taskId)
  const { act, remove } = useOwnerTaskActions(taskId)
  const [runId, setRunId] = useState<number | null>(null)
  if (task.isPending) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  if (!task.data) return <Alert>{errorMessage(t, task.error)}</Alert>
  const data = task.data
  const runs = data.runs ?? []
  const current = runId ?? runs[0]?.id ?? null
  const open = data.status === 'active' || data.status === 'paused'
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Link className="text-sm text-muted-foreground hover:underline" to="/admin/tasks">
            {t('admin.tabs.tasks')}
          </Link>
          <span className="text-muted-foreground">/</span>
          <h2 className="text-lg font-semibold">{data.title}</h2>
          <Badge variant={TASK_STATUS_VARIANT[data.status]}>{t(`admin.tasks.statuses.${data.status}`)}</Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          {open && (
            <Button variant="outline" asChild>
              <Link to={`/admin/tasks/${taskId}/edit`}>
                <Pencil /> {t('admin.tasks.editShort')}
              </Link>
            </Button>
          )}
          {data.status === 'active' && (
            <Button variant="outline" disabled={act.isPending} onClick={() => act.mutate('pause')}>
              <Pause /> {t('admin.tasks.pause')}
            </Button>
          )}
          {data.status === 'paused' && (
            <Button variant="outline" disabled={act.isPending} onClick={() => act.mutate('resume')}>
              <Play /> {t('admin.tasks.resume')}
            </Button>
          )}
          {open && (
            <Button variant="destructive" disabled={act.isPending} onClick={() => window.confirm(t('admin.tasks.stopConfirm')) && act.mutate('stop')}>
              <Square /> {t('admin.tasks.stop')}
            </Button>
          )}
          {!open && (
            <Button
              variant="ghost"
              disabled={remove.isPending}
              onClick={() => window.confirm(t('admin.tasks.deleteConfirm')) && remove.mutate(undefined, { onSuccess: () => navigate('/admin/tasks') })}
            >
              <Trash2 /> {t('admin.tasks.delete')}
            </Button>
          )}
        </div>
      </div>
      {(act.error || remove.error) && <Alert>{errorMessage(t, act.error ?? remove.error)}</Alert>}
      <Card>
        <CardContent className="pt-6">
          <Info task={data} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t('admin.tasks.runs')}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {runs.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('admin.tasks.noRuns')}</p>
          ) : (
            <>
              <div className="flex flex-col gap-1">
                {runs.map((run) => (
                  <button
                    key={run.id}
                    type="button"
                    onClick={() => setRunId(run.id)}
                    className={`flex flex-wrap items-center gap-3 rounded-md px-2 py-1.5 text-left text-sm ${run.id === current ? 'bg-accent' : 'hover:bg-accent/50'}`}
                  >
                    <span className="whitespace-nowrap">{formatDateTime(run.started_at)}</span>
                    <Badge variant="muted">{t(`admin.tasks.runStatuses.${run.status}`)}</Badge>
                    <RunCounts run={run} />
                    {run.error && <span className="text-xs text-destructive">{run.error}</span>}
                  </button>
                ))}
              </div>
              {current !== null && <Items key={current} taskId={taskId} runId={current} />}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
