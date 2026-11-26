import { Headset, Loader2, MessageCircle, Send, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router-dom'

import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { components } from '@/api/schema'
import { useAuth } from '@/auth/store'
import { Button } from '@/components/ui/button'
import { isSeoLang } from '@/lib/publicPaths'
import { cn } from '@/lib/utils'

type Message = components['schemas']['SupportMessageOut']
type Chat = components['schemas']['SupportChatOut']

const KEY_STORAGE = 'support-key'
const POLL_OPEN_MS = 5_000
const POLL_CLOSED_MS = 60_000
const MAX_LENGTH = 2000

/** A guest's random key (only its hash is kept on the server); created with the first message. */
function storedKey(): string | null {
  try {
    return localStorage.getItem(KEY_STORAGE)
  } catch {
    return null
  }
}

function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  const key = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  try {
    localStorage.setItem(KEY_STORAGE, key)
  } catch {
    /* private mode: the conversation lasts as long as the page */
  }
  return key
}

function merge(list: Message[], more: Message[]): Message[] {
  const seen = new Set(list.map((m) => m.id))
  return [...list, ...more.filter((m) => !seen.has(m.id))]
}

/** The support chat at the bottom right of every page (ADR-052): the AI answers; "Live support" brings a person. */
export function SupportWidget() {
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])
  const { status } = useAuth()
  // Not in the prerendered HTML, and not before it is known whether the visitor is logged in.
  if (!mounted || status === 'loading') return null
  return <Widget loggedIn={status === 'authenticated'} />
}

function Widget({ loggedIn }: { loggedIn: boolean }) {
  const { t, i18n } = useTranslation()
  const { pathname } = useLocation()
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [live, setLive] = useState(false)
  const [unread, setUnread] = useState(0)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const tucked = useTuckedOnPhone(open)
  const keyRef = useRef<string | null>(storedKey())
  const lastId = useRef(0)
  const bottom = useRef<HTMLDivElement>(null)
  const language = isSeoLang(i18n.language) ? i18n.language : 'uk'

  const headers = () => (keyRef.current ? { 'X-Support-Key': keyRef.current } : undefined)
  const canRead = loggedIn || keyRef.current !== null

  const apply = useCallback((chat: Chat, replace = false) => {
    setMessages((prev) => (replace ? chat.messages : merge(prev, chat.messages)))
    const last = chat.messages[chat.messages.length - 1]
    if (replace) lastId.current = last?.id ?? 0
    else if (last && last.id > lastId.current) lastId.current = last.id
    setLive(chat.live)
    setUnread(chat.unread)
  }, [])

  const poll = useCallback(
    async (full = false) => {
      if (!canRead) return
      try {
        const chat = unwrap(
          await api.GET('/api/v1/support/chat', {
            params: { query: { after_id: full ? 0 : lastId.current }, header: headers() as never },
          }),
        )
        apply(chat, full)
      } catch {
        /* polling is quiet: the next round tries again */
      }
    },
    [canRead, apply], // eslint-disable-line react-hooks/exhaustive-deps
  )

  // The whole conversation once (and again after logging in or out), then only what is new.
  useEffect(() => {
    void poll(true)
  }, [loggedIn]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const timer = setInterval(() => void poll(), open ? POLL_OPEN_MS : POLL_CLOSED_MS)
    return () => clearInterval(timer)
  }, [open, poll])

  // Seen: the support's answers stop counting as unread while the chat is open.
  useEffect(() => {
    if (!open || unread === 0) return
    setUnread(0)
    void api.POST('/api/v1/support/read', { params: { header: headers() as never } })
  }, [open, unread]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (open) bottom.current?.scrollIntoView({ block: 'end' })
  }, [open, messages, busy])

  async function send(value: string) {
    const body = value.trim()
    if (!body || busy) return
    if (!loggedIn && !keyRef.current) keyRef.current = newKey()
    setBusy(true)
    setError(null)
    try {
      const chat = unwrap(
        await api.POST('/api/v1/support/messages', {
          body: { text: body, language, page: pathname },
          params: { header: headers() as never },
        }),
      )
      apply(chat)
      setText('')
    } catch (e) {
      setError(errorMessage(t, e))
    } finally {
      setBusy(false)
    }
  }

  async function askLive() {
    if (busy) return
    if (!loggedIn && !keyRef.current) keyRef.current = newKey()
    setBusy(true)
    setError(null)
    try {
      apply(
        unwrap(
          await api.POST('/api/v1/support/live', {
            body: { language, page: pathname },
            params: { header: headers() as never },
          }),
        ),
      )
    } catch (e) {
      setError(errorMessage(t, e))
    } finally {
      setBusy(false)
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void send(text)
    }
  }

  return (
    <>
      {open && (
        <section
          role="dialog"
          data-support
          aria-label={t('support.title')}
          className="fixed inset-x-2 bottom-16 z-50 flex max-h-[min(70dvh,36rem)] flex-col overflow-hidden rounded-xl border bg-card text-card-foreground shadow-2xl sm:inset-x-auto sm:right-4 sm:bottom-20 sm:w-96"
        >
          <header className="flex items-center gap-2 border-b px-4 py-3">
            <Headset className="size-5 text-primary" aria-hidden />
            <div className="mr-auto">
              <p className="text-sm font-semibold">{t('support.title')}</p>
              <p className="text-xs text-muted-foreground">{live ? t('support.liveOn') : t('support.aiOn')}</p>
            </div>
            <Button size="icon" variant="ghost" className="size-8" aria-label={t('common.close')} onClick={() => setOpen(false)}>
              <X />
            </Button>
          </header>

          <div className="flex flex-1 flex-col gap-2 overflow-y-auto px-3 py-3" aria-live="polite">
            <Bubble sender="ai" text={t('support.greeting')} label={t('support.ai')} />
            {messages.map((m) =>
              m.sender === 'system' ? (
                <p key={m.id} className="mx-auto max-w-[90%] rounded-md bg-muted/60 px-3 py-1.5 text-center text-xs text-muted-foreground">
                  {t(`support.system.${m.text}`, { defaultValue: m.text })}
                </p>
              ) : (
                <Bubble
                  key={m.id}
                  sender={m.sender}
                  text={m.text}
                  label={m.sender === 'admin' ? t('support.admin') : m.sender === 'ai' ? t('support.ai') : undefined}
                />
              ),
            )}
            {busy && (
              <p className="flex items-center gap-2 text-xs text-muted-foreground" role="status">
                <Loader2 className="size-3.5 animate-spin" aria-hidden />
                {live ? t('support.sending') : t('support.thinking')}
              </p>
            )}
            <div ref={bottom} />
          </div>

          {error && (
            <p role="alert" className="px-4 pb-1 text-xs text-destructive">
              {error}
            </p>
          )}
          {!live && (
            <div className="px-3 pb-1">
              <Button size="sm" variant="outline" className="h-7 text-xs" disabled={busy} onClick={() => void askLive()}>
                <Headset />
                {t('support.liveButton')}
              </Button>
            </div>
          )}
          <form
            className="flex items-end gap-2 border-t p-3"
            onSubmit={(e) => {
              e.preventDefault()
              void send(text)
            }}
          >
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKeyDown}
              rows={1}
              maxLength={MAX_LENGTH}
              aria-label={t('support.placeholder')}
              placeholder={t('support.placeholder')}
              className="max-h-32 min-h-10 flex-1 resize-none rounded-md border border-input bg-transparent px-3 py-2 text-base outline-none sm:text-sm focus-visible:ring-2 focus-visible:ring-ring"
            />
            <Button type="submit" size="icon" aria-label={t('support.send')} disabled={busy || !text.trim()}>
              <Send />
            </Button>
          </form>
        </section>
      )}

      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={open ? t('common.close') : t('support.open')}
        aria-expanded={open}
        aria-hidden={tucked || undefined}
        tabIndex={tucked ? -1 : undefined}
        className={cn(
          'fixed right-3 bottom-[max(0.75rem,env(safe-area-inset-bottom))] z-50 flex size-11 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lg transition-all duration-200 hover:scale-105 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:outline-none sm:right-4 sm:bottom-4 sm:size-14',
          tucked && 'pointer-events-none translate-y-20 opacity-0',
        )}
      >
        {open ? <X className="size-5 sm:size-6" /> : <MessageCircle className="size-5 sm:size-6" />}
        {!open && unread > 0 && (
          <span className="absolute -top-1 -right-1 flex min-w-5 items-center justify-center rounded-full bg-destructive px-1 text-xs font-semibold text-white">
            {unread}
          </span>
        )}
      </button>
    </>
  )
}

