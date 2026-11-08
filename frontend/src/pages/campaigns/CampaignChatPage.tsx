import { Bot, Loader2, MessageSquarePlus, Rocket, Send, Sparkles, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { formatRelative } from '@/lib/format'

import { useAiChat, useAiChats, useDeleteAiChat, useSendToAi, type AiChat, type AiChatItem } from './aiChatQueries'
import { ControlButtons } from './ControlButtons'
import { useCampaign } from './queries'

const EXAMPLES = ['e1', 'e2', 'e3'] as const

/** A campaign the AI saved: its live state, with Start and a link to the form. */
function CampaignCard({ id }: { id: number }) {
  const { t } = useTranslation()
  const campaign = useCampaign(id).data
  const [notice, setNotice] = useState<string | null>(null)
  if (!campaign) return null
  return (
    <Card className="flex flex-col gap-3 border-primary/30 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="size-4 text-primary" aria-hidden />
        <Link to={`/campaigns/${id}`} className="font-medium hover:underline">
          {campaign.name}
        </Link>
        <Badge variant={campaign.status === 'active' ? 'success' : 'muted'}>{t(`campaignView.status.${campaign.status}`)}</Badge>
      </div>
      <p className="text-sm text-muted-foreground">
        {t('aiChat.cardCounts', { accounts: campaign.accounts_count, targets: campaign.targets_count, posts: campaign.posts_count })}
        {' · '}
        {t(`campaignView.types.${campaign.schedule_type}`)}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <ControlButtons id={id} status={campaign.status} onResult={setNotice} />
        <Button asChild size="sm" variant="outline">
          <Link to={`/campaigns/${id}/edit`}>{t('aiChat.openForm')}</Link>
        </Button>
      </div>
      {notice && (
        <p role="status" className="text-sm text-primary">
          {notice}
        </p>
      )}
    </Card>
  )
}

function ConfirmCard({ id, active, onAnswer, busy }: { id: number; active: boolean; onAnswer: (text: string) => void; busy: boolean }) {
  const { t } = useTranslation()
  const campaign = useCampaign(id).data
  return (
    <Card className="flex flex-col gap-3 border-amber-500/40 bg-amber-500/5 p-4">
      <p className="flex items-center gap-2 font-medium">
        <Rocket className="size-4 text-amber-500" aria-hidden />
        {t('aiChat.confirmTitle', { name: campaign?.name ?? `#${id}` })}
      </p>
      {active && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={busy} onClick={() => onAnswer(t('aiChat.confirmYesText'))}>
            {t('aiChat.confirmYes')}
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => onAnswer(t('aiChat.confirmNoText'))}>
            {t('aiChat.confirmNo')}
          </Button>
        </div>
      )}
    </Card>
  )
}

function Bubble({ item }: { item: AiChatItem }) {
  const mine = item.kind === 'user'
  return (
    <div className={`flex ${mine ? 'justify-end' : 'justify-start'}`}>
      <div
        className={`max-w-[85%] rounded-2xl px-4 py-2.5 text-sm whitespace-pre-line ${mine ? 'bg-primary text-primary-foreground' : 'bg-muted'}`}
      >
        {mine ? item.text : (item.text ?? '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,6}\s+/gm, '')}
      </div>
    </div>
  )
}

function Transcript({ chat, pendingText, onAnswer, busy }: { chat: AiChat | undefined; pendingText: string | null; onAnswer: (text: string) => void; busy: boolean }) {
  const { t } = useTranslation()
  const items = chat?.items ?? []
  // A campaign saved several times is shown once, where it was saved last.
  const lastCard = new Map<number, number>()
  items.forEach((item, index) => item.kind === 'campaign' && item.campaign_id && lastCard.set(item.campaign_id, index))
  const lastConfirm = items.map((i) => i.kind).lastIndexOf('confirm_start')

  return (
    <div className="flex flex-col gap-3">
      {items.map((item, index) => {
        if (item.kind === 'user' || item.kind === 'assistant') return <Bubble key={index} item={item} />
        if (item.kind === 'campaign' && item.campaign_id && lastCard.get(item.campaign_id) === index)
          return <CampaignCard key={index} id={item.campaign_id} />
        if (item.kind === 'confirm_start' && item.campaign_id)
          return (
            <ConfirmCard
              key={index}
              id={item.campaign_id}
              busy={busy}
              onAnswer={onAnswer}
              active={index === lastConfirm && chat?.pending_start_campaign_id === item.campaign_id}
            />
          )
        if (item.kind === 'started' && item.campaign_id)
          return (
            <p key={index} className="flex items-center justify-center gap-2 text-sm text-primary">
              <Rocket className="size-4" aria-hidden />
              <Link to={`/campaigns/${item.campaign_id}`} className="underline">
                {t('aiChat.started')}
              </Link>
            </p>
          )
        return null
      })}
      {pendingText && <Bubble item={{ kind: 'user', text: pendingText, at: '' }} />}
      {busy && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('aiChat.thinking')}
        </div>
      )}
    </div>
  )
}

