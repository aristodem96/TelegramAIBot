import { ChevronDown, ChevronUp, Loader2, Square } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { useCancelTask, useTaskItems, useTasks, type JoinItemStatus, type JoinTask } from './queries'
import { itemStatusVariant, taskProgress } from './state'

const STATUSES: JoinItemStatus[] = ['pending', 'joined', 'already', 'requested', 'failed', 'skipped']
const ITEMS_PAGE = 20

function Items({ task }: { task: JoinTask }) {
  const { t } = useTranslation()
  const [status, setStatus] = useState<JoinItemStatus | ''>('')
  const [page, setPage] = useState(0)
  const items = useTaskItems(task.id, status, ITEMS_PAGE, page * ITEMS_PAGE, task.status === 'active')
  const total = items.data?.total ?? 0
  return (
    <div className="flex flex-col gap-3 border-t pt-3">
      <Select
        aria-label={t('joining.itemStatus')}
        className="sm:w-56"
        value={status}
        onChange={(e) => {
          setStatus(e.target.value as JoinItemStatus | '')
          setPage(0)
        }}
      >
        <option value="">{t('joining.anyStatus')}</option>
        {STATUSES.map((s) => (
          <option key={s} value={s}>
            {t(`joining.status.${s}`)}
          </option>
        ))}
      </Select>
      {items.error && <Alert>{errorMessage(t, items.error)}</Alert>}
      {items.isPending ? (
        <Loader2 className="size-4 animate-spin" />
      ) : (
        <ul className="divide-y text-sm">
          {items.data?.items.map((i) => (
            <li key={i.id} className="flex flex-col gap-1 py-2 sm:flex-row sm:items-start sm:gap-4">
              <div className="min-w-0 sm:w-1/3">
                <p className="truncate font-medium">{i.account_name}</p>
                <p className="text-xs break-all text-muted-foreground">{i.title ? `${i.title} · ${i.link}` : i.link}</p>
              </div>
              <div className="flex min-w-0 flex-1 flex-col items-start gap-1">
                <Badge variant={itemStatusVariant[i.status]}>
                  {t(`joining.status.${i.status}`)}
                  {i.status === 'joined' && i.joined_count > 1 && ` · ${i.joined_count}`}
                </Badge>
                <span className="text-xs text-muted-foreground">
                  {i.status === 'pending'
                    ? t('joining.plannedAt', { time: formatDateTime(i.scheduled_at) })
                    : formatDateTime(i.done_at)}
                </span>
                {i.error_code && (
                  <span className="text-xs text-destructive">
                    {t(`joinErrors.${i.error_code}`, { defaultValue: i.error_text ?? i.error_code })}
                  </span>
                )}
                {i.chats.length > 0 && <span className="text-xs text-muted-foreground">{i.chats.join(', ')}</span>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {total > ITEMS_PAGE && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            {t('common.back')}
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * ITEMS_PAGE >= total} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
    </div>
  )
}

function TaskCard({ task, defaultOpen }: { task: JoinTask; defaultOpen: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(defaultOpen)
  const cancel = useCancelTask()
  const progress = taskProgress(task)
  const counters: [JoinItemStatus, number][] = [
    ['joined', task.joined],
    ['already', task.already],
    ['requested', task.requested],
    ['failed', task.failed],
    ['pending', task.pending],
    ['skipped', task.skipped],
  ]
  return (
    <Card className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-medium">
            {t('joining.task', { id: task.id })}
            <Badge variant={task.status === 'active' ? 'default' : task.status === 'done' ? 'success' : 'muted'}>
              {t(`joining.taskStatus.${task.status}`)}
            </Badge>
            {task.from_catalog && <Badge variant="muted">{t('catalog.fromCatalog')}</Badge>}
          </p>
          <p className="text-xs text-muted-foreground">
            {formatDateTime(task.created_at)} · {t('joining.taskSummary', { accounts: task.accounts_count, links: task.links.length })} ·{' '}
            {t('joining.everySeconds', { count: task.interval_seconds })}
          </p>
        </div>
        <div className="flex gap-2">
          {task.status === 'active' && (
            <Button variant="outline" size="sm" disabled={cancel.isPending} onClick={() => cancel.mutate(task.id)}>
              <Square />
              {t('joining.cancel')}
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            aria-expanded={open}
            aria-label={t('joining.details')}
            onClick={() => setOpen(!open)}
          >
            {open ? <ChevronUp /> : <ChevronDown />}
          </Button>
        </div>
      </div>
      <div
        className="h-2 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-valuenow={progress}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={t('joining.progress')}
      >
        <div className="h-full bg-primary transition-all" style={{ width: `${progress}%` }} />
      </div>
      <div className="flex flex-wrap gap-2">
        {counters
          .filter(([status, n]) => n > 0 || status === 'joined')
          .map(([status, n]) => (
            <Badge key={status} variant={itemStatusVariant[status]}>
              {t(`joining.status.${status}`)}: {n}
            </Badge>
          ))}
      </div>
      {cancel.error && <Alert>{errorMessage(t, cancel.error)}</Alert>}
      {open && <Items task={task} />}
    </Card>
  )
}

const PAGE = 10

export function Tasks() {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)
  const tasks = useTasks(PAGE, page * PAGE)
  const total = tasks.data?.total ?? 0
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold">{t('joining.tasks')}</h2>
      {tasks.error && <Alert>{errorMessage(t, tasks.error)}</Alert>}
      {tasks.isPending ? (
        <Loader2 className="size-4 animate-spin" />
      ) : tasks.data && tasks.data.items.length === 0 ? (
        <Card className="p-8 text-center text-sm text-muted-foreground">{t('joining.noTasks')}</Card>
      ) : (
        tasks.data?.items.map((task, i) => (
          <TaskCard key={task.id} task={task} defaultOpen={page === 0 && i === 0 && task.status === 'active'} />
        ))
      )}
      {total > PAGE && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            {t('common.back')}
          </Button>
          <Button variant="outline" size="sm" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
            {t('common.next')}
          </Button>
        </div>
      )}
    </section>
  )
}
