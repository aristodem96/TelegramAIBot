import { ChevronDown, ChevronUp, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { useDialog, useDialogs, type Dialog, type GroupDetail } from './queries'

const PAGE = 10

function Lines({ dialog }: { dialog: Dialog }) {
  const { t } = useTranslation()
  const lines = useDialog(dialog.id, true)
  if (lines.isPending) return <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
  if (lines.error) return <Alert>{errorMessage(t, lines.error)}</Alert>
  return (
    <ul className="flex flex-col gap-2 border-t pt-3">
      {lines.data?.messages.map((m) => {
        const mine = m.sender_account_id === dialog.account_a_id
        return (
          <li key={m.id} className={`flex flex-col gap-0.5 ${mine ? 'items-start' : 'items-end'}`}>
            <span className="text-xs text-muted-foreground">
              {m.sender_name} · {formatDateTime(m.created_at)}
              {m.ai_tokens > 0 && ` · ${t('interaction.tokens', { count: m.ai_tokens })}`}
            </span>
            <span className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm break-words whitespace-pre-wrap ${mine ? 'bg-muted' : 'bg-primary/10'}`}>{m.text}</span>
          </li>
        )
      })}
    </ul>
  )
}

/** The journal: dialogs of the group with the lines the AI wrote for each account. */
export function DialogsCard({ group }: { group: GroupDetail }) {
  const { t } = useTranslation()
  const [account, setAccount] = useState('')
  const [status, setStatus] = useState<'active' | 'closed' | ''>('')
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<number | null>(null)
  const dialogs = useDialogs(group.id, account ? Number(account) : null, status, PAGE, page * PAGE)
  const total = dialogs.data?.total ?? 0
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{t('interaction.journal')}</CardTitle>
          <CardDescription>{t('interaction.journalHint')}</CardDescription>
        </div>
        <div className="flex flex-wrap gap-2">
          <Select aria-label={t('interaction.journalAccount')} className="w-44" value={account} onChange={(e) => { setAccount(e.target.value); setPage(0) }}>
            <option value="">{t('interaction.journalAnyAccount')}</option>
            {group.members.map((m) => (
              <option key={m.account_id} value={m.account_id}>
                {m.account_name}
              </option>
            ))}
          </Select>
          <Select aria-label={t('interaction.journalStatus')} className="w-40" value={status} onChange={(e) => { setStatus(e.target.value as typeof status); setPage(0) }}>
            <option value="">{t('interaction.journalAnyStatus')}</option>
            <option value="active">{t('interaction.dialogStatus.active')}</option>
            <option value="closed">{t('interaction.dialogStatus.closed')}</option>
          </Select>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {dialogs.error && <Alert>{errorMessage(t, dialogs.error)}</Alert>}
        {dialogs.isPending ? (
          <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
        ) : total === 0 ? (
          <p className="text-sm text-muted-foreground">{t('interaction.journalEmpty')}</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {dialogs.data?.items.map((d) => {
              const expanded = open === d.id
              return (
                <li key={d.id} className="flex flex-col gap-3 rounded-lg border p-3">
                  <button
                    type="button"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : d.id)}
                    className="flex flex-wrap items-center gap-2 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span className="font-medium">
                      {d.account_a_name} ↔ {d.account_b_name}
                    </span>
                    <Badge variant={d.status === 'active' ? 'success' : 'muted'}>{t(`interaction.dialogStatus.${d.status}`)}</Badge>
                    {d.topic && <span className="text-xs text-muted-foreground">{t('interaction.topic', { topic: d.topic })}</span>}
                    <span className="text-xs text-muted-foreground">
                      {t('interaction.linesCount', { count: d.messages_count })}
                      {d.last_message_at && ` · ${formatDateTime(d.last_message_at)}`}
                    </span>
                    <span className="ml-auto">{expanded ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}</span>
                  </button>
                  {expanded && <Lines dialog={d} />}
                </li>
              )
            })}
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
      </CardContent>
    </Card>
  )
}
