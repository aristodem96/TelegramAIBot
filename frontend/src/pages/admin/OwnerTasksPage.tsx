import { Loader2, OctagonX, Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { formatDateTime } from '@/lib/format'

import { useOwnerTasks, useStopAll, type OwnerRun, type OwnerTask } from './ownerTasks'

export const TASK_STATUS_VARIANT = { active: 'success', paused: 'warning', stopped: 'muted', done: 'default' } as const

export function RunCounts({ run }: { run: OwnerRun | null | undefined }) {
  const { t } = useTranslation()
  if (!run) return <span className="text-muted-foreground">—</span>
  const c = run.counts ?? {}
  const queued = (c.waiting ?? 0) + (c.pending ?? 0) + (c.retry ?? 0)
  return (
    <span className="flex flex-wrap gap-1">
      <Badge variant="success">{t('admin.tasks.count.sent', { n: c.sent ?? 0 })}</Badge>
      {queued > 0 && <Badge>{t('admin.tasks.count.queued', { n: queued })}</Badge>}
      {(c.failed ?? 0) > 0 && <Badge variant="danger">{t('admin.tasks.count.failed', { n: c.failed })}</Badge>}
      {(c.skipped ?? 0) > 0 && <Badge variant="muted">{t('admin.tasks.count.skipped', { n: c.skipped })}</Badge>}
    </span>
  )
}

export function scheduleText(t: (key: string, o?: Record<string, unknown>) => string, task: OwnerTask): string {
  if (task.schedule_kind === 'daily') return t('admin.tasks.schedule.dailyAt', { time: task.daily_time })
  if (task.schedule_kind === 'interval') {
    const every = t('admin.tasks.schedule.everyMinutes', { n: task.interval_minutes })
    return task.window_from != null ? `${every}, ${task.window_from}:00–${task.window_to}:00` : every
  }
  return task.start_at ? t('admin.tasks.schedule.onceAt', { at: formatDateTime(task.start_at) }) : t('admin.tasks.schedule.onceNow')
}

/** The owner's menu item: tasks every connected account of every user does first (ADR-036). */
export function OwnerTasksPage() {
  const { t } = useTranslation()
  const tasks = useOwnerTasks()
  const stopAll = useStopAll()
  const rows = tasks.data ?? []
  const running = rows.some((r) => r.status === 'active' || r.status === 'paused')
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-2xl text-sm text-muted-foreground">{t('admin.tasks.hint')}</p>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="destructive"
            disabled={!running || stopAll.isPending}
            onClick={() => window.confirm(t('admin.tasks.stopAllConfirm')) && stopAll.mutate()}
          >
            <OctagonX /> {t('admin.tasks.stopAll')}
          </Button>
          <Button asChild>
            <Link to="/admin/tasks/new">
              <Plus /> {t('admin.tasks.new')}
            </Link>
          </Button>
        </div>
      </div>
      {stopAll.data && <Alert variant="info">{t('admin.tasks.stoppedAll', { tasks: stopAll.data.tasks, items: stopAll.data.items })}</Alert>}
      {(tasks.error || stopAll.error) && <Alert>{errorMessage(t, tasks.error ?? stopAll.error)}</Alert>}
      {tasks.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.tasks.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.title')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.target')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.scheduleTitle')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.lastRun')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.nextRun')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.tasks.status')}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((task) => (
                <tr key={task.id}>
                  <td className="px-3 py-2 font-medium">
                    <Link className="hover:underline" to={`/admin/tasks/${task.id}`}>
                      {task.title}
                    </Link>
                  </td>
                  <td className="px-3 py-2">
                    <span className="block text-xs text-muted-foreground">{t(`admin.tasks.targetKind.${task.target_kind}`)}</span>
                    <span className="font-mono text-xs">{task.target}</span>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{scheduleText(t, task)}</td>
                  <td className="px-3 py-2">
                    <RunCounts run={task.last_run} />
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{formatDateTime(task.next_run_at)}</td>
                  <td className="px-3 py-2">
                    <Badge variant={TASK_STATUS_VARIANT[task.status]}>{t(`admin.tasks.statuses.${task.status}`)}</Badge>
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
