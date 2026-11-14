/** The prerender's entry (`scripts/prerender.mjs`): the HTML of a public page at the build time. Not part of the app. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom'

import App from './App'
import i18n, { applyLanguage, type LanguageCode } from './i18n'
import { publicHead, headHtml, SITE_PLACEHOLDER, type Head } from './lib/seo'
import { PLANS_KEY } from './pages/billing/queries'
import { isPublicPath, parsePublicPath, type PublicPage, type SeoLang } from './lib/publicPaths'

export { PUBLIC_PAGES, SEO_LANGS, INDEXABLE_PAGES, pagePath } from './lib/publicPaths'
export { SITE_PLACEHOLDER }

/** One page: its HTML body, its <head> and the key of the page. The tariffs go into the markup and, as data, with it. */
export async function renderPage(lang: SeoLang, page: PublicPage, pathname: string, plans: unknown) {
  await applyLanguage(lang as LanguageCode)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (plans) client.setQueryData(PLANS_KEY, plans)
  const parsed = parsePublicPath(pathname)
  if (!parsed || !isPublicPath(pathname) || parsed.lang !== lang || parsed.page !== page) throw new Error(`${pathname} is not ${lang}/${page}`)
  const body = renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={pathname}>
        <App />
      </StaticRouter>
    </QueryClientProvider>,
  )
  const head: Head = publicHead(page, lang, i18n.t.bind(i18n), SITE_PLACEHOLDER)
  return { body, head: headHtml(head), key: head.key, title: head.title, description: String(head.tags.find((t) => t.attrs.name === 'description')?.attrs.content ?? '') }
}
