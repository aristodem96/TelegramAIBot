import { Loader2, Theater, UserMinus, UserPlus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { AccountPicker } from '@/components/AccountPicker'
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
import { formatDateTime, formatRelative } from '@/lib/format'

import { PersonaDialog } from './PersonaDialog'
import { useAddMembers, useRemoveMember, type GroupDetail, type Member } from './queries'
import { REASON_STEPS, lastStepTone, memberState } from './state'

const VARIANT = {
  active: 'success',
  left: 'muted',
  memberPaused: 'warning',
  accountPaused: 'warning',
  accountDead: 'danger',
  accountOff: 'muted',
} as const

function AddDialog({ group, open, onOpenChange }: { group: GroupDetail; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t } = useTranslation()
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const add = useAddMembers(group.id)
  // Members that left can be brought back, so only the ones taking part now are hidden.
  const inGroup = new Set(group.members.filter((m) => m.status === 'active').map((m) => m.account_id))
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('interaction.addMembers')}</DialogTitle>
          <DialogDescription>{t('interaction.addMembersHint')}</DialogDescription>
        </DialogHeader>
        <AccountPicker value={picked} onChange={setPicked} exclude={inGroup} />
        {add.error && <Alert>{errorMessage(t, add.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button
            disabled={picked.size === 0 || add.isPending}
            onClick={() =>
              add.mutate([...picked], {
                onSuccess: () => {
                  setPicked(new Set())
                  onOpenChange(false)
                },
              })
            }
          >
            {add.isPending && <Loader2 className="animate-spin" />}
            {t('interaction.add', { count: picked.size })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** What the AI picked for browsing by the persona (ADR-037): own chats and topics, or why it browses at random. */
function BrowsePicks({ m }: { m: Member }) {
  const { t } = useTranslation()
  const topics = m.browse_topics.slice(0, 6).join(', ')
  if (m.browse_chats == null) return <span className="text-xs text-muted-foreground">{t('interaction.browse.notPicked')}</span>
  if (m.browse_chats === 0)
    return (
      <span className="text-xs text-amber-700 dark:text-amber-300">
        {t('interaction.browse.noneFits')}{' '}
        <Link to="/joining" className="underline">{t('nav.joining')}</Link>
        {' · '}
        <Link to="/catalog" className="underline">{t('nav.catalog')}</Link>
      </span>
    )
  return (
    <span className="text-xs text-muted-foreground" title={m.browse_topics.join(', ')}>
      {t('interaction.browse.picked', { count: m.browse_chats })}
      {topics && ` · ${topics}`}
    </span>
  )
}

const TONE = {
  normal: 'text-muted-foreground',
  warning: 'text-amber-700 dark:text-amber-300',
  danger: 'text-destructive',
} as const

/** How the member's last step ended: why an account whose time came did not write (or that it did). */
function LastStep({ m }: { m: Member }) {
  const { t } = useTranslation()
  if (!m.last_step || !m.last_step_at) return null
  const note = m.last_step_note ?? ''
  const what = t(`interaction.lastStep.${m.last_step}`, { partner: note, note, defaultValue: m.last_step })
  const reason = note && REASON_STEPS.has(m.last_step) ? t(`interaction.lastStep.reason.${note}`, { defaultValue: note }) : ''
  return (
    <span className={`text-xs ${TONE[lastStepTone(m.last_step, m.last_step_note)]}`}>
      {t('interaction.lastStep.label', {
        time: formatDateTime(m.last_step_at),
        what: reason ? t('interaction.lastStep.because', { what, reason }) : what,
      })}
    </span>
  )
}

type Limits = { messages: number; dialogs: number }

function Row({ m, browse, limits, onPersona, onRemove }: { m: Member; browse: boolean; limits: Limits; onPersona: () => void; onRemove: () => void }) {
  const { t } = useTranslation()
  const state = memberState(m)
  return (
    <li className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:gap-4">
      <div className="min-w-0 sm:w-1/4">
        <p className="truncate font-medium">{m.account_name}</p>
        {m.account_username && <p className="truncate text-xs text-muted-foreground">@{m.account_username}</p>}
      </div>
      <div className="flex min-w-0 flex-1 flex-col items-start gap-1 text-sm">
        <Badge variant={VARIANT[state.key]}>
          {t(`interaction.member.${state.key}`)}
          {state.until && ` · ${formatRelative(state.until)}`}
        </Badge>
        {state.key === 'left' && m.left_reason && (
          <span className="text-xs text-muted-foreground">{t(`interaction.leftReason.${m.left_reason}`, { defaultValue: m.left_reason })}</span>
        )}
        {state.key === 'active' && (
          <span className="text-xs text-muted-foreground">
            {m.next_action_at ? t('interaction.nextAction', { time: formatDateTime(m.next_action_at) }) : t('interaction.noNextAction')}
          </span>
        )}
        <LastStep m={m} />
        <span className="text-xs text-muted-foreground">
          {t('interaction.sent24hOf', { count: m.sent_24h, max: limits.messages })} ·{' '}
          {t('interaction.startedOf', { count: m.dialogs_started_24h, max: limits.dialogs })} · {t('interaction.dialogsOpen', { count: m.active_dialogs })}
        </span>
        {(m.sent_24h >= limits.messages || m.dialogs_started_24h >= limits.dialogs) && (
          <span className="text-xs text-amber-700 dark:text-amber-300">
            {m.sent_24h >= limits.messages ? t('interaction.messagesLimitReached') : t('interaction.dialogsLimitReached')}
          </span>
        )}
        {browse && <BrowsePicks m={m} />}
      </div>
      <div className="flex gap-2">
        <Button variant="outline" size="sm" onClick={onPersona}>
          <Theater />
          {t('interaction.persona.button')}
          {!m.has_persona && <span className="size-1.5 rounded-full bg-amber-500" title={t('interaction.persona.none')} />}
        </Button>
        <Button variant="ghost" size="icon" className="size-8" onClick={onRemove}>
          <UserMinus />
          <span className="sr-only">{t('interaction.removeMember', { name: m.account_name })}</span>
        </Button>
      </div>
    </li>
  )
}

/** Accounts of the group: why each one acts or not, their persona, adding and removing. */
export function MembersCard({ group }: { group: GroupDetail }) {
  const { t } = useTranslation()
  const [personaFor, setPersonaFor] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Member | null>(null)
  const remove = useRemoveMember(group.id)
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{t('interaction.membersTitle', { count: group.members.length })}</CardTitle>
          <CardDescription>
            {group.pair_actions ? t('interaction.membersHint') : <span className="text-amber-700 dark:text-amber-300">{t('interaction.needTwoWhy')}</span>}
          </CardDescription>
        </div>
        <Button variant="outline" size="sm" onClick={() => setAdding(true)}>
          <UserPlus />
          {t('interaction.addMembers')}
        </Button>
      </CardHeader>
      <CardContent>
        {group.members.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('interaction.noMembers')}</p>
        ) : (
          <ul className="divide-y">
            {group.members.map((m) => (
              <Row key={m.account_id} m={m} browse={group.browse_enabled} limits={{ messages: group.max_messages_per_day, dialogs: group.max_new_dialogs_per_day }} onPersona={() => setPersonaFor(m.account_id)} onRemove={() => setRemoving(m)} />
            ))}
          </ul>
        )}
      </CardContent>

      <AddDialog group={group} open={adding} onOpenChange={setAdding} />
      {personaFor !== null && <PersonaDialog accountId={personaFor} open onOpenChange={(open) => !open && setPersonaFor(null)} />}
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('interaction.removeTitle', { name: removing?.account_name ?? '' })}</DialogTitle>
            <DialogDescription>{t('interaction.removeText')}</DialogDescription>
          </DialogHeader>
          {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setRemoving(null)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              disabled={remove.isPending}
              onClick={() => removing && remove.mutate(removing.account_id, { onSuccess: () => setRemoving(null) })}
            >
              {t('interaction.remove')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}
