// The real date a public page's content changed (the `lastmod` of sitemap.xml), not the date of a build.
//
// `seo-content.json` keeps, per page, a hash of everything its text is made of and the date it last changed. The test
// `src/lib/seoContent.test.ts` fails when the content changed and the manifest did not, and says what to run:
//
//   node scripts/seo-content.mjs --update      # sets today's date for the pages whose content changed
//
// The tariffs are not part of the hash (they come from the API and are shown by every build as they are).

import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const MANIFEST = path.join(root, 'seo-content.json')
const LANGS = ['uk', 'ru', 'en']
const PAGES = ['home', 'terms', 'privacy', 'login', 'register']

async function locale(lang) {
  return JSON.parse(await readFile(path.join(root, 'src', 'i18n', 'locales', `${lang}.json`), 'utf8'))
}

/** Which texts make a page, in every language. */
async function parts(page) {
  const texts = await Promise.all(LANGS.map(locale))
  if (page === 'home') return texts.map((t) => ({ landing: t.landing, common: t.common?.appName }))
  if (page === 'login' || page === 'register') return texts.map((t) => ({ auth: t.auth, seo: t.seo?.[page] }))
  // The terms and the privacy policy: their own long texts and the common labels of the page.
  const legal = await readFile(path.join(root, 'src', 'pages', 'legal', 'texts.ts'), 'utf8')
  return [legal, ...texts.map((t) => ({ legal: t.legal, seo: t.seo?.[page] }))]
}

export async function currentHashes() {
  const hashes = {}
  for (const page of PAGES) {
    hashes[page] = createHash('sha256').update(JSON.stringify(await parts(page))).digest('hex').slice(0, 16)
  }
  return hashes
}

export async function readManifest() {
  return JSON.parse(await readFile(MANIFEST, 'utf8'))
}

/** Pages whose content is not what the manifest says (changed since its date was set). */
export async function stalePages() {
  const [manifest, now] = [await readManifest(), await currentHashes()]
  return Object.keys(now).filter((page) => manifest[page]?.hash !== now[page])
}

if (process.argv[1] === fileURLToPath(import.meta.url) && process.argv.includes('--update')) {
  const manifest = await readManifest().catch(() => ({}))
  const now = await currentHashes()
  const today = new Date().toISOString().slice(0, 10)
  for (const page of Object.keys(now)) {
    if (manifest[page]?.hash !== now[page]) manifest[page] = { hash: now[page], lastmod: today }
  }
  await writeFile(MANIFEST, JSON.stringify(manifest, null, 2) + '\n')
  console.log('seo-content.json:', JSON.stringify(manifest))
}
