import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

// Ukrainian is the default and the fallback, so it is always in the bundle; the other languages are loaded on demand
// (each is ~150 KB that a visitor of the landing page would otherwise download for nothing).
import { browserLanguage, isSeoLang, publicPageOf } from '@/lib/publicPaths'
import uk from './locales/uk.json'

export const LANGUAGES = [
  { code: 'uk', label: 'Українська' },
  { code: 'en', label: 'English' },
  { code: 'ru', label: 'Русский' },
] as const
export type LanguageCode = (typeof LANGUAGES)[number]['code']

const STORAGE_KEY = 'language'

function safeGet(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

/** The language the visitor chose themselves (on the site's language links or in the settings), if any. */
export function explicitLanguage(): LanguageCode | null {
  const saved = safeGet()
  return saved && isSeoLang(saved) ? saved : null
}

/** Remembers an explicit choice without changing the page (the language links do this on click). */
export function rememberLanguage(code: LanguageCode) {
  try {
    localStorage.setItem(STORAGE_KEY, code)
  } catch {
    /* private mode: the choice just is not remembered */
  }
}

/** The browser had a session (auth/store.ts SESSION_HINT_KEY; read here directly: the store imports this module's
 * neighbours, not the other way round). */
function sessionHint(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem('session-hint') === '1'
  } catch {
    return false
  }
}

/** The language of a page. A PUBLIC page (landing, terms, privacy, sign-in, sign-up) speaks the language of its address
 * and nothing else: not the browser's, not the saved choice (a search engine must see every version). The panel behind
 * the login uses the saved choice, else the first of the browser's languages that the site has, else Ukrainian (the
 * default of the product). */
export function detectLanguage(pathname?: string, loggedIn = sessionHint()): LanguageCode {
  const here = pathname ?? (typeof location !== 'undefined' ? location.pathname : '/')
  const page = publicPageOf(here, loggedIn) // `/` of a logged-in user is the panel
  if (page) return page.lang
  return explicitLanguage() ?? browserLanguage() ?? 'uk'
}

const LOADERS: Record<Exclude<LanguageCode, 'uk'>, () => Promise<{ default: object }>> = {
  en: () => import('./locales/en.json'),
  ru: () => import('./locales/ru.json'),
}

/** Makes the texts of a language available (a no-op for Ukrainian and for a language already loaded). */
export async function loadLanguage(code: LanguageCode) {
  if (code === 'uk' || i18n.hasResourceBundle(code, 'translation')) return
  const { default: bundle } = await LOADERS[code]()
  i18n.addResourceBundle(code, 'translation', bundle)
}

/** Shows the texts in a language (loading them first) without remembering the choice: for a language that follows the
 * address. */
export async function applyLanguage(code: LanguageCode) {
  await loadLanguage(code)
  if (typeof document !== 'undefined') document.documentElement.lang = code
  return i18n.changeLanguage(code)
}

/** The user's own choice (the settings): remembered, and shown. */
export async function setLanguage(code: LanguageCode) {
  rememberLanguage(code)
  return applyLanguage(code)
}

const initial = detectLanguage()
void i18n.use(initReactI18next).init({
  resources: { uk: { translation: uk } },
  lng: initial,
  fallbackLng: 'uk',
  interpolation: { escapeValue: false },
})
if (typeof document !== 'undefined') document.documentElement.lang = i18n.language

/** Resolves when the texts of the starting language are there: the app renders after it, so a visitor never sees
 * Ukrainian flash before English. If loading fails (offline), the Ukrainian fallback is shown. */
export const languageReady: Promise<void> = loadLanguage(initial)
  .then(() => i18n.changeLanguage(initial)) // re-resolves the language now that its texts are there
  .then(
    () => undefined,
    () => undefined,
  )

export default i18n
