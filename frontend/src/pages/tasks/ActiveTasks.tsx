import { Compass, Crown, FileUp, FolderPlus, Loader2, Megaphone, UserCog, UserPlus, Workflow, type LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Badge } from '@/components/ui/badge'
import { formatDateTime, formatRelative } from '@/lib/format'
import { Section } from '@/pages/analytics/common'

import { useActiveTasks, type ActiveTask } from './queries'

const ICON: Record<ActiveTask['kind'], LucideIcon> = {
  search: Compass,
  collection: FolderPlus,
  join: UserPlus,
  campaign: Megaphone,
  profile: UserCog,
  import: FileUp,
  interaction: Workflow,
  premium: Crown,
}

function Row({ task }: { task: ActiveTask }) {
  const { t } = useTranslation()
  const Icon = ICON[task.kind]
  const hasProgress = task.total != null && task.total > 0
  const percent = hasProgress ? Math.min(100, Math.round(((task.done ?? 0) / (task.total ?? 1)) * 100)) : 0
  // Working steadily (a campaign, a warming group) or waiting for the user (a purchase to pay or confirm) is not "in progress"
  const waiting = ['active', 'ready', 'verification'].includes(task.state)
  const running = !waiting
  return (
    <li className="flex flex-col gap-1.5 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="text-xs font-medium text-muted-foreground uppercase">{t(`dashboard.tasks.kind.${task.kind}`)}</span>
        <Link to={task.to} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline">
          {task.title}
        </Link>
        <Badge variant={running ? 'warning' : task.state === 'active' ? 'success' : 'default'}>
          {running && <Loader2 className="size-3 animate-spin" aria-hidden />}
          {t(`dashboard.tasks.state.${task.state}`)}
        </Badge>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pl-6 text-xs text-muted-foreground">
        {task.stage && <span>{t(`discovery.stages.${task.stage}`, { defaultValue: task.stage })}</span>}
        {hasProgress && (
          <span className="tabular-nums">{t('dashboard.tasks.progress', { done: task.done ?? 0, total: task.total })}</span>
        )}
        {task.next_at && <span>{t('dashboard.tasks.next', { time: formatDateTime(task.next_at) })}</span>}
        <span>{t('dashboard.tasks.started', { time: formatRelative(task.started_at) })}</span>
      </div>
      {hasProgress && (
        <div className="ml-6 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full bg-primary transition-all" style={{ width: `${percent}%` }} />
        </div>
      )}
    </li>
  )
}

/** Everything of the user that is being done right now, in one place (the dashboard). */
export function ActiveTasks() {
  const { t } = useTranslation()
  const tasks = useActiveTasks()
  const items = tasks.data ?? []
  return (
    <Section title={t('dashboard.tasks.title')} hint={t('dashboard.tasks.hint')}>
      {tasks.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('dashboard.tasks.empty')}</p>
      ) : (
        <ul className="flex flex-col divide-y">
          {items.map((task) => (
            <Row key={`${task.kind}:${task.id}`} task={task} />
          ))}
        </ul>
      )}
    </Section>
  )
}
