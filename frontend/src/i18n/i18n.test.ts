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

// A page of the panel: its language is the user's (a public page speaks the language of its address, see below).
const PANEL = '/accounts'

describe('language detection', () => {
  const browser = (languages: string[]) => vi.stubGlobal('navigator', { language: languages[0], languages })
  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('takes the first preferred browser language the site has', () => {
    browser(['de-DE', 'ru-RU', 'en'])
    expect(detectLanguage(PANEL)).toBe('ru')
    browser(['en-US', 'uk'])
    expect(detectLanguage(PANEL)).toBe('en')
    browser(['uk-UA'])
    expect(detectLanguage(PANEL)).toBe('uk')
  })

  it('falls back to Ukrainian when none of them is supported', () => {
    browser(['de-DE', 'fr'])
    expect(detectLanguage(PANEL)).toBe('uk')
  })

  it('prefers the language the visitor chose on the site', () => {
    browser(['ru-RU'])
    localStorage.setItem('language', 'en')
    expect(detectLanguage(PANEL)).toBe('en')
  })
})

describe('language of a public page', () => {
  const browser = (languages: string[]) => vi.stubGlobal('navigator', { language: languages[0], languages })
  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('comes from the address only: never from the browser, never from the saved choice', () => {
    browser(['en-US', 'ru'])
    localStorage.setItem('language', 'ru')
    expect(detectLanguage('/')).toBe('uk')
    expect(detectLanguage('/terms')).toBe('uk')
    expect(detectLanguage('/login')).toBe('uk')
    expect(detectLanguage('/ru/')).toBe('ru')
    expect(detectLanguage('/ru')).toBe('ru')
    expect(detectLanguage('/en/privacy')).toBe('en')
    expect(detectLanguage('/en/register')).toBe('en')
  })

  it('leaves the panel to the user: a prefix that is not a public page does not count', () => {
    browser(['ru-RU'])
    expect(detectLanguage('/en/accounts')).toBe('ru')
    expect(detectLanguage('/accounts/5')).toBe('ru')
  })
})
