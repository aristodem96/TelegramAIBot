import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import type { MouseEvent } from 'react'

import { applyLanguage, rememberLanguage } from '@/i18n'

import { isSeoLang, pagePath, parsePublicPath, type PublicPage, type SeoLang } from './publicPaths'

/** The language of the page the visitor is on: its address on a public page, else the language of the panel. */
export function usePageLang(): SeoLang {
  const { pathname } = useLocation()
  const { i18n } = useTranslation()
  return parsePublicPath(pathname)?.lang ?? (isSeoLang(i18n.language) ? i18n.language : 'uk')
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
