import { CheckCircle2, CircleAlert, Loader2, Search, Send, Users } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { useAccounts } from '@/pages/accounts/queries'
import { accountTitle } from '@/pages/accounts/state'

import { useCreateTask, usePreview, useStartPreview, type PreviewItem } from './queries'
import { chatFilter, estimateSeconds, formatDuration, MAX_PREVIEW_LINKS, splitLinks } from './state'

const DEFAULT_INTERVAL = 120 // the service default (TG_JOIN_INTERVAL); the field stays empty to use it

function PreviewRow({ item, off, onToggle }: { item: PreviewItem; off: ReadonlySet<number>; onToggle: (id: number) => void }) {
  const { t } = useTranslation()
  return (
    <li className="flex flex-col gap-2 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {item.status === 'pending' ? (
          <Loader2 className="size-4 animate-spin text-muted-foreground" aria-label={t('common.loading')} />
        ) : item.status === 'ok' ? (
          <CheckCircle2 className="size-4 text-emerald-600" aria-hidden />
        ) : (
          <CircleAlert className="size-4 text-destructive" aria-hidden />
        )}
        <span className="font-medium break-all">{item.title || item.link || item.raw}</span>
        {item.kind && <Badge variant="muted">{t(`joining.kind.${item.kind}`)}</Badge>}
        {item.members_count != null && (
          <span className="text-xs text-muted-foreground">{t('chats.members', { count: item.members_count })}</span>
        )}
        {item.already && <Badge variant="muted">{t('joining.alreadyMember')}</Badge>}
        {item.request_needed && <Badge variant="warning">{t('joining.requestNeeded')}</Badge>}
      </div>
      {item.title && item.link && <p className="text-xs break-all text-muted-foreground">{item.link}</p>}
      {item.status === 'failed' && (
        <p className="text-xs text-destructive">
          {t(`joinErrors.${item.error_code}`, { defaultValue: item.error_text ?? item.error_code ?? '' })}
        </p>
      )}
      {item.chats.length > 0 && (
        <div className="flex flex-col gap-1 rounded-md border p-2">
          <p className="text-xs text-muted-foreground">{t('joining.folderChats')}</p>
          {item.chats.map((c) => (
            <label key={c.tg_chat_id} className={`flex items-center gap-2 text-sm ${c.is_member ? 'opacity-60' : ''}`}>
              <Checkbox
                checked={c.is_member || !off.has(c.tg_chat_id)}
                disabled={c.is_member}
                onChange={() => onToggle(c.tg_chat_id)}
              />
              <span className="truncate">{c.title}</span>
              {c.is_member && <span className="text-xs text-muted-foreground">{t('joining.alreadyMember')}</span>}
            </label>
          ))}
        </div>
      )}
    </li>
  )
}

