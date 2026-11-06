import { describe, expect, it } from 'vitest'

import uk from './locales/uk.json'

// Every literal key passed to t('…') in the code must exist (dynamic keys such as t(`status.${x}`) are not checked).
const sources = import.meta.glob('../**/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

function has(path: string): boolean {
  let node: unknown = uk
  for (const part of path.split('.')) {
    if (typeof node !== 'object' || node === null || !(part in node)) return false
    node = (node as Record<string, unknown>)[part]
  }
  return typeof node === 'string'
}

describe('translation keys used in the code', () => {
  it('all exist', () => {
    const missing: string[] = []
    for (const [file, source] of Object.entries(sources)) {
      if (file.includes('.test.')) continue
      for (const match of source.matchAll(/\bt\(\s*'([A-Za-z0-9_.]+)'/g)) {
        if (!has(match[1])) missing.push(`${file}: ${match[1]}`)
      }
    }
    expect(missing).toEqual([])
  })
})