const PHONE = '(max-width: 639px)' // below Tailwind's `sm`: the button would sit on the page's own buttons
const SHOW_AFTER_MS = 900 // still for this long after scrolling: the button comes back

/** On a phone the support button steps aside while the page is scrolled down (it comes back on scrolling up or when
 *  the page stands still) and while a field of the page is being typed in (the keyboard is up). Never while the chat
 *  is open, never on wider screens. */
function useTuckedOnPhone(open: boolean): boolean {
  const [scrolling, setScrolling] = useState(false)
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const phone = () => window.matchMedia(PHONE).matches
    let lastY = window.scrollY
    let timer: number | undefined
    const onScroll = () => {
      const y = window.scrollY
      if (phone() && y > lastY + 4 && y > 80) setScrolling(true)
      else if (y < lastY - 4) setScrolling(false)
      lastY = y
      window.clearTimeout(timer)
      timer = window.setTimeout(() => setScrolling(false), SHOW_AFTER_MS)
    }
    const editable = (el: EventTarget | null) =>
      el instanceof HTMLElement && !el.closest('[data-support]') && (el.matches('input, textarea, select') || el.isContentEditable)
    const onFocusIn = (e: FocusEvent) => setTyping(phone() && editable(e.target))
    const onFocusOut = () => setTyping(false)
    window.addEventListener('scroll', onScroll, { passive: true })
    document.addEventListener('focusin', onFocusIn)
    document.addEventListener('focusout', onFocusOut)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener('scroll', onScroll)
      document.removeEventListener('focusin', onFocusIn)
      document.removeEventListener('focusout', onFocusOut)
    }
  }, [])
  return !open && (scrolling || typing)
}

function Bubble({ sender, text, label }: { sender: string; text: string; label?: string }) {
  const mine = sender === 'user'
  return (
    <div className={cn('flex flex-col', mine ? 'items-end' : 'items-start')}>
      {label && <span className="mb-0.5 px-1 text-[11px] text-muted-foreground">{label}</span>}
      <div
        className={cn(
          'max-w-[85%] rounded-2xl px-3.5 py-2 text-sm break-words whitespace-pre-line',
          mine ? 'bg-primary text-primary-foreground' : sender === 'admin' ? 'border border-primary/40 bg-primary/10' : 'bg-muted',
        )}
      >
        {text}
      </div>
    </div>
  )
}
