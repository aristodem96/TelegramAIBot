import { Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'

import { ControlButtons } from './ControlButtons'
import { useGroups } from './queries'
import { hoursLabel, statusVariant } from './state'

const PAGE = 20

/** Interaction groups: accounts that chat with each other, react and browse (ADR-020). */
export function InteractionPage() {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)
  const groups = useGroups(PAGE, page * PAGE)
  const total = groups.data?.total ?? 0
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-2xl">
          <h1 className="text-2xl font-semibold">{t('nav.interaction')}</h1>
          <p className="text-sm text-muted-foreground">{t('interaction.intro')}</p>
        </div>
        <Button asChild>
          <Link to="/interaction/new">
            <Plus />
            {t('interaction.new')}
          </Link>
        </Button>
      </div>
      {groups.error && <Alert>{errorMessage(t, groups.error)}</Alert>}
      {groups.isPending ? (
        <Loader2 className="size-5 animate-spin" aria-label={t('common.loading')} />
      ) : total === 0 ? (
        <p className="text-sm text-muted-foreground">{t('interaction.empty')}</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {groups.data?.items.map((g) => (
            <li key={g.id}>
              <Card className="flex flex-col gap-3 p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Link to={`/interaction/${g.id}`} className="font-medium underline-offset-2 hover:underline">
                    {g.name}
                  </Link>
                  <Badge variant={statusVariant[g.status]}>{t(`interaction.status.${g.status}`)}</Badge>
                  <Badge variant="muted">{t(`interaction.intensities.${g.intensity}`)}</Badge>
                  {g.status === 'active' && !g.working_now && <Badge variant="muted">{t('interaction.outsideHours')}</Badge>}
                </div>
                <p className="text-sm text-muted-foreground">
                  {t('interaction.members', { active: g.members_active, total: g.members_total })} ·{' '}
                  {hoursLabel(g.active_from_hour, g.active_to_hour, t('interaction.roundTheClock'))} {g.timezone} ·{' '}
                  {t('interaction.messages24h', { count: g.messages_24h })} · {t('interaction.dialogsOpen', { count: g.dialogs_active })}
                </p>
                {!g.pair_actions && g.members_total > 0 && <p className="text-xs text-amber-700 dark:text-amber-300">{t('interaction.needTwo')}</p>}
                <ControlButtons id={g.id} status={g.status} started={g.started_at !== null} />
              </Card>
            </li>
          ))}
        </ul>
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
    </div>
  )
}
