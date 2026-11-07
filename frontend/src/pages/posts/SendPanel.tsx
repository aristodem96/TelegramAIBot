import { CheckCircle2, Loader2, Send, ShieldCheck, XCircle } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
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
import { Select } from '@/components/ui/select'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'
import { useChats } from '@/pages/chats/queries'

import { IssueList } from './IssueList'
import { useCheckPost, usePublication, useSendPost } from './queries'

/** Checks a saved post for one account and group and, on request, sends it once (a test send). */
export function SendPanel({ postId, disabled }: { postId: number; disabled: boolean }) {
  const { t } = useTranslation()
  const [accountId, setAccountId] = useState('')
  const [chatId, setChatId] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [publicationId, setPublicationId] = useState<number | null>(null)
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const usable = (accounts.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected')
  const chats = useChats({ account_id: accountId ? [Number(accountId)] : undefined, limit: 200, offset: 0 }, false)
  const options = accountId ? (chats.data?.items ?? []) : []
  const check = useCheckPost(postId)
  const send = useSendPost(postId)
  const publication = usePublication(publicationId)

  const target = accountId && chatId ? { account_id: Number(accountId), chat_id: Number(chatId) } : null
  const chosenChat = options.find((c) => String(c.chat_id) === chatId)
  const pub = publication.data

  function reset() {
    check.reset()
    send.reset()
    setPublicationId(null)
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('send.title')}</CardTitle>
        <CardDescription>{disabled ? t('send.saveFirst') : t('send.hint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid gap-2 sm:grid-cols-2">
          <Select
            aria-label={t('send.account')}
            value={accountId}
            disabled={disabled}
            onChange={(e) => {
              setAccountId(e.target.value)
              setChatId('')
              reset()
            }}
          >
            <option value="">{t('send.pickAccount')}</option>
            {usable.map((a) => (
              <option key={a.id} value={a.id}>
                {accountTitle(a)}
                {a.is_premium ? ' ★' : ''}
              </option>
            ))}
          </Select>
          <Select
            aria-label={t('send.chat')}
            value={chatId}
            disabled={disabled || !accountId}
            onChange={(e) => {
              setChatId(e.target.value)
              reset()
            }}
          >
            <option value="">{t('send.pickChat')}</option>
            {options.map((c) => (
              <option key={c.chat_id} value={c.chat_id}>
                {c.title}
                {c.can_write === false ? ` (${t('chats.write.no')})` : ''}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" disabled={disabled || !target || check.isPending} onClick={() => target && check.mutate(target)}>
            {check.isPending ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
            {t('send.check')}
          </Button>
          <Button type="button" disabled={disabled || !target || send.isPending} onClick={() => setConfirm(true)}>
            <Send />
            {t('send.now')}
          </Button>
        </div>

        {check.error && <Alert>{errorMessage(t, check.error)}</Alert>}
        {check.data && (
          <div className="flex flex-col gap-2" role="status">
            <p className={`flex items-center gap-1.5 text-sm font-medium ${check.data.ok ? 'text-emerald-600' : 'text-destructive'}`}>
              {check.data.ok ? <CheckCircle2 className="size-4" /> : <XCircle className="size-4" />}
              {check.data.ok ? t('send.checkOk') : check.data.retryable ? t('send.checkLater') : t('send.checkFailed')}
            </p>
            <IssueList issues={[...check.data.content.issues, ...check.data.preflight.issues]} />
          </div>
        )}

        {send.error && <Alert>{errorMessage(t, send.error)}</Alert>}
        {pub && (
          <p role="status" className={`text-sm ${pub.status === 'sent' ? 'text-emerald-600' : pub.status === 'pending' || pub.status === 'retry' ? 'text-muted-foreground' : 'text-destructive'}`}>
            {t(`send.status.${pub.status}`)}
            {pub.error_code && ` — ${t(`issues.${pub.error_code}`, { defaultValue: pub.error_text ?? pub.error_code })}`}
          </p>
        )}
      </CardContent>

      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('send.confirmTitle')}</DialogTitle>
            <DialogDescription>
              {t('send.confirmText', {
                chat: chosenChat?.title ?? '',
                account: usable.find((a) => String(a.id) === accountId) ? accountTitle(usable.find((a) => String(a.id) === accountId)!) : '',
              })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(false)}>
              {t('common.cancel')}
            </Button>
            <Button
              disabled={!target || send.isPending}
              onClick={() =>
                target &&
                send.mutate(target, {
                  onSuccess: (p) => {
                    setPublicationId(p.id)
                    setConfirm(false)
                  },
                  onError: () => setConfirm(false),
                })
              }
            >
              {send.isPending && <Loader2 className="animate-spin" />}
              {t('send.now')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}
