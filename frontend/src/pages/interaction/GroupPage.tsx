import { Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { formatDateTime } from '@/lib/format'

import { ControlButtons } from './ControlButtons'
import { DialogsCard } from './DialogsCard'
import { GroupFields } from './GroupFields'
import { MembersCard } from './MembersCard'
import { useDeleteGroup, useGroup, useUpdateGroup, type GroupDetail } from './queries'
import { formFromGroup, formProblems, hoursLabel, statusVariant, toFields, type GroupForm } from './state'

function SettingsCard({ group }: { group: GroupDetail }) {
  const { t } = useTranslation()
  const [form, setForm] = useState<GroupForm>(() => formFromGroup(group))
  const update = useUpdateGroup(group.id)
  const dirty = JSON.stringify(form) !== JSON.stringify(formFromGroup(group))
  const valid = formProblems(form).length === 0
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('interaction.settings')}</CardTitle>
        <CardDescription>{t('interaction.settingsHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <GroupFields form={form} onChange={(patch) => setForm({ ...form, ...patch })} />
        {update.error && <Alert>{errorMessage(t, update.error)}</Alert>}
        {update.isSuccess && !dirty && (
          <p role="status" className="text-sm text-primary">
            {t('interaction.saved')}
          </p>
        )}
        <div>
          <Button disabled={!dirty || !valid || update.isPending} onClick={() => update.mutate(toFields(form))}>
            {update.isPending && <Loader2 className="animate-spin" />}
            {t('common.save')}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** One group: control, why it may be idle, settings, accounts with personas, and the dialog journal. */
export function GroupPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const id = Number(useParams().id)
  const group = useGroup(id)
  const remove = useDeleteGroup()
  const [confirmDelete, setConfirmDelete] = useState(false)

  if (group.isPending) return <Loader2 className="size-5 animate-spin" aria-label={t('common.loading')} />
  if (group.error || !group.data) return <Alert>{errorMessage(t, group.error)}</Alert>
  const g = group.data
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link to="/interaction" className="text-sm text-muted-foreground hover:underline">
          ← {t('interaction.back')}
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{g.name}</h1>
          <Badge variant={statusVariant[g.status]}>{t(`interaction.status.${g.status}`)}</Badge>
          <Badge variant="muted">{t(`interaction.intensities.${g.intensity}`)}</Badge>
        </div>
        <p className="text-sm text-muted-foreground">
          {hoursLabel(g.active_from_hour, g.active_to_hour, t('interaction.roundTheClock'))} {g.timezone} ·{' '}
          {g.ends_at ? t('interaction.until', { time: formatDateTime(g.ends_at) }) : t('interaction.untilStopped')} ·{' '}
          {t('interaction.messages24h', { count: g.messages_24h })}
        </p>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <ControlButtons id={g.id} status={g.status} started={g.started_at !== null} size="default" />
        <Button variant="ghost" onClick={() => setConfirmDelete(true)}>
          <Trash2 />
          {t('interaction.delete')}
        </Button>
      </div>

      {g.status === 'active' && !g.working_now && <Alert variant="info">{t('interaction.outsideHoursText')}</Alert>}
      {g.status === 'active' && !g.pair_actions && <Alert variant="info">{t('interaction.needTwoWhy')}</Alert>}
      {g.status === 'active' && g.members_active === 0 && <Alert>{t('interaction.nobodyWorks')}</Alert>}

      <MembersCard group={g} />
      <DialogsCard group={g} />
      <SettingsCard key={`${g.id}-${g.name}-${g.intensity}-${g.timezone}-${g.language}-${g.ends_at}-${g.active_from_hour}-${g.active_to_hour}`} group={g} />

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('interaction.deleteTitle', { name: g.name })}</DialogTitle>
            <DialogDescription>{g.status === 'active' ? t('interaction.deleteActive') : t('interaction.deleteText')}</DialogDescription>
          </DialogHeader>
          {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDelete(false)}>
              {t('common.cancel')}
            </Button>
            <Button variant="destructive" disabled={remove.isPending || g.status === 'active'} onClick={() => remove.mutate(g.id, { onSuccess: () => navigate('/interaction') })}>
              {t('interaction.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
