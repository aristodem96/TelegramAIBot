import { useTranslation } from 'react-i18next'

import { formatNumber } from '@/lib/format'

import type { ActionAmounts, ActionKind, IncidentKind } from './queries'

/** The order is fixed: it is the stacking order, the legend order and the colour slots (a filter never repaints a series). */
export const ACTIONS: ActionKind[] = ['message', 'comment', 'direct', 'join', 'leave', 'dialog', 'reply']
export const ACTION_COLOR: Record<ActionKind, string> = {
  message: 'var(--viz-message)',
  comment: 'var(--viz-comment)',
  direct: 'var(--viz-direct)',
  join: 'var(--viz-join)',
  leave: 'var(--viz-leave)',
  dialog: 'var(--viz-dialog)',
  reply: 'var(--viz-reply)',
}

export const INCIDENTS: IncidentKind[] = ['flood_wait', 'peer_flood', 'spam_limited', 'spam_blocked', 'dead', 'frozen']
/** An incident is told apart by its shape, not by colour; all of them are in the "failed" red. */
export const INCIDENT_GLYPH: Record<IncidentKind, string> = {
  flood_wait: '▲',
  peer_flood: '◆',
  spam_limited: '■',
  spam_blocked: '✖',
  dead: '●',
  frozen: '❄',
}

export function Swatch({ action }: { action: ActionKind }) {
  return <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-[3px]" style={{ background: ACTION_COLOR[action] }} aria-hidden />
}

export function Glyph({ kind }: { kind: IncidentKind }) {
  return (
    <span className="inline-block w-3 text-center leading-none" style={{ color: 'var(--viz-failed)' }} aria-hidden>
      {INCIDENT_GLYPH[kind]}
    </span>
  )
}

export function ActionLegend() {
  const { t } = useTranslation()
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label={t('analytics.chart.legend')}>
      {ACTIONS.map((a) => (
        <li key={a} className="flex items-center gap-1.5">
          <Swatch action={a} />
          {t(`analytics.limits.action.${a}`)}
        </li>
      ))}
    </ul>
  )
}

export function IncidentLegend() {
  const { t } = useTranslation()
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label={t('analytics.limits.incidentLegend')}>
      {INCIDENTS.map((k) => (
        <li key={k} className="flex items-center gap-1.5">
          <Glyph kind={k} />
          {t(`analytics.limits.kind.${k}`)}
        </li>
      ))}
    </ul>
  )
}

/** "Posts 12 · Comments 3": only what happened; the words carry the identity, the dot repeats the colour of the chart. */
export function Amounts({ amounts }: { amounts: ActionAmounts }) {
  const { t } = useTranslation()
  const shown = ACTIONS.filter((a) => amounts[a] > 0)
  if (!shown.length) return <span className="text-muted-foreground">—</span>
  return (
    <span className="flex flex-col gap-0.5">
      {shown.map((a) => (
        <span key={a} className="flex items-center gap-1.5 whitespace-nowrap">
          <Swatch action={a} />
          <span className="text-muted-foreground">{t(`analytics.limits.action.${a}`)}</span>
          <span className="font-medium tabular-nums">{formatNumber(amounts[a])}</span>
        </span>
      ))}
    </span>
  )
}
