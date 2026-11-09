import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

// Ukrainian is the default and the fallback, so it is always in the bundle; the other languages are loaded on demand
// (each is ~150 KB that a visitor of the landing page would otherwise download for nothing).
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

/** Saved choice, else the first of the browser's preferred languages that the site has (uk / en / ru), else Ukrainian
 * (the default of the product). */
export function detectLanguage(): LanguageCode {
  const codes = LANGUAGES.map((l) => l.code) as string[]
  const saved = safeGet()
  if (saved && codes.includes(saved)) return saved as LanguageCode
  if (typeof navigator !== 'undefined') {
    const preferred = navigator.languages?.length ? navigator.languages : [navigator.language]
    for (const tag of preferred) {
      const code = (tag ?? '').slice(0, 2).toLowerCase()
      if (codes.includes(code)) return code as LanguageCode
    }
  }
  return 'uk'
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

export async function setLanguage(code: LanguageCode) {
  try {
    localStorage.setItem(STORAGE_KEY, code)
  } catch {
    /* private mode: the choice just is not remembered */
  }
  await loadLanguage(code)
  document.documentElement.lang = code
  return i18n.changeLanguage(code)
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
