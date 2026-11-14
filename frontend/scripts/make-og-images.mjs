// The pictures that messengers and search engines show next to a link (Open Graph, 1200x630): one per language,
// public/og-image-{uk,ru,en}.jpg. Not part of the build: run it by hand when the wording changes (needs Google Chrome
// and macOS' `sips`; the texts below follow the headline of the landing page):
//
//   node scripts/make-og-images.mjs
//
// Telegram keeps the preview of a link for a long time: after a change send the link to @WebpageBot to refresh it.

import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const logo = readFileSync(path.join(root, 'public', 'favicon.svg'), 'utf8').replace('<svg ', '<svg width="92" height="92" ')

const TEXTS = {
  uk: {
    lines: ['Усі ваші Telegram-акаунти', '— в одній <i>екосистемі</i>'],
    chips: ['Групи й папки', 'AI-пошук груп', 'Кампанії й автовідповіді', 'Аналітика'],
    note: 'Незалежний сервіс. Не є офіційним продуктом Telegram.',
  },
  ru: {
    lines: ['Все ваши Telegram-аккаунты', '— в одной <i>экосистеме</i>'],
    chips: ['Группы и папки', 'AI-поиск групп', 'Кампании и автоответы', 'Аналитика'],
    note: 'Независимый сервис. Не является официальным продуктом Telegram.',
  },
  en: {
    lines: ['All your Telegram accounts', '— one <i>ecosystem</i>'],
    chips: ['Groups & folders', 'AI group search', 'Campaigns & auto-replies', 'Analytics'],
    note: 'An independent service. Not an official Telegram product.',
  },
}

const page = ({ lines, chips, note }) => `<!doctype html><html><head><meta charset="utf-8"><style>
  * { box-sizing: border-box; margin: 0 }
  body { width: 1200px; height: 630px; overflow: hidden; color: #fff; position: relative;
    font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
    background: radial-gradient(900px 500px at 12% 8%, #4b2f8f 0%, transparent 60%), radial-gradient(700px 420px at 95% 100%, #0f5560 0%, transparent 60%), #17143a; }
  .grid { position: absolute; inset: 0; opacity: .5;
    background-image: linear-gradient(rgba(255,255,255,.05) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.05) 1px, transparent 1px); background-size: 48px 48px; }
  .brand { position: absolute; left: 84px; top: 84px; display: flex; align-items: center; gap: 28px; font-size: 64px; font-weight: 700; letter-spacing: -1px }
  h1 { position: absolute; left: 84px; top: 235px; font-size: 76px; line-height: 1.1; font-weight: 800; letter-spacing: -1.5px }
  h1 i { font-style: normal; background: linear-gradient(90deg, #c4b5fd, #67e8f9); -webkit-background-clip: text; color: transparent }
  .chips { position: absolute; left: 84px; top: 440px; display: flex; gap: 16px }
  .chips span { padding: 13px 24px; border: 1.5px solid rgba(255,255,255,.18); border-radius: 999px; background: rgba(255,255,255,.07); font-size: 25px; white-space: nowrap; color: rgba(255,255,255,.92) }
  .note { position: absolute; left: 84px; bottom: 44px; font-size: 22px; color: rgba(255,255,255,.55) }
  .site { position: absolute; right: 84px; bottom: 44px; font-size: 26px; font-weight: 700; color: rgba(255,255,255,.9) }
</style></head><body><div class="grid"></div>
<div class="brand">${logo}<span>Telebot</span></div>
<h1>${lines.join('<br>')}</h1>
<div class="chips">${chips.map((c) => `<span>${c}</span>`).join('')}</div>
<div class="note">${note}</div><div class="site">telebot.my</div></body></html>`

const work = mkdtempSync(path.join(tmpdir(), 'og-'))
try {
  for (const [lang, texts] of Object.entries(TEXTS)) {
    const html = path.join(work, `${lang}.html`)
    const png = path.join(work, `${lang}.png`)
    writeFileSync(html, page(texts))
    execFileSync(CHROME, ['--headless=new', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1', '--window-size=1200,630', `--screenshot=${png}`, `file://${html}`], { stdio: 'ignore' })
    const out = path.join(root, 'public', `og-image-${lang}.jpg`)
    execFileSync('sips', ['-s', 'format', 'jpeg', '-s', 'formatOptions', '88', png, '--out', out], { stdio: 'ignore' })
    console.log('written', path.relative(root, out))
  }
} finally {
  rmSync(work, { recursive: true, force: true })
}