/** "Create with AI": the user describes the campaign, the AI asks what is missing and saves a draft (ADR-035). */
export function CampaignChatPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const params = useParams()
  const chatId = params.chatId ? Number(params.chatId) : null
  const chats = useAiChats()
  const chat = useAiChat(chatId)
  const send = useSendToAi(chatId)
  const remove = useDeleteAiChat()
  const [text, setText] = useState('')
  const [pendingText, setPendingText] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [chat.data?.items.length, pendingText])

  function submit(value: string) {
    const message = value.trim()
    if (!message || send.isPending) return
    setPendingText(message)
    setText('')
    send.mutate(message, {
      onSuccess: (result) => {
        setPendingText(null)
        if (chatId !== result.id) navigate(`/campaigns/ai/${result.id}`, { replace: chatId === null })
      },
      onError: () => {
        setPendingText(null)
        setText(message) // nothing was saved: the text comes back to the box
      },
    })
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    submit(text)
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit(text)
    }
  }

  const data = chat.data
  const full = data ? data.turns >= data.max_turns : false
  const empty = chatId === null && !pendingText

  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
      <aside className="flex flex-col gap-2">
        <Button asChild variant="outline">
          <Link to="/campaigns/ai">
            <MessageSquarePlus />
            {t('aiChat.newChat')}
          </Link>
        </Button>
        <nav className="flex gap-2 overflow-x-auto lg:flex-col lg:overflow-visible" aria-label={t('aiChat.history')}>
          {(chats.data ?? []).map((c) => (
            <Link
              key={c.id}
              to={`/campaigns/ai/${c.id}`}
              className={`shrink-0 rounded-md px-3 py-2 text-sm hover:bg-accent lg:shrink ${c.id === chatId ? 'bg-accent font-medium' : ''}`}
            >
              <span className="line-clamp-1">{c.title}</span>
              <span className="block text-xs text-muted-foreground">{formatRelative(c.updated_at)}</span>
            </Link>
          ))}
        </nav>
      </aside>

      <section className="flex min-h-[70dvh] flex-col gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mr-auto flex items-center gap-2 text-2xl font-semibold">
            <Bot className="size-6 text-primary" aria-hidden />
            {t('aiChat.title')}
          </h1>
          {data && (
            <>
              <span className="text-xs text-muted-foreground">{t('aiChat.turns', { turns: data.turns, max: data.max_turns })}</span>
              <Button
                variant="ghost"
                size="sm"
                disabled={remove.isPending}
                onClick={() => remove.mutate(data.id, { onSuccess: () => navigate('/campaigns/ai') })}
              >
                <Trash2 />
                {t('aiChat.delete')}
              </Button>
            </>
          )}
        </div>

        <Card className="flex flex-1 flex-col gap-4 p-4">
          {empty ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-4 py-8 text-center">
              <Sparkles className="size-8 text-primary" aria-hidden />
              <div>
                <p className="font-medium">{t('aiChat.introTitle')}</p>
                <p className="mt-1 max-w-lg text-sm text-muted-foreground">{t('aiChat.intro')}</p>
              </div>
              <div className="flex max-w-2xl flex-wrap justify-center gap-2">
                {EXAMPLES.map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setText(t(`aiChat.examples.${key}`))}
                    className="rounded-full border px-3 py-1.5 text-left text-xs hover:bg-accent"
                  >
                    {t(`aiChat.examples.${key}`)}
                  </button>
                ))}
              </div>
            </div>
          ) : chat.isPending && chatId !== null ? (
            <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
          ) : (
            <Transcript chat={data} pendingText={pendingText} onAnswer={submit} busy={send.isPending} />
          )}
          <div ref={bottom} />
        </Card>

        {(send.error || chat.error) && <Alert>{errorMessage(t, send.error ?? chat.error)}</Alert>}
        {full ? (
          <Alert>{t('aiChat.full')}</Alert>
        ) : (
          <form onSubmit={onSubmit} className="flex items-end gap-2">
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKeyDown}
              rows={2}
              maxLength={4000}
              aria-label={t('aiChat.placeholder')}
              placeholder={t('aiChat.placeholder')}
              className="min-h-11 flex-1 resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
            <Button type="submit" disabled={send.isPending || !text.trim()} aria-label={t('aiChat.send')}>
              {send.isPending ? <Loader2 className="animate-spin" /> : <Send />}
            </Button>
          </form>
        )}
        <p className="text-xs text-muted-foreground">{t('aiChat.quotaHint')}</p>
      </section>
    </div>
  )
}
