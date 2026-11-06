import { describe, expect, it } from 'vitest'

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