/** Links + accounts -> optional check -> a join task. Folder chats can be switched off one by one. */
export function NewJoin() {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [checkWith, setCheckWith] = useState('')
  const [interval, setInterval_] = useState('')
  const [previewId, setPreviewId] = useState<string | null>(null)
  const [checkedText, setCheckedText] = useState('')
  const [off, setOff] = useState<Set<number>>(new Set())
  const [started, setStarted] = useState<number | null>(null)

  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const usable = (accounts.data?.items ?? []).filter((a) => a.status !== 'dead' && a.status !== 'disconnected')
  const links = useMemo(() => splitLinks(text), [text])
  const checker = checkWith ? Number(checkWith) : ([...picked][0] ?? usable[0]?.id)
  const startPreview = useStartPreview()
  const preview = usePreview(previewId)
  const create = useCreateTask()

  const intervalSeconds = interval.trim() === '' ? null : Math.max(0, Number(interval))
  const effectiveInterval = intervalSeconds ?? DEFAULT_INTERVAL
  const stale = previewId !== null && splitLinks(checkedText).join('\n') !== links.join('\n')
  const items = preview.data?.items ?? []

  function check() {
    setOff(new Set())
    setStarted(null)
    startPreview.mutate(
      { account_id: checker as number, links: links.slice(0, MAX_PREVIEW_LINKS) },
      {
        onSuccess: (p) => {
          setPreviewId(p.id)
          setCheckedText(text)
        },
      },
    )
  }

  function start() {
    create.mutate(
      {
        account_ids: [...picked],
        links,
        chat_filter: chatFilter(items, off),
        interval_seconds: intervalSeconds,
      },
      {
        onSuccess: (task) => {
          setStarted(task.id)
          setText('')
          setPreviewId(null)
          setOff(new Set())
        },
      },
    )
  }

  function togglePicked(id: number) {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }

  function toggleChat(id: number) {
    const next = new Set(off)
    if (!next.delete(id)) next.add(id)
    setOff(next)
  }

  const canStart = links.length > 0 && picked.size > 0 && !create.isPending
  const checkable = links.length > 0 && checker !== undefined && !startPreview.isPending

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('joining.newTitle')}</CardTitle>
        <CardDescription>{t('joining.newHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Label htmlFor="join-links">{t('joining.links')}</Label>
          <textarea
            id="join-links"
            rows={5}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={t('joining.linksPlaceholder')}
            className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-xs outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring md:text-sm"
          />
          <p className="text-xs text-muted-foreground">
            {t('joining.linksFound', { count: links.length })}
            {links.length > MAX_PREVIEW_LINKS && ` · ${t('joining.previewLimit', { max: MAX_PREVIEW_LINKS })}`}
          </p>
        </div>

        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 flex w-full items-center justify-between text-sm font-medium">
            <span>{t('joining.accounts', { count: picked.size })}</span>
            <span className="flex gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setPicked(new Set(usable.map((a) => a.id)))}>
                {t('joining.pickAll')}
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => setPicked(new Set())}>
                {t('accounts.clearSelection')}
              </Button>
            </span>
          </legend>
          {accounts.isPending ? (
            <Loader2 className="size-4 animate-spin" />
          ) : usable.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('joining.noAccounts')}</p>
          ) : (
            <ul className="grid max-h-48 gap-1 overflow-y-auto rounded-md border p-2 sm:grid-cols-2">
              {usable.map((a) => (
                <li key={a.id}>
                  <label className="flex items-center gap-2 text-sm">
                    <Checkbox checked={picked.has(a.id)} onChange={() => togglePicked(a.id)} />
                    <span className="truncate">{accountTitle(a)}</span>
                    {a.status === 'paused' && <Badge variant="warning">{t('status.paused')}</Badge>}
                  </label>
                </li>
              ))}
            </ul>
          )}
        </fieldset>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-2">
            <Label htmlFor="join-interval">{t('joining.interval')}</Label>
            <Input
              id="join-interval"
              type="number"
              min={0}
              max={86400}
              inputMode="numeric"
              placeholder={String(DEFAULT_INTERVAL)}
              value={interval}
              onChange={(e) => setInterval_(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">{t('joining.intervalHint')}</p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="join-checker">{t('joining.checkWith')}</Label>
            <Select id="join-checker" value={checkWith} onChange={(e) => setCheckWith(e.target.value)}>
              <option value="">{t('joining.checkAuto')}</option>
              {usable.map((a) => (
                <option key={a.id} value={a.id}>
                  {accountTitle(a)}
                </option>
              ))}
            </Select>
            <p className="text-xs text-muted-foreground">{t('joining.checkHint')}</p>
          </div>
        </div>

        {startPreview.error && <Alert>{errorMessage(t, startPreview.error)}</Alert>}
        {preview.error && <Alert>{errorMessage(t, preview.error)}</Alert>}
        {items.length > 0 && (
          <div>
            <h3 className="text-sm font-medium">{t('joining.checkResult')}</h3>
            {stale && <p className="text-xs text-amber-600 dark:text-amber-400">{t('joining.stale')}</p>}
            <ul className="divide-y">
              {items.map((item, i) => (
                <PreviewRow key={`${item.link ?? item.raw}-${i}`} item={item} off={off} onToggle={toggleChat} />
              ))}
            </ul>
          </div>
        )}

        {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
        {started !== null && (
          <p role="status" className="text-sm text-primary">
            {t('joining.started', { id: started })}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" variant="outline" disabled={!checkable} onClick={check}>
            {startPreview.isPending ? <Loader2 className="animate-spin" /> : <Search />}
            {t('joining.check')}
          </Button>
          <Button type="button" disabled={!canStart} onClick={start}>
            {create.isPending ? <Loader2 className="animate-spin" /> : <Send />}
            {t('joining.start')}
          </Button>
          {canStart && (
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <Users className="size-3.5" aria-hidden />
              {t('joining.plan', {
                joins: picked.size * links.length,
                time: formatDuration(estimateSeconds(links.length, effectiveInterval), t),
              })}
            </span>
          )}
        </div>
      </CardContent>
    </Card>
  )
}
