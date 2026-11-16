import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Headset, Loader2, Send } from 'lucide-react'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'

import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatDateTime, formatNumber, formatRelative } from '@/lib/format'
import { cn } from '@/lib/utils'

const POLL_MS = 10_000

export function useSupportChats(limit = 100) {
  return useQuery({
    queryKey: ['admin', 'support', 'list', limit],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/support/chats', { params: { query: { limit } } })),
    refetchInterval: POLL_MS,
  })
}

function useSupportChat(id: number | null) {
  return useQuery({
    queryKey: ['admin', 'support', 'chat', id],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/admin/support/chats/{chat_id}', { params: { path: { chat_id: id! } } })),
    refetchInterval: POLL_MS,
  })
}

/** Support conversations (ADR-052): the same ones the owner answers by replying in the bot chat. */
export function SupportPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const chatId = id ? Number(id) : null
  const list = useSupportChats()

  return (
    <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
      <aside className="flex flex-col gap-2">
        <p className="text-sm text-muted-foreground">{t('admin.support.hint')}</p>
        {list.isLoading && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
        {list.data && list.data.items.length === 0 && <p className="text-sm text-muted-foreground">{t('admin.support.empty')}</p>}
        <nav className="flex flex-col gap-1" aria-label={t('admin.tabs.support')}>
          {list.data?.items.map((c) => (
            <Link
              key={c.id}
              to={`/admin/support/${c.id}`}
              className={cn('rounded-md border px-3 py-2 text-sm hover:bg-accent', c.id === chatId && 'bg-accent')}
            >
              <span className="flex items-center gap-2">
                <span className="mr-auto truncate font-medium">{c.email ?? (c.guest ? t('admin.support.guest') : `#${c.user_id}`)}</span>
                {c.live && <Badge variant="danger">{t('admin.support.live')}</Badge>}
                {c.unread > 0 && <Badge>{c.unread}</Badge>}
              </span>
              <span className="line-clamp-1 text-xs text-muted-foreground">
                {c.last_sender === 'system' ? t(`support.system.${c.last_text}`, { defaultValue: c.last_text ?? '' }) : c.last_text}
              </span>
              <span className="text-[11px] text-muted-foreground">
                #{c.id} · {c.language} · {formatRelative(c.last_message_at)}
              </span>
            </Link>
          ))}
        </nav>
      </aside>
      {chatId ? <ChatView id={chatId} /> : <p className="text-sm text-muted-foreground">{t('admin.support.pick')}</p>}
    </div>
  )
}

function ChatView({ id }: { id: number }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const chat = useSupportChat(id)
  const [text, setText] = useState('')
  const bottom = useRef<HTMLDivElement>(null)
  const refresh = (data: unknown) => {
    qc.setQueryData(['admin', 'support', 'chat', id], data)
    void qc.invalidateQueries({ queryKey: ['admin', 'support', 'list'] })
  }
  const reply = useMutation({
    mutationFn: async (body: string) =>
      unwrap(
        await api.POST('/api/v1/admin/support/chats/{chat_id}/messages', {
          params: { path: { chat_id: id } },
          body: { text: body },
        }),
      ),
    onSuccess: (data) => {
      setText('')
      refresh(data)
    },
  })
  const close = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST('/api/v1/admin/support/chats/{chat_id}/close', { params: { path: { chat_id: id } } })),
    onSuccess: refresh,
  })
  const count = chat.data?.messages.length ?? 0
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
    void qc.invalidateQueries({ queryKey: ['admin', 'support', 'list'] }) // opening it marked it as seen
  }, [id, count]) // eslint-disable-line react-hooks/exhaustive-deps

  if (chat.isLoading) return <Loader2 className="size-4 animate-spin text-muted-foreground" />
  if (chat.error) return <Alert>{errorMessage(t, chat.error)}</Alert>
  const c = chat.data!

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey && text.trim()) {
      e.preventDefault()
      reply.mutate(text.trim())
    }
  }

  return (
    <Card className="flex min-h-[60dvh] flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Headset className="size-5 text-primary" aria-hidden />
        <h2 className="mr-auto font-semibold">
          #{c.id} {c.user_id ? <Link to={`/admin/users/${c.user_id}`} className="hover:underline">{c.email ?? `#${c.user_id}`}</Link> : t('admin.support.guest')}
        </h2>
        {c.live ? (
          <Button size="sm" variant="outline" disabled={close.isPending} onClick={() => close.mutate()}>
            {t('admin.support.close')}
          </Button>
        ) : (
          <Badge variant="muted">{t('admin.support.aiMode')}</Badge>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        {c.visitor} · {t('admin.support.page')}: {c.page ?? '—'} · {t('admin.support.tokens', { input: formatNumber(c.ai_input_tokens), output: formatNumber(c.ai_output_tokens) })}
      </p>

      <div className="flex flex-1 flex-col gap-2 overflow-y-auto">
        {c.messages.map((m) =>
          m.sender === 'system' ? (
            <p key={m.id} className="mx-auto rounded-md bg-muted/60 px-3 py-1 text-center text-xs text-muted-foreground">
              {t(`support.system.${m.text}`, { defaultValue: m.text })} · {formatDateTime(m.created_at)}
            </p>
          ) : (
            <div key={m.id} className={cn('flex flex-col', m.sender === 'user' ? 'items-start' : 'items-end')}>
              <span className="px-1 text-[11px] text-muted-foreground">
                {t(`admin.support.sender.${m.sender}`)} · {formatDateTime(m.created_at)}
              </span>
              <div
                className={cn(
                  'max-w-[85%] rounded-2xl px-3.5 py-2 text-sm break-words whitespace-pre-line',
                  m.sender === 'user' ? 'bg-muted' : m.sender === 'admin' ? 'bg-primary text-primary-foreground' : 'border bg-card',
                )}
              >
                {m.text}
              </div>
            </div>
          ),
        )}
        <div ref={bottom} />
      </div>

      {reply.error && <Alert>{errorMessage(t, reply.error)}</Alert>}
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (text.trim()) reply.mutate(text.trim())
        }}
      >
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          rows={2}
          maxLength={4000}
          aria-label={t('admin.support.reply')}
          placeholder={t('admin.support.reply')}
          className="min-h-11 flex-1 resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
        <Button type="submit" disabled={reply.isPending || !text.trim()} aria-label={t('admin.support.send')}>
          <Send />
          {t('admin.support.send')}
        </Button>
      </form>
    </Card>
  )
}
