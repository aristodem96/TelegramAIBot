import i18n from 'i18next'
import { afterEach, describe, expect, it } from 'vitest'

import { applyLanguage } from '@/i18n'

import { PUBLIC_PAGES, SEO_LANGS, pagePath } from './publicPaths'
import { appHead, applyHead, headHtml, publicHead, type Head } from './seo'

const SITE = 'https://example.test'
const tag = (head: Head, match: Record<string, string>) =>
  head.tags.filter((t) => Object.entries(match).every(([k, v]) => t.attrs[k] === v))
const one = (head: Head, match: Record<string, string>) => {
  const found = tag(head, match)
  expect(found, JSON.stringify(match)).toHaveLength(1)
  return found[0].attrs
}

afterEach(async () => {
  await applyLanguage('en')
  document.head.innerHTML = ''
  delete document.documentElement.dataset.seo
})

describe('the head of a public page', () => {
  for (const lang of SEO_LANGS) {
    for (const page of PUBLIC_PAGES) {
      it(`${lang}/${page}: its own title and description, canonical on itself, all three languages and x-default`, async () => {
        await applyLanguage(lang)
        const head = publicHead(page, lang, i18n.t.bind(i18n), SITE)
        const url = SITE + pagePath(lang, page)
        expect(head.key).toBe(`${page}:${lang}`)
        expect(head.title.length).toBeGreaterThan(10)
        expect(one(head, { name: 'description' }).content.length).toBeGreaterThan(30)
        expect(one(head, { rel: 'canonical' }).href).toBe(url)
        for (const code of SEO_LANGS) expect(one(head, { rel: 'alternate', hreflang: code }).href).toBe(SITE + pagePath(code, page))
        expect(one(head, { rel: 'alternate', hreflang: 'x-default' }).href).toBe(SITE + pagePath('uk', page)) // Ukrainian
        expect(one(head, { property: 'og:url' }).content).toBe(url)
        expect(one(head, { property: 'og:image' }).content).toBe(`${SITE}/og-image-${lang}.jpg`)
        expect(one(head, { name: 'twitter:image' }).content).toBe(`${SITE}/og-image-${lang}.jpg`)
        expect(one(head, { property: 'og:locale' }).content).toBe({ uk: 'uk_UA', ru: 'ru_RU', en: 'en_US' }[lang])
        expect(tag(head, { property: 'og:locale:alternate' })).toHaveLength(2)
        expect(one(head, { property: 'og:title' }).content).toBe(head.title)
        // Every public page (sign-in and sign-up too) may be indexed: no robots tag at all.
        expect(tag(head, { name: 'robots' })).toEqual([])
        // Structured data says the right language and address.
        expect(head.jsonLd).toMatchObject({ inLanguage: lang, url })
      })
    }
  }

  it('has a different title and description in each language (nothing is shared by accident)', async () => {
    const titles = new Set<string>()
    const descriptions = new Set<string>()
    for (const lang of SEO_LANGS) {
      await applyLanguage(lang)
      const head = publicHead('home', lang, i18n.t.bind(i18n), SITE)
      titles.add(head.title)
      descriptions.add(one(head, { name: 'description' }).content)
    }
    expect([titles.size, descriptions.size]).toEqual([3, 3])
  })

  it('is written as HTML with every tag marked, and a "</" in the data cannot end the script early', () => {
    const head: Head = { key: 'x:uk', lang: 'uk', title: 'A & B <c>', tags: [{ tag: 'meta', attrs: { name: 'description', content: 'say "hi" & <go>' } }], jsonLd: { name: '</script><b>' } }
    const html = headHtml(head)
    expect(html).toContain('<title data-seo>A &amp; B &lt;c&gt;</title>')
    expect(html).toContain('content="say &quot;hi&quot; &amp; &lt;go&gt;" data-seo />')
    expect(html).not.toContain('</script><b>')
    expect(html.match(/<\/script>/g)).toHaveLength(1)
  })
})

describe('the head in the browser', () => {
  it('leaves a prerendered page alone and replaces the tags when the visitor moves to another page', async () => {
    await applyLanguage('ru')
    const ru = publicHead('home', 'ru', i18n.t.bind(i18n), SITE)
    document.head.innerHTML = headHtml(ru)
    document.documentElement.dataset.seo = ru.key
    const before = document.head.innerHTML
    applyHead(ru)
    expect(document.head.innerHTML).toBe(before) // the build's tags are not rewritten

    await applyLanguage('en')
    applyHead(publicHead('terms', 'en', i18n.t.bind(i18n), SITE))
    expect(document.title).toBe('Terms of Service — Telebot')
    expect(document.documentElement.lang).toBe('en')
    expect(document.head.querySelectorAll('link[rel="canonical"]')).toHaveLength(1)
    expect(document.head.querySelector('link[rel="canonical"]')!.getAttribute('href')).toBe(`${SITE}/en/terms`)
    expect(document.head.querySelectorAll('meta[name="description"]')).toHaveLength(1)
    expect(document.head.querySelectorAll('link[hreflang]')).toHaveLength(4)
    expect(document.head.querySelectorAll('script[type="application/ld+json"]')).toHaveLength(1)
  })

  it('marks the panel as not for search engines and drops the page tags', async () => {
    applyHead(publicHead('home', 'en', i18n.t.bind(i18n), SITE))
    applyHead(appHead('Telebot'))
    expect(document.head.querySelector('link[rel="canonical"]')).toBeNull()
    expect(document.head.querySelector('script[type="application/ld+json"]')).toBeNull()
    expect(document.head.querySelector('meta[name="robots"]')!.getAttribute('content')).toBe('noindex')
  })
})
