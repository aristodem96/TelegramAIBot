import { afterEach, describe, expect, it, vi } from 'vitest'

import { detectLanguage } from './index'

import en from './locales/en.json'
import ru from './locales/ru.json'
import uk from './locales/uk.json'

type Tree = { [key: string]: string | Tree }

function flatten(tree: Tree, prefix = ''): Record<string, string> {
  return Object.entries(tree).reduce<Record<string, string>>((acc, [key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof value === 'string' ? { ...acc, [path]: value } : { ...acc, ...flatten(value, path) }
  }, {})
}

const locales = { uk: flatten(uk), en: flatten(en), ru: flatten(ru) }
const placeholders = (text: string) => [...text.matchAll(/{{\s*(\w+)\s*}}/g)].map((m) => m[1]).sort()

describe('translations', () => {
  it.each(['en', 'ru'] as const)('%s has exactly the keys of uk', (lang) => {
    expect(Object.keys(locales[lang]).sort()).toEqual(Object.keys(locales.uk).sort())
  })

  it.each(['uk', 'en', 'ru'] as const)('%s has no empty texts', (lang) => {
    for (const [key, text] of Object.entries(locales[lang])) expect(text.trim(), key).not.toBe('')
  })

  it('uses the same placeholders in every language', () => {
    for (const [key, text] of Object.entries(locales.uk)) {
      expect(placeholders(locales.en[key]), key).toEqual(placeholders(text))
      expect(placeholders(locales.ru[key]), key).toEqual(placeholders(text))
    }
  })
})

describe('language detection', () => {
  const browser = (languages: string[]) => vi.stubGlobal('navigator', { language: languages[0], languages })
  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('takes the first preferred browser language the site has', () => {
    browser(['de-DE', 'ru-RU', 'en'])
    expect(detectLanguage()).toBe('ru')
    browser(['en-US', 'uk'])
    expect(detectLanguage()).toBe('en')
    browser(['uk-UA'])
    expect(detectLanguage()).toBe('uk')
  })

  it('falls back to Ukrainian when none of them is supported', () => {
    browser(['de-DE', 'fr'])
    expect(detectLanguage()).toBe('uk')
  })

  it('prefers the language the visitor chose on the site', () => {
    browser(['ru-RU'])
    localStorage.setItem('language', 'en')
    expect(detectLanguage()).toBe('en')
  })
})
