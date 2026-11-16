import { Languages } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router-dom'

import { LANGUAGES, type LanguageCode, setLanguage } from '@/i18n'
import { switchPath } from '@/lib/publicPaths'
import { useLanguageLink, usePublicPage } from '@/lib/usePublicPath'
import { cn } from '@/lib/utils'

/** On a public page: three ordinary links to the same page in each language (a search engine follows them, and every
 * language has its own address). Inside the panel (its home `/` too): a select that changes the language of the panel. */
export function LanguageSwitch() {
  const { t, i18n } = useTranslation()
  const { pathname } = useLocation()
  const go = useLanguageLink()
  const page = usePublicPage()

  if (page) {
    return (
      <nav aria-label={t('common.language')} className="inline-flex items-center gap-0.5 rounded-md border border-input p-0.5 text-xs font-medium">
        {LANGUAGES.map((l) => {
          const to = switchPath(pathname, l.code)
          const current = l.code === page.lang
          return (
            <Link
              key={l.code}
              to={to}
              hrefLang={l.code}
              lang={l.code}
              title={l.label}
              aria-current={current ? 'page' : undefined}
              onClick={(e) => go(e, l.code, to)}
              className={cn(
                'rounded px-2 py-1.5 uppercase outline-none focus-visible:ring-2 focus-visible:ring-ring',
                current ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {l.code}
            </Link>
          )
        })}
      </nav>
    )
  }

  return (
    <label className="relative inline-flex items-center">
      <span className="sr-only">{t('common.language')}</span>
      <Languages className="pointer-events-none absolute left-2.5 size-4 text-muted-foreground" aria-hidden />
      <select
        value={i18n.language}
        onChange={(e) => void setLanguage(e.target.value as LanguageCode)}
        className="h-9 cursor-pointer appearance-none rounded-md border border-input bg-transparent pr-3 pl-8 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {LANGUAGES.map((l) => (
          <option key={l.code} value={l.code} className="bg-background text-foreground">
            {l.label}
          </option>
        ))}
      </select>
    </label>
  )
}
