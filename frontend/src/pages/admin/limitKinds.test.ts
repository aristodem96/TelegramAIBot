import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import en from '@/i18n/locales/en.json'
import ru from '@/i18n/locales/ru.json'
import uk from '@/i18n/locales/uk.json'

import { LIMIT_KINDS } from './queries'

/** The admin's user card builds one limit field per kind: a kind the API added but this list lacks broke the page
 * ("undefined is not an object (evaluating 'o.unlimited')"). */
describe('limit kinds of the admin user card', () => {
  const spec = JSON.parse(readFileSync(resolve(__dirname, '../../../openapi.json'), 'utf-8'))
  const apiKinds: string[] = spec.components.schemas.LimitKind.enum

  it('knows every kind the API has', () => {
    expect([...LIMIT_KINDS].sort()).toEqual([...apiKinds].sort())
  })

  it('has a label for each kind in every language', () => {
    for (const locale of [uk, en, ru]) {
      for (const kind of apiKinds) expect((locale.billing.limit as Record<string, string>)[kind], kind).toBeTruthy()
    }
  })
})
