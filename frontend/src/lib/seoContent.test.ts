import { describe, expect, it } from 'vitest'

// @ts-expect-error a plain script (also run by the build), no types
import { readManifest, stalePages } from '../../scripts/seo-content.mjs'

describe('lastmod of the sitemap', () => {
  it('is the real date of a change: a page whose text changed must get a new date in seo-content.json', async () => {
    const stale: string[] = await stalePages()
    expect(
      stale,
      `The text of ${stale.join(', ')} changed since the date in seo-content.json was set. Run "node scripts/seo-content.mjs --update" ` +
        'in frontend/ and commit the file: its date is the lastmod that search engines see.',
    ).toEqual([])
  })

  it('has a date for every indexable page', async () => {
    const manifest = await readManifest()
    for (const page of ['home', 'terms', 'privacy', 'login', 'register']) expect(manifest[page].lastmod, page).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
})
