import { Bot, CheckCheck, Sparkles } from 'lucide-react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'

const FEED = ['p1', 'p2', 'p3'] as const

/** A drawn (not a screenshot) miniature of the panel: a running campaign, an AI post and the feed of sends. */
export function HeroPreview() {
  const { t } = useTranslation()
  return (
    <div className="relative mx-auto w-full max-w-xl" aria-hidden>
      <div className="lp-float rounded-2xl border bg-card/90 p-4 shadow-2xl shadow-primary/10 backdrop-blur sm:p-5">
        <div className="mb-4 flex items-center gap-1.5">
          <span className="size-2.5 rounded-full bg-destructive/70" />
          <span className="size-2.5 rounded-full bg-amber-400/80" />
          <span className="size-2.5 rounded-full bg-emerald-400/80" />
          <span className="ml-3 truncate text-xs text-muted-foreground">{t('landing.mock.window')}</span>
        </div>

        <div className="rounded-xl border bg-background/70 p-4">
          <div className="flex items-center justify-between gap-3">
            <p className="truncate text-sm font-semibold">{t('landing.mock.campaign')}</p>
            <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs font-medium text-emerald-600 dark:text-emerald-400">
              <span className="lp-pulse size-1.5 rounded-full bg-emerald-500" />
              {t('landing.mock.running')}
            </span>
          </div>
          <div className="mt-3 h-2 overflow-hidden rounded-full bg-muted">
            <div className="lp-bar h-full rounded-full bg-gradient-to-r from-primary to-violet-500" style={{ '--lp-fill': 0.72 } as CSSProperties} />
          </div>
          <p className="mt-2 text-xs text-muted-foreground">{t('landing.mock.progress')}</p>
        </div>

        <div className="lp-pop mt-3 rounded-xl border bg-gradient-to-br from-primary/10 to-violet-500/10 p-4" style={{ animationDelay: '0.5s' }}>
          <p className="mb-2 flex items-center gap-1.5 text-xs font-medium text-primary">
            <Sparkles className="size-3.5" />
            {t('landing.mock.aiLabel')}
          </p>
          <p className="text-sm leading-relaxed">
            {t('landing.mock.aiPost')}
            <span className="lp-caret ml-0.5 inline-block h-4 w-0.5 translate-y-0.5 bg-primary" />
          </p>
        </div>

        <ul className="mt-3 flex flex-col gap-2">
          {FEED.map((key, index) => (
            <li
              key={key}
              className="lp-pop flex items-center gap-3 rounded-lg border bg-background/70 px-3 py-2"
              style={{ animationDelay: `${0.9 + index * 0.35}s` }}
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                <Bot className="size-4" />
              </span>
              <span className="min-w-0 flex-1 truncate text-sm">{t(`landing.mock.${key}`)}</span>
              <CheckCheck className="size-4 shrink-0 text-emerald-500" />
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
