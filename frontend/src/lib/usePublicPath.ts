import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import type { MouseEvent } from 'react'

import { hasSessionHint, useAuth } from '@/auth/store'
import { applyLanguage, rememberLanguage } from '@/i18n'

import { isSeoLang, pagePath, publicPageOf, type PublicPage, type SeoLang } from './publicPaths'

/** Whether the visitor is logged in (or a session is being restored): then `/` is the panel, not the landing page. */
export function useLoggedIn(): boolean {
  const { status } = useAuth()
  return status === 'authenticated' || (status === 'loading' && hasSessionHint())
}

/** The public page the visitor is on, or null inside the panel (the panel's home `/` included). */
export function usePublicPage() {
  const { pathname } = useLocation()
  return publicPageOf(pathname, useLoggedIn())
}

/** The language of the page the visitor is on: its address on a public page, else the language of the panel. */
export function usePageLang(): SeoLang {
  const { i18n } = useTranslation()
  return usePublicPage()?.lang ?? (isSeoLang(i18n.language) ? i18n.language : 'uk')
}

/** Links between public pages stay in the language of the page: `/register` on a Ukrainian page, `/ru/register` on a
 * Russian one. */
export function usePublicPath(): (page: PublicPage) => string {
  const lang = usePageLang()
  return (page) => pagePath(lang, page)
}

/** A click on a language link: the choice is remembered, the texts of the language are loaded and only then the
 * page changes (so the visitor never sees the new page in the old language for a moment). Without JS the link is an
 * ordinary link to the same page in the other language. */
export function useLanguageLink() {
  const navigate = useNavigate()
  return (event: MouseEvent, lang: SeoLang, to: string) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    rememberLanguage(lang)
    void applyLanguage(lang).then(() => navigate(to))
  }
}
