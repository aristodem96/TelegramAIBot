import { X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { browserLanguage, pagePath, parsePublicPath, type SeoLang } from '@/lib/publicPaths'
import { useLanguageLink } from '@/lib/usePublicPath'

const DISMISSED_KEY = 'language-hint-dismissed'

// The texts are in the BROWSER's language, whatever the page speaks: the visitor reads them in their own language.
const TEXT: Record<SeoLang, { text: string; open: string; close: string }> = {
  uk: { text: 'Ця сторінка є українською', open: 'Відкрити українською', close: 'Закрити' },
  ru: { text: 'Эта страница есть на русском', open: 'Открыть на русском', close: 'Закрыть' },
  en: { text: 'This page is available in English', open: 'Open in English', close: 'Close' },
}

function dismissed(): boolean {
  try {
    return localStorage.getItem(DISMISSED_KEY) === '1'
  } catch {
    return false
  }
}

/** A quiet hint at the bottom of a public page whose language differs from the browser's: a link to the same page in
 * the browser's language. It never redirects. It exists only in the browser (not in the prerendered HTML) and is
 * `position: fixed`, so it cannot shift the content. */
export function LanguageBanner() {
  const { pathname } = useLocation()
  const go = useLanguageLink()
  const [wanted, setWanted] = useState<SeoLang | null>(null)
  const page = parsePublicPath(pathname)

  useEffect(() => {
    const browser = browserLanguage()
    setWanted(page && browser && browser !== page.lang && !dismissed() ? browser : null)
  }, [page?.lang, page?.page]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!page || !wanted) return null
  const texts = TEXT[wanted]
  const to = pagePath(wanted, page.page)
  return (
    <div
      role="region"
      aria-label={texts.text}
      lang={wanted}
      className="fixed inset-x-3 bottom-3 z-50 mx-auto flex max-w-xl items-center gap-3 rounded-lg border bg-card px-4 py-2.5 text-sm shadow-lg"
    >
      <span className="min-w-0 flex-1">{texts.text}</span>
      <Link to={to} hrefLang={wanted} onClick={(e) => go(e, wanted, to)} className="shrink-0 font-medium text-primary underline-offset-4 hover:underline">
        {texts.open}
      </Link>
      <button
        type="button"
        aria-label={texts.close}
        className="shrink-0 rounded p-1 text-muted-foreground hover:text-foreground"
        onClick={() => {
          try {
            localStorage.setItem(DISMISSED_KEY, '1')
          } catch {
            /* private mode: it shows again next time */
          }
          setWanted(null)
        }}
      >
        <X className="size-4" aria-hidden />
      </button>
    </div>
  )
}
